#!/usr/bin/env python3
"""bundle — one release of a lamp family: its images, each lamp's cfg, presets and files, and the rollout tool.

  source-hash  the hash of an image's sources at a commit (fleet/README.md, Release)
  needs-build  the images a release builds, as a JSON list: those whose source differs from the previous bundle's
  build        bundle.json and bundle.tar.gz of a tag, from the images built and those carried or adopted
  verify       a bundle's files against its manifest, and its tar against both
  image-vid    the build number read from an image record used by /json/info
  previous     of the tag names on stdin, the newest release of the family before --tag
  release      on a push to main: whether main's bundle differs from the newest published one, and the tag
               and images that release it (JSON)

Every file comes from git at the release's commit. Standard library only, Python 3.11 or newer.
"""
import argparse
import datetime
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tarfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wledlab  # noqa: E402

SCHEMA = 1
FILES_ONLY_EXIT = 3
TAG = re.compile(r"(?P<family>[a-z]+)-(?P<stamp>[0-9]{7})-(?P<short>[0-9a-f]{7})")
# WLED's own effect ids in an image that has an effect map: below FLEET_STOCK_FX_BELOW, which such an image is built
# with (pinned-stock-effects.patch), without the slots setupEffectData leaves to usermods. check_glorb_engine.py
# holds this against the compiled source in every fleet_glorb build. Any other id is a usermod's, and only the
# image's effect map vouches for it.
WLED_EFFECTS = (220, frozenset({142, 169, 170, 171}))
WLED_TAG = "fleet/wled-tag"


class BundleError(Exception):
    pass


def git(repo, *args):
    run = subprocess.run(["git", "-C", repo, *args], capture_output=True)
    if run.returncode:
        raise BundleError(f"git {' '.join(args)} in {repo}: {run.stderr.decode(errors='replace').strip()}")
    return run.stdout


def is_ancestor(repo, ancestor, commit):
    run = subprocess.run(["git", "-C", repo, "merge-base", "--is-ancestor", ancestor, commit], capture_output=True)
    if run.returncode not in (0, 1):
        raise BundleError(f"git merge-base in {repo}: {run.stderr.decode(errors='replace').strip()}")
    return run.returncode == 0


def resolve(repo, rev):
    return git(repo, "rev-parse", "--verify", "--quiet", rev + "^{commit}").decode().strip()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def image_vid(data):
    """The image's build-record number. Only deploy takes an image without a record (a release from before
    build-vid.patch); a bundle is never assembled or verified without one."""
    try:
        vid = wledlab.image_vid(data)
    except ValueError as error:
        raise BundleError(str(error)) from None
    if vid is None:
        raise BundleError("image carries no build record (fleet/patches/build-vid.patch)")
    return vid


class Tree:
    """The tracked files of a repository at one commit, keyed by path (with `prefix`), valued by blob id."""

    def __init__(self, repo, commit, prefix=""):
        self.repo, self.commit = repo, resolve(repo, commit)
        self.blobs = {}
        for entry in git(repo, "ls-tree", "-r", "-z", "--full-tree", self.commit).split(b"\0"):
            if entry:
                meta, path = entry.split(b"\t", 1)
                kind, blob = meta.split()[1:]
                if kind == b"blob":
                    self.blobs[prefix + path.decode()] = blob.decode()


class Sources:
    """The release's files: this repository's at its commit and, as `base:<path>`, the checkout a port builds on."""

    def __init__(self, tree, base=None):
        self.trees = [(tree, "")] + ([(base, "base:")] if base else [])
        self.blobs = {path: blob for t, _ in self.trees for path, blob in t.blobs.items()}
        self.commit = tree.commit

    def read(self, path):
        if path not in self.blobs:
            raise BundleError(f"{path} is not tracked at {self.commit[:7]}")
        tree = next(t for t, prefix in reversed(self.trees) if path.startswith(prefix))
        return git(tree.repo, "cat-file", "blob", self.blobs[path])


def base_tree(directory):
    return Tree(directory, "HEAD", "base:") if directory else None


def wled_tag(blobs):
    """The path of the file that names the WLED release among `blobs`: the one of the checkout a port builds on,
    else this repository's."""
    return next((path for path in ("base:" + WLED_TAG, WLED_TAG) if path in blobs), None)


def wled_version(sources):
    """The WLED release every image of the family is built on, without its v: fleet/wled-tag as tracked."""
    path = wled_tag(sources.blobs)
    if path is None:
        raise BundleError(f"{WLED_TAG} is tracked neither at {sources.commit[:7]} nor in a base")
    tag = sources.read(path).decode(errors="replace").strip()
    if not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
        raise BundleError(f"{path} holds {tag!r}, no WLED release tag v<major>.<minor>.<patch>")
    return tag[1:]


def load_table(path):
    with open(path) as f:
        table = json.load(f)
    for key in ("family", "images", "lamps"):
        if key not in table:
            raise BundleError(f"{path} has no {key!r}")
    if "wled" in table:
        raise BundleError(f"{path} names a WLED version; the tool reads it from the tracked {WLED_TAG}")
    if not table["images"] or not table["lamps"]:
        raise BundleError("a bundle needs nonempty images and lamps")
    if not re.fullmatch(r"[a-z]+", table["family"]):
        raise BundleError(f"family {table['family']!r} is not [a-z]+")
    return table


def repo_of(table_path):
    return git(os.path.dirname(os.path.abspath(table_path)), "rev-parse", "--show-toplevel").decode().strip()


def glob(pattern):
    out = ""
    for part in re.split(r"(\*\*|\*|\?)", pattern):
        out += {"**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part, re.escape(part))
    return re.compile(out + r"\Z")


def source(table, name, blobs, strict=True):
    """sha256 over the (path, blob id) of the files the family's and the image's inputs match, the image's table entry
    and the WLED release (the blob id of fleet/wled-tag). `strict`: an input that matches nothing is a mistake in the table, not an empty set. A
    README.md is never a source: no build reads it, and a wording fix must not rebuild an image."""
    image = table["images"][name]
    picked = {}
    for pattern in list(table.get("inputs", [])) + list(image.get("inputs", [])):
        match = glob(pattern)
        hits = {path: blob for path, blob in blobs.items()
                if match.match(path) and posixpath.basename(path) != "README.md"}
        if strict and not hits:
            raise BundleError(f"input {pattern!r} of {name} matches no tracked file")
        picked.update(hits)
    # A carried image keeps the effect ids its build was checked against: its map is one of its sources.
    if image.get("effects") in blobs:
        picked[image["effects"]] = blobs[image["effects"]]
    elif image.get("effects") and strict:
        raise BundleError(f"effect map {image['effects']} of {name} is not tracked")
    tag = wled_tag(blobs)
    if tag is None and strict:
        raise BundleError(f"{WLED_TAG}, which names the WLED release, is not tracked")
    doc = {"files": sorted(picked.items()), "entry": image, "wled": blobs.get(tag)}
    return sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode())


def check_tag(repo, family, tag, commit, main):
    """The stamp of a tag `<family>-<YYMMDDN>-<short sha>` on `commit`, which is on main, above every stamp of the
    family's tags on main and the commit or a descendant of every one of them. A tag off main never published."""
    m = TAG.fullmatch(tag)
    if not m or m["family"] != family:
        raise BundleError(f"tag {tag!r} is not {family}-<YYMMDDN>-<7 hex of the tagged commit>")
    try:
        datetime.datetime.strptime(m["stamp"][:6], "%y%m%d")
    except ValueError:
        raise BundleError(f"{m['stamp'][:6]} in {tag} is no date YYMMDD") from None
    if not commit.startswith(m["short"]):
        raise BundleError(f"{tag} names {m['short']}, but the commit is {commit}")
    tagged = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"],
                            capture_output=True, text=True).stdout.strip()
    if tagged and tagged != commit:
        raise BundleError(f"{tag} tags {tagged}, not {commit}")
    if not is_ancestor(repo, commit, main):
        raise BundleError(f"{commit} is not on {main}")
    stamp = int(m["stamp"])
    for other in git(repo, "tag", "--list", f"{family}-*").decode().split():
        o = TAG.fullmatch(other)
        if other == tag or not o or o["family"] != family:
            continue
        at = resolve(repo, other)
        if not is_ancestor(repo, at, main):
            continue
        if int(o["stamp"]) >= stamp:
            raise BundleError(f"{other} has stamp {o['stamp']}: {tag}'s stamp must be above every {family} tag's")
        if not is_ancestor(repo, at, commit):
            raise BundleError(f"{other} tags {at[:7]}, which is not {commit[:7]} or an ancestor of it: a release "
                              "tags the top of the family's history (a rollback is a hold in tyclamps)")
    return stamp


def previous(family, tag, names):
    m = TAG.fullmatch(tag)
    if not m or m["family"] != family:
        raise BundleError(f"tag {tag!r} is not {family}-<YYMMDDN>-<short sha>")
    earlier = [(o["stamp"], name) for name in names if (o := TAG.fullmatch(name))
               and o["family"] == family and o["stamp"] < m["stamp"]]
    return max(earlier)[1] if earlier else None


# The stamp is YYMMDD and one digit for the day's count: a day holds ten releases of a family.
DAY_RELEASES = 10


def next_stamp(repo, family, day):
    """The stamp after the family's tags of `day` (YYMMDD); its first release is YYMMDD0."""
    taken = sorted(int(m["stamp"]) for name in git(repo, "tag", "--list", f"{family}-*").decode().split()
                   if (m := TAG.fullmatch(name)) and m["family"] == family and m["stamp"][:6] == day)
    stamp = taken[-1] + 1 if taken else int(day) * 10
    if stamp >= int(day) * 10 + DAY_RELEASES:
        raise BundleError(f"{family} has released {DAY_RELEASES} times on {day} (stamp {taken[-1]}): the stamp holds "
                          "one digit for the day's count, so main's next push after midnight UTC releases this change")
    return stamp


def content_changes(table, sources, decisions, previous_doc):
    """What a bundle of `sources` would hold beside its images that the previous bundle does not: the tool, a lamp's
    image, cfg, presets or files, an image gone from the table."""
    def hashed(path, data):
        return {"path": path, "sha256": sha256(data)}
    out = []
    tool = hashed("wledlab.py", sources.read("wledlab.py")) if "wledlab.py" in sources.blobs else None
    if tool != previous_doc.get("tool"):
        out.append("the tool wledlab.py")
    out += [f"image {name}: no longer in the table" for name in sorted(set(previous_doc["images"]) - set(decisions))]
    lamps, old = lamp_entries(table, sources, None, hashed), previous_doc["lamps"]
    for key in sorted(set(lamps) | set(old)):
        if key not in old or key not in lamps:
            out.append(f"lamp {key}: {'new' if key in lamps else 'gone'}")
            continue
        parts = [part for part in ("image", "cfg", "presets", "files") if lamps[key].get(part) != old[key].get(part)]
        if parts:
            out.append(f"lamp {key}: {', '.join(parts)}")
    return out


def release_plan(table, repo, commit, previous_doc, day, main, base=None):
    """On a push to main: the release of `commit` when its bundle differs from the newest published one
    (`previous_doc`, None before a family's first bundle), else why there is none."""
    family = table["family"]
    for name in git(repo, "tag", "--list", f"{family}-*").decode().split():
        m = TAG.fullmatch(name)
        at = resolve(repo, name) if m and m["family"] == family else None
        if at and at != commit and is_ancestor(repo, commit, at) and is_ancestor(repo, at, main):
            return {"release": False, "why": [f"{name} already tags {at[:7]}, a later commit of main"]}
    decisions = plan(table, Sources(Tree(repo, commit), base), previous_doc, None, base)
    why = []
    for name, d in decisions.items():
        if d["how"] == "build":
            old = (previous_doc or {}).get("images", {}).get(name)
            why.append(f"image {name}: " + ("no published bundle yet" if previous_doc is None else
                                            "not in the previous bundle" if not old else
                                            "its source changed" if old.get("source") != d["source"] else
                                            "the published image carries no build record"))
    if previous_doc is not None:
        why += content_changes(table, Sources(Tree(repo, commit), base), decisions, previous_doc)
        if not why:
            return {"release": False, "why": [f"the bundle of {commit[:7]} equals {previous_doc['tag']}'s"]}
    stamp = next_stamp(repo, family, day)
    tag = f"{family}-{stamp}-{commit[:7]}"
    check_tag(repo, family, tag, commit, main)
    return {"release": True, "tag": tag, "vid": stamp,
            "images": [name for name, d in decisions.items() if d["how"] == "build"], "why": why}


def load_previous(directory, table):
    with open(os.path.join(directory, "bundle.json")) as f:
        doc = json.load(f)
    if doc.get("schema") != SCHEMA or doc.get("family") != table["family"]:
        raise BundleError(f"{directory}: a {doc.get('family')!r} bundle of schema {doc.get('schema')!r}, "
                          f"not {table['family']!r} of schema {SCHEMA}")
    return doc


def plan(table, sources, previous_doc=None, seed=None, base=None):
    """Per image: its source and how the release gets it: "build", "carry" (from the previous bundle) or "adopt"
    (from the seed, when its source at the seed's commit is the source now). Carry and adoption require recorded
    image build-number evidence; assembly independently checks that evidence against the image bytes."""
    out = {}
    for name in table["images"]:
        now = source(table, name, sources.blobs)
        how, origin = "build", None
        old = (previous_doc or {}).get("images", {}).get(name)
        if old and old.get("source") == now and old.get("vid_source") == "image-record":
            how, origin = "carry", old
        entry = (seed or {}).get("images", {}).get(name)
        if previous_doc is None and entry:
            at_seed = Sources(Tree(sources.trees[0][0].repo, entry["commit"]), base)
            if source(table, name, at_seed.blobs, strict=False) == now:
                how, origin = ("adopt" if entry.get("vid_source") == "image-record" else "build"), entry
        out[name] = {"source": now, "how": how, "from": origin}
    wled_version(sources)  # a tag text the build refuses is refused when a pull request plans its images
    return out


def check_seed(repo, decisions, commit, stamp=None):
    """A same-source seed constrains the first tag to its commit or a later one, with a higher stamp, also when a
    missing build record requires that image to be rebuilt."""
    for name, d in decisions.items():
        if not d["from"] or d["how"] == "carry":
            continue
        entry = d["from"]
        if not is_ancestor(repo, entry["commit"], commit):
            raise BundleError(f"image {name}: the seed's commit {entry['commit'][:7]} is not {commit[:7]} or an "
                              "ancestor of it: the first bundle tags that commit or a later one")
        if stamp is not None and stamp <= entry["vid"]:
            raise BundleError(f"image {name}: the stamp {stamp} is not above the seed's vid {entry['vid']}")


def merged(base, over):
    out = json.loads(json.dumps(base))
    for key, value in over.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def effect_ids(presets):
    for key, preset in presets.items():
        segments = (preset.get("seg") or []) if isinstance(preset, dict) else []
        # WLED reads a lone segment object as the first segment (json.cpp deserializeState).
        for seg in [segments] if isinstance(segments, dict) else segments:
            if isinstance(seg, dict) and "fx" in seg:
                yield key, seg["fx"]


LAMP_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# The rollout tool keeps its marker's and the presets' names. WLED 16.0.1 matches by substring: an upload whose name
# holds "cfg.json" restarts the lamp (wled_server.cpp), one holding "sec" is never served (file.cpp handleFileRead),
# and a file "index.*" stands in for its own page.
TOOL_FILES = ("tyclamps.json", "presets.json")


def lamp_file_refused(name):
    return not LAMP_FILE.fullmatch(name) or name in TOOL_FILES or "cfg.json" in name or "sec" in name or \
        name.startswith("index.")


def read_file(path):
    with open(path, "rb") as f:
        return f.read()


def lamp_entries(table, sources, images, put):
    """Each lamp's manifest entry, after the checks that tie its content to its image. `images`: name -> image bytes,
    or None to leave out the checks that read an image."""
    lamps = {}
    for key, lamp in table["lamps"].items():
        name = lamp.get("image")
        if name not in table["images"]:
            raise BundleError(f"lamp {key}: image {name!r} is not in the table")
        image = table["images"][name]

        def read(path):
            try:
                return sources.read(path)
            except BundleError as e:
                raise BundleError(f"lamp {key}: {e}") from None

        cfg, whole = [], {}
        for i, path in enumerate(lamp.get("cfg") or []):
            data = read(path)
            doc = json.loads(data)
            if not isinstance(doc, dict):
                raise BundleError(f"lamp {key}: {path} is no JSON object")
            whole = merged(whole, doc)
            cfg.append(put(f"lamps/{key}/cfg/{i}-{posixpath.basename(path)}", data))
        # The tool writes the list as one document, a later file's key winning, and asks the merged conditions.
        for field, want in ((whole.get("wledlab") or {}).get("info") or {}).items():
            asked = f"lamp {key}: its cfg ({', '.join(lamp['cfg'])}) needs /json/info {field} {want!r}"
            if not isinstance(want, str):
                raise BundleError(f"{asked}, which no image can show")
            if images is not None and want.encode() not in images[name]:
                raise BundleError(f"{asked}, which image {name} does not carry")
        presets = None
        if lamp.get("presets"):
            data = read(lamp["presets"])
            if image.get("effects"):
                known = {int(fx) for fx in json.loads(read(image["effects"]))}
                count, reserved = WLED_EFFECTS
                bad = []
                for k, fx in effect_ids(json.loads(data)):
                    if isinstance(fx, bool) or not isinstance(fx, int):
                        bad.append(f"preset {k} fx {fx!r} is no effect id")
                    elif fx not in known and not (0 <= fx < count and fx not in reserved):
                        bad.append(f"preset {k} fx {fx} is neither WLED's own nor in {name}'s "
                                   f"effect map {image['effects']}")
                if bad:
                    raise BundleError(f"lamp {key}: {'; '.join(bad)}")
            presets = put(f"lamps/{key}/presets.json", data)
        files, names = [], set()
        for path in lamp.get("files") or []:
            file_name = posixpath.basename(path)
            if lamp_file_refused(file_name):
                raise BundleError(f"lamp {key}: {path}: the rollout tool writes no lamp file called {file_name!r}")
            if file_name in names:
                raise BundleError(f"lamp {key}: two files are called {file_name}")
            names.add(file_name)
            files.append(dict(put(f"lamps/{key}/files/{file_name}", read(path)), name=file_name))
        lamps[key] = {"image": name, "cfg": cfg, "presets": presets, "files": files}
    return lamps


def write_tar(path, payload):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(payload):
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(payload[name]), 0o644, 0
            tar.addfile(info, io.BytesIO(payload[name]))
    with open(path, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz:
        gz.write(raw.getvalue())


def build(a):
    table, repo = load_table(a.table), repo_of(a.table)
    commit = resolve(repo, a.commit)
    stamp = check_tag(repo, table["family"], a.tag, commit, a.main)
    base = base_tree(a.base)
    sources = Sources(Tree(repo, commit), base)
    previous_doc = load_previous(a.previous, table) if a.previous else None
    seed = json.loads(read_file(a.seed)) if a.seed else None
    decisions = plan(table, sources, previous_doc, seed, base)
    check_seed(repo, decisions, commit, stamp)
    payload = {}

    def put(path, data):
        payload[path] = data
        return {"path": path, "sha256": sha256(data)}

    doc = {"schema": SCHEMA, "family": table["family"], "tag": a.tag, "commit": commit, "wled": wled_version(sources),
           "tool": put("wledlab.py", sources.read("wledlab.py")) if "wledlab.py" in sources.blobs else None,
           "images": {}, "lamps": {}}
    images = {}
    for name, image in table["images"].items():
        d = decisions[name]
        built = os.path.join(a.images, name + ".bin")
        if d["how"] == "build":
            if not os.path.isfile(built):
                raise BundleError(f"image {name}: its sources changed (source {d['source'][:12]}), but {built} "
                                  "was not built")
            data, vid, built_by = read_file(built), stamp, a.tag
        else:
            if os.path.exists(built):
                raise BundleError(f"image {name}: {built} was built, but its sources are those of "
                                  f"{d['from'].get('built_by') or d['from'].get('tag')}")
            o = d["from"]
            where = os.path.join(a.previous, o["path"]) if d["how"] == "carry" else \
                os.path.join(a.seed_assets or "", o["tag"], o["asset"])
            data = read_file(where)
            if sha256(data) != o["sha256"]:
                raise BundleError(f"image {name}: {where} is not the image of sha256 {o['sha256']}")
            vid, built_by = o["vid"], o.get("built_by") or o["tag"]
        actual_vid = image_vid(data)
        if actual_vid != vid:
            raise BundleError(f"image {name}: build record reports vid {actual_vid}, expected {vid}")
        vid = actual_vid
        images[name] = data
        doc["images"][name] = dict(
            put(f"images/{name}.bin", data), release=image["release"], vid=vid, usermods=image["usermods"],
            effects=put(f"images/{name}.effects.json", sources.read(image["effects"])) if image.get("effects") else None,
            source=d["source"], built_by=built_by, vid_source="image-record")
    doc["lamps"] = lamp_entries(table, sources, images, put)
    manifest = (json.dumps(doc, indent=2) + "\n").encode()
    if os.path.exists(a.out) and os.listdir(a.out):
        raise BundleError(f"{a.out} is not empty")
    for path, data in payload.items():
        os.makedirs(os.path.join(a.out, os.path.dirname(path)), exist_ok=True)
        with open(os.path.join(a.out, path), "wb") as f:
            f.write(data)
    with open(os.path.join(a.out, "bundle.json"), "wb") as f:
        f.write(manifest)
    write_tar(os.path.join(a.out, "bundle.tar.gz"), dict(payload, **{"bundle.json": manifest}))
    for name, d in decisions.items():
        print(f"{name}: {d['how']}, vid {doc['images'][name]['vid']}, built by {doc['images'][name]['built_by']}")


def entries(doc):
    if not doc["images"] or not doc["lamps"]:
        raise BundleError("a bundle needs nonempty images and lamps")
    out = [doc["tool"]] if doc.get("tool") else []
    for image in doc["images"].values():
        out += [image] + ([image["effects"]] if image.get("effects") else [])
    for key, lamp in doc["lamps"].items():
        if lamp["image"] not in doc["images"]:
            raise BundleError(f"lamp {key}: image {lamp['image']!r} is not in the bundle")
        out += lamp["cfg"] + ([lamp["presets"]] if lamp.get("presets") else []) + lamp["files"]
    return out


def verify(directory, files_only=False):
    with open(os.path.join(directory, "bundle.json"), "rb") as f:
        manifest = f.read()
    doc = json.loads(manifest)
    if doc.get("schema") != SCHEMA:
        raise BundleError(f"bundle schema {doc.get('schema')!r}: this tool reads schema {SCHEMA}")
    listed = {}
    for entry in entries(doc):
        path = entry["path"]
        if path.startswith("/") or posixpath.normpath(path) != path or ".." in path.split("/") or \
                path in ("bundle.json", "bundle.tar.gz"):
            raise BundleError(f"{path}: not a plain path inside the bundle")
        if path in listed:
            raise BundleError(f"{path} is listed twice")
        listed[path] = entry["sha256"]
        with open(os.path.join(directory, path), "rb") as f:
            if sha256(f.read()) != entry["sha256"]:
                raise BundleError(f"{path} does not have the manifest's sha256 {entry['sha256']}")
    packed = os.path.join(directory, "bundle.tar.gz")
    if os.path.exists(packed):
        with tarfile.open(packed) as tar:
            members = tar.getmembers()
            irregular = [m.name for m in members if not m.isfile()]
            names = [m.name for m in members]
            extra = sorted(set(names) - set(listed) - {"bundle.json"})
            missing = sorted((set(listed) | {"bundle.json"}) - set(names))
            if irregular or extra or missing or len(names) != len(set(names)):
                raise BundleError(f"bundle.tar.gz holds {irregular + extra} beyond the manifest, lacks {missing} "
                                  "or holds a name twice")
            for m in members:
                data = tar.extractfile(m).read()
                if (data != manifest) if m.name == "bundle.json" else (sha256(data) != listed[m.name]):
                    raise BundleError(f"bundle.tar.gz: {m.name} differs from the manifest")
    if not files_only:
        for name, image in doc["images"].items():
            actual_vid = image_vid(read_file(os.path.join(directory, image["path"])))
            if actual_vid != image["vid"]:
                raise BundleError(f"image {name}: build record reports vid {actual_vid}, manifest names {image['vid']}")
    return doc


def main(argv=None):
    p = argparse.ArgumentParser(prog="bundle.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("source-hash")
    s.add_argument("--table", required=True)
    s.add_argument("--image", required=True)
    s.add_argument("--commit", default="HEAD")
    s.add_argument("--base")
    for name in ("needs-build", "build"):
        s = sub.add_parser(name)
        s.add_argument("--table", required=True)
        s.add_argument("--tag", required=name == "build")
        s.add_argument("--commit", required=name == "build", default="HEAD")
        s.add_argument("--base")
        s.add_argument("--main", default="origin/main", help="the ref a tagged commit must be on")
        group = s.add_mutually_exclusive_group()
        group.add_argument("--previous", help="the previous bundle of the family, unpacked")
        group.add_argument("--seed", help="the family's first bundle only: the images its lamps run")
        if name == "build":
            s.add_argument("--images", required=True, help="<image>.bin of each image this release built")
            s.add_argument("--out", required=True)
            s.add_argument("--seed-assets", help="the seed's assets as <tag>/<asset>")
    s = sub.add_parser("verify")
    s.add_argument("--bundle", required=True)
    s.add_argument("--files-only", action="store_true", help="previous planning input: check files only; exits 3 because build numbers are not checked")
    s = sub.add_parser("image-vid")
    s.add_argument("--image", required=True)
    s = sub.add_parser("previous")
    s.add_argument("--family", required=True)
    s.add_argument("--tag", required=True)
    s = sub.add_parser("release")
    s.add_argument("--table", required=True)
    s.add_argument("--commit", default="HEAD")
    s.add_argument("--base")
    s.add_argument("--main", default="origin/main")
    s.add_argument("--previous", help="the newest published bundle of the family (its bundle.json); none before the first")
    s.add_argument("--date", help="the release day as YYMMDD; default: today in UTC")
    a = p.parse_args(argv)
    try:
        if a.cmd == "source-hash":
            table, repo = load_table(a.table), repo_of(a.table)
            print(source(table, a.image, Sources(Tree(repo, a.commit), base_tree(a.base)).blobs))
        elif a.cmd == "needs-build":
            table, repo = load_table(a.table), repo_of(a.table)
            commit = resolve(repo, a.commit)
            stamp = check_tag(repo, table["family"], a.tag, commit, a.main) if a.tag else None
            base = base_tree(a.base)
            seed = json.loads(read_file(a.seed)) if a.seed else None
            previous_doc = load_previous(a.previous, table) if a.previous else None
            decisions = plan(table, Sources(Tree(repo, commit), base), previous_doc, seed, base)
            check_seed(repo, decisions, commit, stamp)
            print(json.dumps([name for name, d in decisions.items() if d["how"] == "build"]))
        elif a.cmd == "build":
            build(a)
        elif a.cmd == "verify":
            doc = verify(a.bundle, files_only=a.files_only)
            boundary = "image build numbers not checked (planning input)" if a.files_only else "image build numbers match their compiled records"
            print(f"{doc['tag']}: {len(entries(doc))} files as the manifest names them; {boundary}")
            if a.files_only:
                return FILES_ONLY_EXIT
        elif a.cmd == "image-vid":
            print(image_vid(read_file(a.image)))
        elif a.cmd == "previous":
            found = previous(a.family, a.tag, sys.stdin.read().split())
            if found:
                print(found)
        elif a.cmd == "release":
            table, repo = load_table(a.table), repo_of(a.table)
            day = a.date or datetime.datetime.now(datetime.timezone.utc).strftime("%y%m%d")
            if not re.fullmatch(r"[0-9]{6}", day):
                raise BundleError(f"--date {day!r} is not YYMMDD")
            previous_doc = load_previous(a.previous, table) if a.previous else None
            print(json.dumps(release_plan(table, repo, resolve(repo, a.commit), previous_doc, day, a.main,
                                          base_tree(a.base))))
    except (BundleError, OSError, ValueError, KeyError) as e:
        print(f"bundle.py {a.cmd}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
