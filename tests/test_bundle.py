"""bundle.py: one release of a lamp family carries its images, each lamp's cfg, presets and files, and the tool.

The fixtures are throwaway git repositories: the generator reads every file from git at the release's commit.
"""
import contextlib
import copy
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import re
import shutil
import subprocess
import struct
import sys
import tarfile
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "fleet"))
import bundle  # noqa: E402

GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
       "-c", "user.name=test", "-c", "user.email=test@example.invalid"]
TABLE = {
    "family": "fleet", "inputs": ["fleet/build.sh", "fleet/patches/**"],
    "images": {
        "img_a": {"release": "ESP32", "usermods": ["AudioReactive", "Syslog"], "effects": None,
                  "inputs": ["usermods/**"], "epoch": 0},
        "img_b": {"release": "ESP32-S3_8MB_qspi", "usermods": ["AudioReactive", "Syslog"], "effects": "maps/b.json",
                  "inputs": ["glorb/**"], "epoch": 0}},
    "lamps": {
        "moon": {"image": "img_a", "cfg": ["overlays/moon.json"], "presets": "overlays/moon-presets.json",
                 "files": ["squid/arms.gif"]},
        "glorb": {"image": "img_b", "cfg": ["overlays/g.json", "overlays/over.json"], "presets": "overlays/g-presets.json",
                  "files": ["squid/arms.gif", "maps/palette0.json"]},
        "spare": {"image": "img_a", "cfg": ["overlays/moon.json"], "presets": None, "files": []}}}
FILES = {
    "fleet/build.sh": "#!/bin/sh\n",
    "fleet/wled-tag": "v16.0.1\n",
    "fleet/patches/a.patch": "a\n",
    "usermods/fx/fx.cpp": "int fx;\n",
    "glorb/fx.cpp": "int glorb;\n",
    "maps/b.json": {"220": "Hiphotic", "142": "Colorwaves"},
    "maps/palette0.json": {"palette": [0, 0, 0, 0]},
    "overlays/moon.json": {"id": {"name": "Moon"}},
    "overlays/moon-presets.json": {"0": {}, "1": {"n": "Arms", "seg": [{"fx": 142, "n": "arms.gif"}]}},
    "overlays/g.json": {"id": {"name": "G"}},
    "overlays/over.json": {"light": {"gc": {"col": 2.8}}, "wledlab": {"info": {"gamma": "source-0.14.4"}}},
    # 53 is WLED's own Image effect, 142 and 220 the usermod's as the map names them; a playlist names no effect.
    "overlays/g-presets.json": {"1": {"n": "Hiphotic", "seg": [{"fx": 220}, {"fx": 53, "n": "arms.gif"}]},
                                "2": {"n": "Waves", "seg": [{"fx": 142}]}, "3": {"playlist": {"ps": [1, 2]}}},
    "squid/arms.gif": b"GIF89a arms",
    "wledlab.py": "print('tool')\n",
    "CHANGELOG.md": "# Changelog\n",
}
IMAGE_PAYLOADS = {"img_a": b"image a", "img_b": b"image b reports source-0.14.4"}


def application_image(segment):
    header = bytearray(24)
    header[0], header[1], header[23] = 0xE9, 1, 1
    raw = bytes(header) + struct.pack("<II", 0x3F400020, len(segment)) + segment
    checksum = 0xEF
    for byte in segment:
        checksum ^= byte
    raw += bytes(15 - len(raw) % 16) + bytes([checksum])
    return raw + hashlib.sha256(raw).digest()


def firmware(vid, payload=b""):
    return application_image(struct.pack("<12sI", b"WLED-VID-v1", vid) + payload)


IMAGES = {name: firmware(2612010, payload) for name, payload in IMAGE_PAYLOADS.items()}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = bundle.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class Repo:
    """A throwaway repository with the family above, whose main is also its origin/main."""

    def __init__(self, test, table=None, files=None):
        self.dir = tempfile.mkdtemp(prefix="bundle-test-")
        test.addCleanup(shutil.rmtree, self.dir)
        self.git("init", "-q", "-b", "main")
        self.table = os.path.join(self.dir, "fleet", "bundle-fleet.json")
        self.write({path: data for path, data in dict(FILES, **(files or {})).items() if data is not None})
        self.set_table(table or TABLE)

    def git(self, *args):
        return subprocess.run(GIT + ["-C", self.dir, *args], check=True, capture_output=True, text=True).stdout.strip()

    def write(self, files):
        for path, content in files.items():
            full = os.path.join(self.dir, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            if content is None:
                os.remove(full)
                continue
            data = content if isinstance(content, bytes) else (
                content if isinstance(content, str) else json.dumps(content)).encode()
            with open(full, "wb") as f:
                f.write(data)

    def set_table(self, table):
        self.write({"fleet/bundle-fleet.json": table})

    def commit(self, files=None, on_main=True):
        self.write(files or {})
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        head = self.git("rev-parse", "HEAD")
        if on_main:
            self.git("update-ref", "refs/remotes/origin/main", head)
        return head

    def tag(self, stamp, commit, family="fleet"):
        name = f"{family}-{stamp}-{commit[:7]}"
        self.git("tag", name, commit)
        return name

    def images(self, test, images=None):
        folder = tempfile.mkdtemp(prefix="bundle-images-")
        test.addCleanup(shutil.rmtree, folder)
        for name, data in (IMAGES if images is None else images).items():
            with open(os.path.join(folder, name + ".bin"), "wb") as f:
                f.write(data)
            with open(os.path.join(folder, name + ".elf"), "wb") as f:
                f.write(b"\x7fELF " + data)
        return folder

    def out(self, test):
        folder = tempfile.mkdtemp(prefix="bundle-out-")
        test.addCleanup(shutil.rmtree, folder)
        return os.path.join(folder, "bundle")

    def build(self, test, tag, commit, images=None, *extra):
        out = self.out(test)
        if images is None:
            images = {name: firmware(int(tag.split("-")[1]), payload) for name, payload in IMAGE_PAYLOADS.items()}
        code, stdout, err = run("build", "--table", self.table, "--images", self.images(test, images), "--tag", tag,
                                "--commit", commit, "--out", out, *extra)
        return code, out, err

    def needs_build(self, *extra):
        code, stdout, err = run("needs-build", "--table", self.table, *extra)
        return code, (json.loads(stdout) if code == 0 else None), err


def manifest(out):
    with open(os.path.join(out, "bundle.json")) as f:
        return json.load(f)


def listed(doc):
    entries = [doc["tool"]] if doc["tool"] else []
    for image in doc["images"].values():
        entries += [image] + ([image["effects"]] if image["effects"] else [])
    for lamp in doc["lamps"].values():
        entries += lamp["cfg"] + ([lamp["presets"]] if lamp["presets"] else []) + lamp["files"]
    return entries


class Manifest(unittest.TestCase):
    def test_verify_refuses_a_bundle_without_required_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, "bundle.json"), "w") as f:
                json.dump({"schema": 1, "tag": "empty", "images": {}, "lamps": {}, "tool": None}, f)
            code, out, err = run("verify", "--bundle", directory)
        self.assertEqual(code, 1)
        self.assertIn("images and lamps", err)
        self.assertNotIn("0 files", out)

    def test_the_manifest_lists_every_lamp_file_with_its_hash_and_the_tar_holds_exactly_them(self):
        repo = Repo(self)
        commit = repo.commit()
        tag = repo.tag("2612010", commit)
        code, out, err = repo.build(self, tag, commit)
        self.assertEqual(code, 0, err)
        doc = manifest(out)
        self.assertEqual({k: doc[k] for k in ("schema", "family", "tag", "commit", "wled")},
                         {"schema": 1, "family": "fleet", "tag": tag, "commit": commit, "wled": "16.0.1"})
        self.assertEqual(doc["tool"], {"path": "wledlab.py", "sha256": sha(b"print('tool')\n")})
        code, source_a, _ = run("source-hash", "--table", repo.table, "--image", "img_a", "--commit", commit)
        self.assertEqual(code, 0)
        self.assertEqual(doc["images"]["img_a"], {
            "path": "images/img_a.bin", "sha256": sha(IMAGES["img_a"]), "release": "ESP32", "vid": 2612010,
            "usermods": ["AudioReactive", "Syslog"], "effects": None, "source": source_a.strip(), "built_by": tag, "vid_source": "image-record"})
        self.assertEqual(doc["images"]["img_b"]["effects"], {
            "path": "images/img_b.effects.json", "sha256": sha(json.dumps(FILES["maps/b.json"]).encode())})
        self.assertEqual(doc["lamps"]["moon"], {
            "image": "img_a",
            "cfg": [{"path": "lamps/moon/cfg/0-moon.json", "sha256": sha(json.dumps(FILES["overlays/moon.json"]).encode())}],
            "presets": {"path": "lamps/moon/presets.json",
                        "sha256": sha(json.dumps(FILES["overlays/moon-presets.json"]).encode())},
            "files": [{"path": "lamps/moon/files/arms.gif", "name": "arms.gif", "sha256": sha(b"GIF89a arms")}]})
        self.assertEqual([c["path"] for c in doc["lamps"]["glorb"]["cfg"]],
                         ["lamps/glorb/cfg/0-g.json", "lamps/glorb/cfg/1-over.json"])
        self.assertEqual([f["name"] for f in doc["lamps"]["glorb"]["files"]], ["arms.gif", "palette0.json"])
        self.assertIsNone(doc["lamps"]["spare"]["presets"])
        self.assertEqual(doc["lamps"]["spare"]["files"], [])
        for entry in listed(doc):
            with open(os.path.join(out, entry["path"]), "rb") as f:
                self.assertEqual(sha(f.read()), entry["sha256"], entry["path"])
        with tarfile.open(os.path.join(out, "bundle.tar.gz")) as tar:
            members = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
            self.assertEqual(len(members), len(tar.getmembers()))
        self.assertEqual(set(members), {"bundle.json"} | {e["path"] for e in listed(doc)})
        self.assertEqual(json.loads(members["bundle.json"]), doc)
        for entry in listed(doc):
            self.assertEqual(sha(members[entry["path"]]), entry["sha256"], entry["path"])
        self.assertFalse([name for name in members if name.endswith(".elf")])
        self.assertEqual(run("verify", "--bundle", out)[0], 0)

    def test_the_manifest_names_no_syslog_collector(self):
        # The bundle is published; where the lamps send their syslog is the rollout's to say (wledlab.py deploy).
        flags = '[fleet]\nbuild_flags = -D SYSLOG_EVENTS_HOST=\\"192.0.2.41\\" -D SYSLOG_EVENTS_PORT=1515\n'
        repo = Repo(self, files={"fleet/platformio_override.ini": flags})
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        self.assertNotIn("192.0.2.41", json.dumps(manifest(out)))

    def test_a_repository_without_the_tool_carries_none(self):
        repo = Repo(self, files={"wledlab.py": None})
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        self.assertIsNone(manifest(out)["tool"])

    def test_verify_refuses_a_file_the_manifest_does_not_name_by_its_hash(self):
        repo = Repo(self)
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        with open(os.path.join(out, "lamps", "moon", "presets.json"), "ab") as f:
            f.write(b" ")
        code, _, err = run("verify", "--bundle", out)
        self.assertEqual(code, 1)
        self.assertIn("lamps/moon/presets.json", err)

    def test_verify_refuses_a_tar_that_holds_more_than_the_manifest(self):
        repo = Repo(self)
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        with tarfile.open(os.path.join(out, "bundle.tar.gz")) as tar:
            members = [(m, tar.extractfile(m).read()) for m in tar]
        with tarfile.open(os.path.join(out, "bundle.tar.gz"), "w:gz") as tar:
            for member, data in members + [(tarfile.TarInfo("extra.bin"), b"x")]:
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
        code, _, err = run("verify", "--bundle", out)
        self.assertEqual(code, 1)
        self.assertIn("extra.bin", err)

    def test_verify_refuses_an_unknown_schema(self):
        repo = Repo(self)
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        doc = manifest(out)
        doc["schema"] = 2
        with open(os.path.join(out, "bundle.json"), "w") as f:
            json.dump(doc, f)
        os.remove(os.path.join(out, "bundle.tar.gz"))
        code, _, err = run("verify", "--bundle", out)
        self.assertEqual(code, 1)
        self.assertIn("schema", err)

    def built(self):
        repo = Repo(self)
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        return out

    def rewrite_tar(self, out, change):
        path = os.path.join(out, "bundle.tar.gz")
        with tarfile.open(path) as tar:
            members = [(m.name, tar.extractfile(m).read()) for m in tar]
        with tarfile.open(path, "w:gz") as tar:
            for name, data in change(members):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))

    def rewrite_manifest(self, out, change):
        doc = manifest(out)
        change(doc)
        with open(os.path.join(out, "bundle.json"), "w") as f:
            json.dump(doc, f)
        os.remove(os.path.join(out, "bundle.tar.gz"))

    def test_verify_refuses_a_tar_that_differs_from_the_manifest_or_its_files(self):
        changes = {
            "lacks a member": lambda ms: [(n, d) for n, d in ms if n != "images/img_a.bin"],
            "member with other bytes": lambda ms: [(n, d + b"x" if n == "images/img_a.bin" else d) for n, d in ms],
            "other bundle.json": lambda ms: [(n, d + b" " if n == "bundle.json" else d) for n, d in ms],
            "a name twice": lambda ms: ms + [ms[0]]}
        for label, change in changes.items():
            out = self.built()
            self.assertEqual(run("verify", "--bundle", out)[0], 0)
            self.rewrite_tar(out, change)
            self.assertEqual(run("verify", "--bundle", out)[0], 1, label)

    def test_verify_refuses_a_path_outside_the_bundle_and_a_path_listed_twice(self):
        def escape(doc):
            doc["lamps"]["moon"]["files"][0]["path"] = "../arms.gif"
            with open(os.path.join(out, "..", "arms.gif"), "wb") as f:
                f.write(FILES["squid/arms.gif"])

        def twice(doc):
            doc["lamps"]["spare"]["cfg"] = doc["lamps"]["moon"]["cfg"]
        for label, change, word in (("outside", escape, "../arms.gif"), ("twice", twice, "lamps/moon/cfg/0-moon.json")):
            out = self.built()
            self.assertEqual(run("verify", "--bundle", out)[0], 0)
            self.rewrite_manifest(out, change)
            code, _, err = run("verify", "--bundle", out)
            self.assertEqual(code, 1, label)
            self.assertIn(word, err, label)

    def test_the_same_build_twice_gives_the_same_bytes(self):
        repo = Repo(self)
        commit = repo.commit()
        tag = repo.tag("2612010", commit)
        outs = [repo.build(self, tag, commit)[1] for _ in range(2)]

        def tree(out):
            found = {}
            for root, _, names in os.walk(out):
                for name in names:
                    with open(os.path.join(root, name), "rb") as f:
                        found[os.path.relpath(os.path.join(root, name), out)] = f.read()
            return found
        self.assertEqual(tree(outs[0]), tree(outs[1]))
        self.assertIn("bundle.tar.gz", tree(outs[0]))


class ImageIdentity(unittest.TestCase):
    def test_build_refuses_an_image_with_a_stale_or_missing_build_record(self):
        for candidate in (firmware(2611300, b"image a"), application_image(b"image a"),
                          b"\xe9 legacy image with no build record"):
            with self.subTest(candidate=candidate[:24]):
                repo = Repo(self)
                commit = repo.commit()
                images = {"img_a": candidate, "img_b": firmware(2612010, b"source-0.14.4")}
                code, _, err = repo.build(self, repo.tag("2612010", commit), commit, images)
                self.assertEqual(code, 1)
                self.assertIn("image", err)

    def test_verify_refuses_a_manifest_build_number_the_image_does_not_report(self):
        repo = Repo(self)
        commit = repo.commit()
        images = {"img_a": firmware(2612010), "img_b": firmware(2612010, b"source-0.14.4")}
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit, images)
        self.assertEqual(code, 0, err)
        doc = manifest(out)
        doc["images"]["img_a"]["vid"] = 2612049
        with open(os.path.join(out, "bundle.json"), "w") as f:
            json.dump(doc, f)
        os.remove(os.path.join(out, "bundle.tar.gz"))
        code, _, err = run("verify", "--bundle", out)
        self.assertEqual(code, 1)
        self.assertIn("2612010", err)
        self.assertIn("2612049", err)

    def test_release_build_step_checks_the_image_instead_of_the_source_header(self):
        with open(os.path.join(ROOT, ".github/workflows/fleet-release.yml")) as f:
            workflow = f.read()
        step = workflow.split("      - name: Build\n", 1)[1].split("\n      #", 1)[0]
        block = step.split("        run: |\n", 1)[1]
        block = "\n".join(line[10:] for line in block.splitlines())
        with tempfile.TemporaryDirectory() as directory:
            work = os.path.join(directory, "repo")
            os.makedirs(os.path.join(work, "fleet", "out"))
            os.makedirs(os.path.join(directory, "WLED", "wled00"))
            with open(os.path.join(directory, "WLED", "wled00", "wled.h"), "w") as f:
                f.write("#define VERSION 2612010\n")
            shutil.copyfile(os.path.join(ROOT, "fleet", "bundle.py"), os.path.join(work, "fleet", "bundle.py"))
            shutil.copyfile(os.path.join(ROOT, "wledlab.py"), os.path.join(work, "wledlab.py"))
            for path in ("pip", "fleet/build.sh"):
                with open(os.path.join(work, path), "w") as f:
                    f.write("#!/usr/bin/env sh\nexit 0\n")
                os.chmod(os.path.join(work, path), 0o755)
            for vid, expected in ((2611300, 1), (2612010, 0)):
                with self.subTest(vid=vid):
                    with open(os.path.join(work, "fleet", "out", "fleet_esp32.bin"), "wb") as f:
                        f.write(firmware(vid))
                    result = subprocess.run(["bash", "-euo", "pipefail", "-c", block], cwd=work,
                                            env=os.environ | {"PATH": work + os.pathsep + os.environ["PATH"],
                                                              "FLEET_ENV": "fleet_esp32", "WLED_VID": "2612010"},
                                            capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    if expected:
                        self.assertIn("2611300", result.stdout + result.stderr)

    def test_only_a_whole_image_with_one_loaded_record_has_a_build_number(self):
        good = firmware(2612010)
        self.assertEqual(bundle.image_vid(good), 2612010)
        self.assertIsNone(bundle.wledlab.image_vid(application_image(b"no record")))  # only deploy takes this
        record = struct.pack("<12sI", b"WLED-VID-v1", 2612010)
        for data in (b"\xe9", good[:-1], good + b"x", good[:40] + b"x" + good[41:],
                     application_image(b"no record"), application_image(record * 2),
                     application_image(b"WLED-VID-v1\0"), application_image(b"no record") + record):
            with self.subTest(data=data[:24]), self.assertRaises(bundle.BundleError):
                bundle.image_vid(data)

    def test_the_compiled_record_is_the_value_the_info_assignment_reports(self):
        compiler = shutil.which("c++")
        if compiler is None:
            self.skipTest("c++ is required for the build-record fragment")
        with open(os.path.join(ROOT, "fleet", "patches", "build-vid.patch")) as f:
            added = [line[1:] for line in f.read().splitlines() if line.startswith("+") and not line.startswith("+++")]
        assignment = [line for line in added if line.strip().startswith('root[F("vid")]')]
        self.assertEqual(len(assignment), 1)
        declaration = "\n".join(line for line in added if line not in assignment)
        program = """#include <cstdint>
#include <iostream>
#define VERSION 2612010
#define F(x) x
""" + declaration + """
struct Root {
  uint32_t value = 0;
  Root& operator[](const char*) { return *this; }
  void operator=(uint32_t vid) { value = vid; }
};
int main() {
  Root root;
""" + assignment[0] + """
  std::cout << root.value << std::endl;
  const volatile unsigned char* bytes = reinterpret_cast<const volatile unsigned char*>(&wledBuildIdentity);
  for (unsigned i = 0; i < sizeof(wledBuildIdentity); ++i) std::cout.put(bytes[i]);
}
"""
        with tempfile.TemporaryDirectory() as directory:
            source, binary = os.path.join(directory, "identity.cpp"), os.path.join(directory, "identity")
            with open(source, "w") as f:
                f.write(program)
            subprocess.run([compiler, "-std=c++11", "-O2", source, "-o", binary], check=True, capture_output=True, timeout=30)
            reported, record = subprocess.check_output([binary], timeout=10).split(b"\n", 1)
        self.assertEqual(len(record), 16)
        self.assertEqual(int(reported), 2612010)
        self.assertEqual(bundle.image_vid(application_image(record)), int(reported))

    def test_legacy_previous_images_are_rebuilt_and_file_only_checks_stay_partial(self):
        repo = Repo(self)
        commit = repo.commit()
        _, previous, _ = repo.build(self, repo.tag("2612010", commit), commit)
        doc = manifest(previous)
        for name, image in doc["images"].items():
            image.pop("vid_source")
            data = b"legacy image without a compiled record"
            image["sha256"] = sha(data)
            with open(os.path.join(previous, image["path"]), "wb") as f:
                f.write(data)
        with open(os.path.join(previous, "bundle.json"), "w") as f:
            json.dump(doc, f)
        os.remove(os.path.join(previous, "bundle.tar.gz"))
        self.assertEqual(run("verify", "--bundle", previous)[0], 1)
        code, out, err = run("verify", "--bundle", previous, "--files-only")
        self.assertEqual(code, 3, err)
        self.assertIn("image build numbers not checked", out)
        commit = repo.commit({"CHANGELOG.md": "new content"})
        tag = repo.tag("2612011", commit)
        self.assertEqual(repo.needs_build("--tag", tag, "--commit", commit, "--previous", previous)[1], ["img_a", "img_b"])
        code, _, err = repo.build(self, tag, commit, None, "--previous", previous)
        self.assertEqual(code, 0, err)

    def test_legacy_seed_rebuild_preserves_the_existing_stamp_floor(self):
        repo, commit, seed, _ = Seed.seeded(self, {"CHANGELOG.md": "new content"})
        with open(seed) as f:
            data = json.load(f)
        for image in data["images"].values():
            image.pop("vid_source")
        with open(seed, "w") as f:
            json.dump(data, f)
        code, _, err = repo.needs_build("--tag", repo.tag("2611300", commit), "--commit", commit, "--seed", seed)
        self.assertEqual(code, 1, err)
        self.assertIn("not above the seed", err)

    def test_carried_and_adopted_numbers_are_read_from_the_image_again(self):
        repo = Repo(self)
        commit = repo.commit()
        _, previous, _ = repo.build(self, repo.tag("2612010", commit), commit)
        doc = manifest(previous)
        doc["images"]["img_a"]["vid"] = 2611300
        with open(os.path.join(previous, "bundle.json"), "w") as f:
            json.dump(doc, f)
        commit = repo.commit({"CHANGELOG.md": "new content"})
        code, _, err = repo.build(self, repo.tag("2612011", commit), commit, {}, "--previous", previous)
        self.assertEqual(code, 1, err)
        self.assertIn("build record reports vid 2612010, expected 2611300", err)
        repo, commit, seed, assets = Seed.seeded(self, {"CHANGELOG.md": "new content"})
        with open(seed) as f:
            data = json.load(f)
        data["images"]["img_a"]["vid"] = 2611290
        with open(seed, "w") as f:
            json.dump(data, f)
        code, _, err = repo.build(self, repo.tag("2612010", commit), commit, {}, "--seed", seed, "--seed-assets", assets)
        self.assertEqual(code, 1, err)
        self.assertIn("build record reports vid 2611300, expected 2611290", err)
        for image in data["images"].values():
            image.pop("vid_source")
        with open(seed, "w") as f:
            json.dump(data, f)
        self.assertEqual(repo.needs_build("--commit", commit, "--seed", seed)[1], ["img_a", "img_b"])

    def test_previous_fetch_accepts_only_the_named_partial_check_and_refuses_bad_files(self):
        repo = Repo(self)
        commit = repo.commit()
        _, previous, _ = repo.build(self, repo.tag("2612010", commit), commit)
        with open(os.path.join(ROOT, ".github/workflows/fleet-release.yml")) as f:
            step = f.read().split("      - name: Fetch the previous bundle\n", 1)[1].split("\n      - name:", 1)[0]
        block = "\n".join(line[10:] for line in step.split("        run: |\n", 1)[1].splitlines())
        with open(os.path.join(previous, "bundle.tar.gz"), "rb") as f:
            archive = f.read()
        for failure in ("none", "content", "command"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                os.makedirs(os.path.join(directory, "fleet"))
                shutil.copyfile(os.path.join(ROOT, "fleet", "bundle.py"), os.path.join(directory, "fleet", "bundle.py"))
                shutil.copyfile(os.path.join(ROOT, "wledlab.py"), os.path.join(directory, "wledlab.py"))
                with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
                    payload = {m.name: tar.extractfile(m).read() for m in tar}
                doc = json.loads(payload["bundle.json"])
                for image in doc["images"].values():
                    image.pop("vid_source")
                    payload[image["path"]] = b"legacy image without a compiled record"
                    image["sha256"] = sha(payload[image["path"]])
                payload["bundle.json"] = json.dumps(doc).encode()
                if failure == "content":
                    payload["images/img_a.bin"] += b"bad"
                bundle.write_tar(os.path.join(directory, "input.tar.gz"), payload)
                with open(os.path.join(directory, "gh"), "w") as f:
                    f.write("#!/usr/bin/env sh\nmkdir -p download\ncp input.tar.gz download/bundle.tar.gz\n")
                os.chmod(os.path.join(directory, "gh"), 0o755)
                if failure == "command":
                    with open(os.path.join(directory, "python3"), "w") as f:
                        f.write("#!/usr/bin/env sh\nexit 2\n")
                    os.chmod(os.path.join(directory, "python3"), 0o755)
                result = subprocess.run(["bash", "-euo", "pipefail", "-c", block], cwd=directory,
                                        env=os.environ | {"PATH": directory + os.pathsep + os.environ["PATH"],
                                                          "PREVIOUS": "previous", "GITHUB_REPOSITORY": "example/repo"},
                                        capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0 if failure == "none" else 1, result.stdout + result.stderr)
                self.assertIn("image build numbers not checked" if failure == "none" else "file check failed", result.stdout)


class Refusals(unittest.TestCase):
    def assert_refused(self, repo, words, images=None):
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit, images)
        self.assertEqual(code, 1, err)
        for word in words:
            self.assertIn(word, err)
        self.assertFalse(os.path.exists(os.path.join(out, "bundle.json")))

    def test_a_missing_file_fails_the_build(self):
        table = copy.deepcopy(TABLE)
        table["lamps"]["moon"]["files"].append("squid/missing.gif")
        self.assert_refused(Repo(self, table), ["moon", "squid/missing.gif"])

    def test_a_file_tracked_nowhere_but_on_disk_fails_the_build(self):
        table = copy.deepcopy(TABLE)
        table["lamps"]["moon"]["files"].append("squid/untracked.gif")
        repo = Repo(self, table)
        commit = repo.commit()
        repo.write({"squid/untracked.gif": b"GIF89a"})
        code, _, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 1)
        self.assertIn("squid/untracked.gif", err)

    def test_an_effect_id_outside_the_map_fails_the_build(self):
        # 221 and 222 are effects of WLED 16.1.0 that an image with an effect map does not take (FLEET_STOCK_FX_BELOW
        # 220), 230 lies above every WLED effect, 169 in a slot WLED leaves to usermods: only the map vouches for them.
        for fx in (221, 222, 230, 169):
            presets = copy.deepcopy(FILES["overlays/g-presets.json"])
            presets["2"]["seg"][0]["fx"] = fx
            self.assert_refused(Repo(self, files={"overlays/g-presets.json": presets}), ["glorb", f"fx {fx}", "preset 2"])

    def test_a_lamp_without_an_effect_map_has_no_id_check(self):
        repo = Repo(self, files={"overlays/moon-presets.json": {"1": {"seg": [{"fx": 250}]}}})
        commit = repo.commit()
        self.assertEqual(repo.build(self, repo.tag("2612010", commit), commit)[0], 0)

    def test_a_table_that_names_a_wled_version_or_a_tag_file_that_holds_none_is_refused(self):
        self.assert_refused(Repo(self, dict(TABLE, wled="16.0.1")), ["names a WLED version", "fleet/wled-tag"])
        for text in ("16.0.1\n", "v16.0\n", "main\n", ""):
            self.assert_refused(Repo(self, files={"fleet/wled-tag": text}), ["fleet/wled-tag", "no WLED release tag"])
        self.assert_refused(Repo(self, files={"fleet/wled-tag": None}), ["fleet/wled-tag", "not tracked"])

    def test_a_tag_file_the_build_refuses_is_refused_when_the_images_are_planned(self):
        # WLED has tagged v0.15.1.beta1: a pull request with such a tag must not pass its plan and fail at publish.
        repo = Repo(self, files={"fleet/wled-tag": "v16.2.0.beta1\n"})
        commit = repo.commit()
        for command in (("needs-build", "--table", repo.table, "--commit", commit),
                        ("release", "--table", repo.table, "--commit", commit, "--date", "261207")):
            code, stdout, err = run(*command)
            self.assertEqual((code, stdout), (1, ""), err)
            self.assertIn("no WLED release tag", err)

    def test_an_unmet_wledlab_condition_fails_the_build(self):
        images = dict(IMAGES, img_b=firmware(2612010, b"image b without the gamma string"))
        self.assert_refused(Repo(self), ["glorb", "overlays/over.json", "source-0.14.4", "img_b"], images)

    def test_two_files_of_one_name_on_a_lamp_fail_the_build(self):
        table = copy.deepcopy(TABLE)
        table["lamps"]["moon"]["files"].append("maps/arms.gif")
        self.assert_refused(Repo(self, table, {"maps/arms.gif": b"GIF89a other"}), ["moon", "arms.gif"])

    def test_a_segment_given_as_one_object_is_checked_and_an_fx_that_is_no_integer_is_refused(self):
        # WLED reads a lone segment object as the first segment (json.cpp deserializeState).
        for seg, word in (({"fx": 222}, "fx 222"), ([{"fx": "222"}], "'222'"), ([{"fx": True}], "True")):
            presets = copy.deepcopy(FILES["overlays/g-presets.json"])
            presets["2"]["seg"] = seg
            self.assert_refused(Repo(self, files={"overlays/g-presets.json": presets}), ["glorb", "preset 2", word])

    def test_a_lamp_file_name_the_rollout_tool_does_not_write_is_refused(self):
        # WLED 16.0.1 matches names by substring: an upload whose name holds "cfg.json" restarts the lamp, one holding
        # "sec" is never served (file.cpp), so its read-back fails; a file "index.*" stands in for its own page.
        for name in ("presets.json", "cfg.json", "tyclamps.json", ".arms.gif", "arms one.gif", "-arms.gif",
                     "old-cfg.json", "cfg.json.gif", "secret.gif", "insect.gif", "index.htm", "index.gif"):
            table = copy.deepcopy(TABLE)
            table["lamps"]["moon"]["files"] = ["squid/" + name]
            self.assert_refused(Repo(self, table, {"squid/" + name: b"x"}), ["moon", name])

    def test_a_lamp_file_name_that_only_resembles_them_is_kept(self):
        table = copy.deepcopy(TABLE)
        table["lamps"]["moon"]["files"] = ["squid/index-arms.gif", "squid/cfg-arms.gif"]
        repo = Repo(self, table, {"squid/index-arms.gif": b"x", "squid/cfg-arms.gif": b"y"})
        commit = repo.commit()
        code, out, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)
        self.assertEqual([f["name"] for f in manifest(out)["lamps"]["moon"]["files"]], ["index-arms.gif", "cfg-arms.gif"])

    def test_a_cfg_that_is_no_object_or_asks_for_no_string_is_refused(self):
        for cfg, word in (([1, 2], "no JSON object"), ({"wledlab": {"info": {"exoy_output": 2.8}}}, "2.8")):
            self.assert_refused(Repo(self, files={"overlays/g.json": cfg}), ["glorb", "overlays/g.json", word])

    def test_the_condition_is_the_merged_cfgs_as_the_lamp_gets_one_write(self):
        # The tool merges the cfg list, a later file's key winning: only the last condition on a key reaches the lamp.
        repo = Repo(self, files={"overlays/g.json": {"id": {"name": "G"}, "wledlab": {"info": {"gamma": "none-here"}}}})
        commit = repo.commit()
        code, _, err = repo.build(self, repo.tag("2612010", commit), commit)
        self.assertEqual(code, 0, err)

    def test_a_nonempty_out_is_refused(self):
        repo = Repo(self)
        commit = repo.commit()
        out = repo.out(self)
        os.makedirs(out)
        with open(os.path.join(out, "stale"), "w") as f:
            f.write("x")
        code, _, err = run("build", "--table", repo.table, "--images", repo.images(self), "--tag",
                           repo.tag("2612010", commit), "--commit", commit, "--out", out)
        self.assertEqual(code, 1)
        self.assertIn("not empty", err)
        self.assertEqual(os.listdir(out), ["stale"])

    def test_an_input_glob_star_stays_in_its_directory_and_matches_whole_paths(self):
        self.assertTrue(bundle.glob("usermods/*.cpp").match("usermods/fx.cpp"))
        self.assertFalse(bundle.glob("usermods/*.cpp").match("usermods/fx/fx.cpp"))
        self.assertTrue(bundle.glob("usermods/**").match("usermods/fx/fx.cpp"))
        self.assertFalse(bundle.glob("fleet/build.sh").match("fleet/build.sh.orig"))
        self.assertFalse(bundle.glob("fleet/build.sh").match("xfleet/build.sh"))

    def test_the_wled_version_is_part_of_every_source(self):
        repo = Repo(self)
        commit = repo.commit()
        before = run("source-hash", "--table", repo.table, "--image", "img_a", "--commit", commit)[1]
        bumped = repo.commit({"fleet/wled-tag": "v16.0.2\n"})
        self.assertNotEqual(run("source-hash", "--table", repo.table, "--image", "img_a", "--commit", bumped)[1], before)
        # Its text decides, not the file's place in the tree: the same tag again is the same source.
        again = repo.commit({"fleet/wled-tag": "v16.0.1\n"})
        self.assertEqual(run("source-hash", "--table", repo.table, "--image", "img_a", "--commit", again)[1], before)

    def test_an_input_that_matches_no_tracked_file_fails(self):
        table = copy.deepcopy(TABLE)
        table["images"]["img_a"]["inputs"].append("usermods/typo/**")
        repo = Repo(self, table)
        commit = repo.commit()
        code, _, err = run("source-hash", "--table", repo.table, "--image", "img_a", "--commit", commit)
        self.assertEqual(code, 1)
        self.assertIn("usermods/typo/**", err)


class CarryForward(unittest.TestCase):
    def first_release(self, repo):
        commit = repo.commit()
        tag = repo.tag("2612010", commit)
        code, out, err = repo.build(self, tag, commit)
        self.assertEqual(code, 0, err)
        return tag, out

    def test_an_image_whose_source_is_unchanged_is_carried_with_its_file_hash_vid_and_builder(self):
        repo = Repo(self)
        first, previous = self.first_release(repo)
        presets = dict(FILES["overlays/moon-presets.json"], **{"2": {"n": "New", "seg": [{"fx": 0}]}})
        commit = repo.commit({"CHANGELOG.md": "# Changelog\n\n- new look\n", "overlays/moon-presets.json": presets})
        tag = repo.tag("2612011", commit)
        self.assertEqual(repo.needs_build("--tag", tag, "--commit", commit, "--previous", previous)[1], [])
        code, out, err = repo.build(self, tag, commit, {}, "--previous", previous)
        self.assertEqual(code, 0, err)
        old, new = manifest(previous), manifest(out)
        self.assertEqual(new["images"], old["images"])
        self.assertEqual(new["images"]["img_a"]["vid"], 2612010)
        self.assertEqual(new["images"]["img_a"]["built_by"], first)
        with open(os.path.join(out, "images", "img_a.bin"), "rb") as f:
            self.assertEqual(f.read(), IMAGES["img_a"])
        self.assertNotEqual(new["lamps"]["moon"]["presets"], old["lamps"]["moon"]["presets"])

    def test_an_epoch_bump_or_a_changed_input_rebuilds_that_image_only(self):
        repo = Repo(self)
        first, previous = self.first_release(repo)
        table = copy.deepcopy(TABLE)
        table["images"]["img_a"]["epoch"] = 1
        repo.set_table(table)
        commit = repo.commit()
        self.assertEqual(repo.needs_build("--commit", commit, "--previous", previous)[1], ["img_a"])
        repo.set_table(TABLE)
        commit = repo.commit({"glorb/fx.cpp": "int glorb = 1;\n"})
        self.assertEqual(repo.needs_build("--commit", commit, "--previous", previous)[1], ["img_b"])
        tag = repo.tag("2612020", commit)
        code, out, err = repo.build(self, tag, commit, {}, "--previous", previous)
        self.assertEqual(code, 1)
        self.assertIn("img_b", err)
        self.assertIn("was not built", err)
        rebuilt = {"img_b": firmware(2612020, b"image b rebuilt source-0.14.4")}
        code, out, err = repo.build(self, tag, commit, rebuilt, "--previous", previous)
        self.assertEqual(code, 0, err)
        doc = manifest(out)
        self.assertEqual((doc["images"]["img_b"]["vid"], doc["images"]["img_b"]["built_by"]), (2612020, tag))
        self.assertEqual(doc["images"]["img_b"]["sha256"], sha(rebuilt["img_b"]))
        self.assertEqual((doc["images"]["img_a"]["vid"], doc["images"]["img_a"]["built_by"]), (2612010, first))

    def test_a_build_of_an_unchanged_image_is_refused(self):
        repo = Repo(self)
        first, previous = self.first_release(repo)
        commit = repo.commit({"CHANGELOG.md": "# Changelog\n\n- docs\n"})
        code, _, err = repo.build(self, repo.tag("2612011", commit), commit, None, "--previous", previous)
        self.assertEqual(code, 1)
        self.assertIn("img_a", err)

    def test_without_a_previous_bundle_or_seed_every_image_is_built(self):
        repo = Repo(self)
        commit = repo.commit()
        self.assertEqual(repo.needs_build("--commit", commit)[1], ["img_a", "img_b"])

    def test_a_changed_effect_map_rebuilds_its_image(self):
        # A carried image keeps its map's ids: a map that gains one names an effect the carried build never checked.
        repo = Repo(self)
        first, previous = self.first_release(repo)
        presets = copy.deepcopy(FILES["overlays/g-presets.json"])
        presets["2"]["seg"][0]["fx"] = 222
        commit = repo.commit({"maps/b.json": dict(FILES["maps/b.json"], **{"222": "New"}),
                              "overlays/g-presets.json": presets})
        tag = repo.tag("2612011", commit)
        self.assertEqual(repo.needs_build("--tag", tag, "--commit", commit, "--previous", previous)[1], ["img_b"])
        code, _, err = repo.build(self, tag, commit, {}, "--previous", previous)
        self.assertEqual(code, 1)
        self.assertIn("img_b", err)

    def test_a_carried_image_that_is_not_the_previous_bundles_is_refused(self):
        repo = Repo(self)
        first, previous = self.first_release(repo)
        with open(os.path.join(previous, "images", "img_a.bin"), "ab") as f:
            f.write(b"x")
        commit = repo.commit({"CHANGELOG.md": "y\n"})
        code, _, err = repo.build(self, repo.tag("2612011", commit), commit, {}, "--previous", previous)
        self.assertEqual(code, 1)
        self.assertIn("img_a", err)

    def test_a_previous_bundle_of_another_family_or_schema_is_refused(self):
        for key, value in (("family", "exoy"), ("schema", 2)):
            repo = Repo(self)
            first, previous = self.first_release(repo)
            doc = manifest(previous)
            doc[key] = value
            with open(os.path.join(previous, "bundle.json"), "w") as f:
                json.dump(doc, f)
            commit = repo.commit({"CHANGELOG.md": "y\n"})
            code, _, err = repo.needs_build("--tag", repo.tag("2612011", commit), "--commit", commit, "--previous", previous)
            self.assertEqual(code, 1, key)
            self.assertIn(str(value), err, key)


class Seed(unittest.TestCase):
    def seeded(self, change, repo=None):
        repo = repo or Repo(self)
        old = repo.commit({"CHANGELOG.md": "# Changelog\n\n- seed\n"})
        assets = tempfile.mkdtemp(prefix="bundle-seed-")
        self.addCleanup(shutil.rmtree, assets)
        seed = {"images": {}}
        for name, payload in IMAGE_PAYLOADS.items():
            data = firmware(2611300, payload)
            os.makedirs(os.path.join(assets, "fleet-20261130-" + old[:7]), exist_ok=True)
            with open(os.path.join(assets, "fleet-20261130-" + old[:7], name + ".bin"), "wb") as f:
                f.write(data)
            seed["images"][name] = {"tag": "fleet-20261130-" + old[:7], "asset": name + ".bin", "sha256": sha(data),
                                    "vid": 2611300, "commit": old, "vid_source": "image-record"}
        seed_file = os.path.join(assets, "seed.json")
        with open(seed_file, "w") as f:
            json.dump(seed, f)
        commit = repo.commit(change)
        return repo, commit, seed_file, assets

    def test_an_image_is_adopted_when_its_source_at_the_seed_commit_is_unchanged_and_refused_otherwise(self):
        repo, commit, seed, assets = self.seeded({"CHANGELOG.md": "# Changelog\n\n- x\n", "glorb/fx.cpp": "int g2;\n"})
        tag = repo.tag("2612010", commit)
        self.assertEqual(repo.needs_build("--tag", tag, "--commit", commit, "--seed", seed)[1], ["img_b"])
        code, out, err = repo.build(self, tag, commit, {}, "--seed", seed, "--seed-assets", assets)
        self.assertEqual(code, 1)
        self.assertIn("img_b", err)
        rebuilt = {"img_b": firmware(2612010, b"new b source-0.14.4")}
        code, out, err = repo.build(self, tag, commit, rebuilt, "--seed", seed, "--seed-assets", assets)
        self.assertEqual(code, 0, err)
        doc = manifest(out)
        old = repo.git("rev-list", "--max-parents=0", "HEAD")
        self.assertEqual({k: doc["images"]["img_a"][k] for k in ("sha256", "vid", "built_by")},
                         {"sha256": sha(firmware(2611300, IMAGE_PAYLOADS["img_a"])), "vid": 2611300, "built_by": "fleet-20261130-" + old[:7]})
        self.assertEqual((doc["images"]["img_b"]["vid"], doc["images"]["img_b"]["built_by"]), (2612010, tag))

    def test_a_seed_asset_with_another_hash_is_refused(self):
        repo, commit, seed, assets = self.seeded({"CHANGELOG.md": "# Changelog\n\n- x\n"})
        for root, _, names in os.walk(assets):
            if "img_a.bin" in names:
                with open(os.path.join(root, "img_a.bin"), "ab") as f:
                    f.write(b"tampered")
        code, _, err = repo.build(self, repo.tag("2612010", commit), commit, {}, "--seed", seed, "--seed-assets", assets)
        self.assertEqual(code, 1)
        self.assertIn("img_a", err)

    def test_an_input_the_seed_commit_lacks_rebuilds_the_image(self):
        table = copy.deepcopy(TABLE)
        table["images"]["img_a"]["inputs"].append("usermods/new/**")
        repo, commit, seed, assets = self.seeded({"usermods/new/fx.cpp": "int x;\n"}, Repo(self, table))
        code, need, err = repo.needs_build("--tag", repo.tag("2612010", commit), "--commit", commit, "--seed", seed)
        self.assertEqual((code, need), (0, ["img_a"]), err)

    def test_the_first_tag_sits_on_or_after_the_seeds_commit(self):
        # The lamps run the seed's builds: a first tag on an older commit would roll them back to older content.
        repo = Repo(self)
        older = repo.commit()
        repo, commit, seed, assets = self.seeded({"CHANGELOG.md": "# Changelog\n\n- x\n"}, repo)
        tag = repo.tag("2612010", older)
        code, _, err = repo.needs_build("--tag", tag, "--commit", older, "--seed", seed)
        self.assertEqual(code, 1)
        self.assertIn("img_a", err)
        code, _, err = repo.build(self, tag, older, {}, "--seed", seed, "--seed-assets", assets)
        self.assertEqual(code, 1)

    def test_the_first_stamp_is_above_every_adopted_vid(self):
        repo, commit, seed, assets = self.seeded({"glorb/fx.cpp": "int g3;\n"})
        for stamp in ("2611300", "2611290"):
            tag = repo.tag(stamp, commit)
            code, _, err = repo.build(self, tag, commit, {"img_b": b"\xe9 b source-0.14.4"}, "--seed", seed,
                                      "--seed-assets", assets)
            self.assertEqual(code, 1, stamp)
            self.assertIn("2611300", err)
            repo.git("tag", "-d", tag)
        self.assertEqual(repo.needs_build("--tag", repo.tag("2611301", commit), "--commit", commit, "--seed", seed)[0], 0)


class AutoRelease(unittest.TestCase):
    """A push to main releases its bundle when it differs from the newest published one, under the next stamp."""

    def published(self, repo, stamp="2612070"):
        commit = repo.commit()
        tag = repo.tag(stamp, commit)
        code, out, err = repo.build(self, tag, commit)
        self.assertEqual(code, 0, err)
        return tag, out

    def release(self, repo, commit, previous=None, date="261207"):
        code, stdout, err = run("release", "--table", repo.table, "--commit", commit, "--date", date,
                                *(["--previous", previous] if previous else []))
        self.assertEqual(code, 0, err)
        return json.loads(stdout)

    def test_a_change_outside_the_bundle_releases_nothing(self):
        repo = Repo(self)
        tag, previous = self.published(repo)
        commit = repo.commit({"CHANGELOG.md": "# Changelog\n\n- docs\n", "fleet/README.md": "words\n"})
        self.assertEqual(self.release(repo, commit, previous),
                         {"release": False, "why": [f"the bundle of {commit[:7]} equals {tag}'s"]})

    def test_lamp_content_or_the_tool_releases_without_a_build(self):
        repo = Repo(self)
        _, previous = self.published(repo)
        presets = dict(FILES["overlays/moon-presets.json"], **{"2": {"n": "New", "seg": [{"fx": 0}]}})
        for files, why in (({"overlays/moon-presets.json": presets}, ["lamp moon: presets"]),
                           ({"overlays/moon.json": {"id": {"name": "Mond"}}}, ["lamp moon: cfg", "lamp spare: cfg"]),
                           ({"squid/arms.gif": b"GIF89a arms 2"}, ["lamp glorb: files", "lamp moon: files"]),
                           ({"wledlab.py": "print('tool 2')\n"}, ["the tool wledlab.py"])):
            with self.subTest(why=why):
                commit = repo.commit(files)
                plan = self.release(repo, commit, previous)
                self.assertEqual((plan["release"], plan["images"], plan["why"]), (True, [], why))
                self.assertEqual(plan["tag"], f"fleet-2612071-{commit[:7]}")
                repo.git("reset", "-q", "--hard", "HEAD~1")
                repo.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def test_an_image_source_change_releases_and_builds_that_image_only(self):
        repo = Repo(self)
        _, previous = self.published(repo)
        commit = repo.commit({"glorb/fx.cpp": "int glorb = 1;\n"})
        plan = self.release(repo, commit, previous)
        self.assertEqual((plan["images"], plan["why"], plan["vid"]), (["img_b"], ["image img_b: its source changed"],
                                                                       2612071))
        # The decided tag passes the rule a hand-pushed tag meets, and its bundle builds.
        rebuilt = {"img_b": firmware(plan["vid"], b"image b rebuilt source-0.14.4")}
        code, _, err = repo.build(self, plan["tag"], commit, rebuilt, "--previous", previous)
        self.assertEqual(code, 0, err)

    def test_a_published_image_without_a_build_record_is_rebuilt(self):
        repo = Repo(self)
        _, previous = self.published(repo)
        doc = manifest(previous)
        del doc["images"]["img_a"]["vid_source"]
        with open(os.path.join(previous, "bundle.json"), "w") as f:
            json.dump(doc, f)
        plan = self.release(repo, repo.commit({"CHANGELOG.md": "x\n"}), previous)
        self.assertEqual((plan["release"], plan["images"]), (True, ["img_a"]))
        self.assertEqual(plan["why"], ["image img_a: the published image carries no build record"])

    def test_without_a_published_bundle_every_image_is_built(self):
        repo = Repo(self)
        plan = self.release(repo, repo.commit())
        self.assertEqual((plan["release"], plan["images"], plan["vid"]), (True, ["img_a", "img_b"], 2612070))

    def test_stamps_rise_within_the_day_and_the_eleventh_release_waits_for_the_next_day(self):
        repo = Repo(self)
        _, previous = self.published(repo, "2612060")
        commit = repo.commit({"wledlab.py": "print('tool 2')\n"})
        self.assertEqual(self.release(repo, commit, previous)["vid"], 2612070)
        for n in range(10):
            repo.tag(f"261207{n}", repo.git("rev-parse", "HEAD~1"))
        code, _, err = run("release", "--table", repo.table, "--commit", commit, "--previous", previous,
                           "--date", "261207")
        self.assertEqual(code, 1)
        self.assertIn("released 10 times on 261207", err)
        self.assertIn("next push after midnight UTC", err)
        # The next day's first push compares with the newest published bundle, so it releases this change.
        tomorrow = repo.commit({"CHANGELOG.md": "docs\n"})
        plan = self.release(repo, tomorrow, previous, date="261208")
        self.assertEqual((plan["tag"], plan["why"]), (f"fleet-2612080-{tomorrow[:7]}", ["the tool wledlab.py"]))

    def test_a_run_for_a_commit_main_has_released_past_releases_nothing(self):
        repo = Repo(self)
        _, previous = self.published(repo)
        older = repo.commit({"wledlab.py": "print('tool 2')\n"})
        newer = repo.commit({"wledlab.py": "print('tool 3')\n"})
        later = repo.tag("2612071", newer)
        self.assertEqual(self.release(repo, older, previous),
                         {"release": False, "why": [f"{later} already tags {newer[:7]}, a later commit of main"]})


def workflow_step(name, end="\n      - "):
    """The run block of a step of the release workflow, dedented to what bash gets."""
    with open(os.path.join(ROOT, ".github/workflows/fleet-release.yml")) as f:
        step = f.read().split(f"      - name: {name}\n", 1)[1]
    block = step.split("        run: |\n", 1)[1].split(end, 1)[0]
    return "\n".join(line[10:] for line in block.splitlines())


class ReleaseWorkflow(unittest.TestCase):
    """The release workflow's own shell around bundle.py release and the rollout trigger, with gh and curl stood in."""

    def plan(self, repo, commit, published, previous, base=None):
        stub = tempfile.mkdtemp(prefix="bundle-stub-")
        self.addCleanup(shutil.rmtree, stub)
        with open(os.path.join(stub, "gh"), "w") as f:
            f.write(f'#!/usr/bin/env sh\ncase "$1" in\n  api) echo {published} ;;\n'
                    f'  release) mkdir -p previous && cp "{previous}/bundle.json" previous/ ;;\nesac\n')
        os.chmod(os.path.join(stub, "gh"), 0o755)
        # bundle.py and the tool it imports beside the fixture's tracked files, which bundle.py reads from git.
        os.makedirs(os.path.join(repo.dir, "fleet"), exist_ok=True)
        shutil.copyfile(os.path.join(ROOT, "fleet", "bundle.py"), os.path.join(repo.dir, "fleet", "bundle.py"))
        shutil.copyfile(os.path.join(ROOT, "wledlab.py"), os.path.join(repo.dir, "wledlab.py"))
        output = os.path.join(stub, "output")
        env = os.environ | {"PATH": stub + os.pathsep + os.environ["PATH"],
                            "GITHUB_EVENT_NAME": "pull_request" if base else "push", "PR_BASE": base or "",
                            "GITHUB_REF_TYPE": "branch", "GITHUB_REF_NAME": "main", "GITHUB_SHA": commit,
                            "GITHUB_REPOSITORY": "example/repo", "GITHUB_OUTPUT": output,
                            "TABLE": "fleet/bundle-fleet.json"}
        result = subprocess.run(["bash", "-euo", "pipefail", "-c", workflow_step(
            "Decide the release and list the images it builds", end="\n\n  build:")], cwd=repo.dir, env=env,
            capture_output=True, text=True, timeout=60)
        with open(output) as f:
            outputs = dict(line.split("=", 1) for line in f.read().splitlines())
        return result, outputs

    def test_pull_requests_plan_the_matrix_for_firmware_and_checks_only(self):
        for path in ("CHANGELOG.md", "fleet/wled-tag", "fleet/check_cfg_compat.py", "fleet/colour-contract.json",
                     "fleet/check_colour_contract.py", "fleet/check_image_heap.py", "fleet/image_heap/shim/wled.h",
                     "glorb/usermod/glorb_fx/driver.cpp", "fleet/patches/sample.patch", "glorb/wled16-port/effects.json",
                     "glorb/wled16-port/palette2.json", "fleet/squid/squid-arms-30x16.gif", "fleet/overlays/exoy-presets.json"):
            with self.subTest(path=path):
                repo = Repo(self)
                base = repo.commit()
                head = repo.commit({path: "v16.1.1\n"})
                result, outputs = self.plan(repo, head, "", "", base)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(outputs["images"]), [] if path == "CHANGELOG.md" else ["img_a", "img_b"])

    def test_required_result_needs_unit_tests_a_successful_plan_and_every_planned_build(self):
        block = workflow_step("Require unit tests and every planned image to pass", end="\n\n  publish:")
        for unit, plan, images, build, ok in (
                ("success", "success", '["img_a"]', "success", True),
                ("success", "success", "[]", "skipped", True),
                ("success", "success", '["img_a"]', "skipped", False),
                ("success", "success", '["img_a"]', "failure", False),
                ("success", "success", '["img_a"]', "cancelled", False),
                ("success", "failure", "[]", "skipped", False),
                ("success", "success", "", "skipped", False),
                ("failure", "success", '["img_a"]', "success", False),
                ("skipped", "success", "[]", "skipped", False)):
            with self.subTest(unit=unit, plan=plan, images=images, build=build):
                result = subprocess.run(["bash", "-ec", block], capture_output=True,
                                        env=os.environ | {"UNIT": unit, "PLAN": plan, "IMAGES": images, "BUILD": build})
                self.assertEqual(result.returncode == 0, ok)

    def test_a_main_push_says_in_one_line_that_it_releases_nothing_or_names_its_tag(self):
        repo = Repo(self)
        first = repo.commit()
        published = repo.tag("2612010", first)
        _, previous, _ = repo.build(self, published, first)
        day = datetime.datetime.now(datetime.timezone.utc).strftime("%y%m%d")
        docs = repo.commit({"CHANGELOG.md": "docs\n"})
        presets = dict(FILES["overlays/moon-presets.json"], **{"2": {"n": "New", "seg": [{"fx": 0}]}})
        looks = repo.commit({"overlays/moon-presets.json": presets})
        result, outputs = self.plan(repo, docs, published, previous)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, f"Nothing to release: the bundle of {docs[:7]} equals {published}'s.\n")
        self.assertEqual(outputs, {"images": "[]"})
        result, outputs = self.plan(repo, looks, published, previous)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tag = f"fleet-{day}0-{looks[:7]}"
        self.assertIn(f"Releasing {tag}: lamp moon: presets.", result.stdout)
        self.assertEqual(outputs, {"images": "[]", "tag": tag, "previous": published, "vid": f"{day}0"})

    def ring(self, url, answer):
        stub = tempfile.mkdtemp(prefix="bundle-stub-")
        self.addCleanup(shutil.rmtree, stub)
        with open(os.path.join(stub, "curl"), "w") as f:
            f.write(f"#!/usr/bin/env sh\nprintf %s {answer}\n")
        os.chmod(os.path.join(stub, "curl"), 0o755)
        env = os.environ | {"PATH": stub + os.pathsep + os.environ["PATH"], "TAG": "fleet-2612071-abcdef0",
                            "ROLLOUT_HOOK_URL": url}
        return subprocess.run(["bash", "-c", workflow_step("Call tyclamps' rollout trigger", end="\n\n")], env=env,
                              capture_output=True, text=True, timeout=30)

    def test_the_trigger_call_does_not_show_its_address_and_fails_without_it(self):
        url = "https://gitlab.example/api/v4/projects/1/ref/main/trigger/pipeline?token=glptt-secretvalue"
        for given, answer, code in ((url, "201", 0), (url, "400", 1), ("", "201", 1)):
            with self.subTest(answer=answer, given=bool(given)):
                result = self.ring(given, answer)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertNotIn("secretvalue", result.stdout + result.stderr)
                self.assertIn("not set" if not given else f"answered {answer}", result.stdout)


class TagRule(unittest.TestCase):
    def refused(self, repo, tag, commit, words=()):
        code, _, err = repo.needs_build("--tag", tag, "--commit", commit)
        self.assertEqual(code, 1, f"{tag} was accepted")
        for word in words:
            self.assertIn(word, err)

    def test_the_tag_is_family_stamp_and_the_short_sha_of_the_tagged_commit(self):
        repo = Repo(self)
        commit = repo.commit()
        other = repo.commit({"CHANGELOG.md": "x\n"})
        for tag in (f"fleet-20261201-{commit[:7]}", f"fleet-261201-{commit[:7]}", f"fleet-2613010-{commit[:7]}",
                    f"fleet-2602300-{commit[:7]}", f"exoy-2612010-{commit[:7]}", f"Fleet-2612010-{commit[:7]}",
                    f"fleet-2612010-{other[:7]}", f"fleet-2612010-{commit[:8]}"):
            self.refused(repo, tag, commit)
        self.assertEqual(repo.needs_build("--tag", f"fleet-2612010-{commit[:7]}", "--commit", commit)[0], 0)

    def test_a_tag_whose_name_points_elsewhere_is_refused(self):
        repo = Repo(self)
        commit = repo.commit()
        other = repo.commit({"CHANGELOG.md": "x\n"})
        repo.git("tag", f"fleet-2612010-{commit[:7]}", other)
        self.refused(repo, f"fleet-2612010-{commit[:7]}", commit)

    def test_the_tagged_commit_is_on_main(self):
        repo = Repo(self)
        repo.commit()
        side = repo.commit({"CHANGELOG.md": "side\n"}, on_main=False)
        self.refused(repo, f"fleet-2612010-{side[:7]}", side, ["main"])

    def test_a_stamp_not_above_every_tag_of_the_family_is_refused(self):
        repo = Repo(self)
        first = repo.commit()
        older = repo.tag("2612011", first)
        repo.git("tag", f"fleet-20261230-{first[:7]}", first)
        repo.git("tag", f"exoy-2612019-{first[:7]}", first)
        second = repo.commit({"CHANGELOG.md": "x\n"})
        self.refused(repo, f"fleet-2612011-{second[:7]}", second, [older])
        self.refused(repo, f"fleet-2612010-{second[:7]}", second, [older])
        self.refused(repo, f"fleet-2612010-{first[:7]}", first, [older])
        self.assertEqual(repo.needs_build("--tag", f"fleet-2612012-{second[:7]}", "--commit", second)[0], 0)
        self.assertEqual(repo.needs_build("--tag", f"fleet-2612012-{first[:7]}", "--commit", first)[0], 0)

    def test_a_tag_below_the_newest_tagged_commit_is_refused(self):
        # A rollback is a pin hold in tyclamps; a tag on an older commit would roll every lamp back by itself.
        repo = Repo(self)
        first = repo.commit()
        second = repo.commit({"CHANGELOG.md": "x\n"})
        newer = repo.tag("2612010", second)
        self.refused(repo, f"fleet-2612012-{first[:7]}", first, [newer])

    def test_a_family_tag_off_main_holds_no_release_back(self):
        # Such a tag never published (its release was refused), and fleet-* tags cannot be deleted.
        repo = Repo(self)
        first = repo.commit()
        repo.tag("2612010", first)
        side = repo.commit({"CHANGELOG.md": "side\n"}, on_main=False)
        repo.tag("9912310", side)
        repo.tag("2612011", side)
        repo.git("reset", "-q", "--hard", first)
        second = repo.commit({"CHANGELOG.md": "y\n"})
        self.assertEqual(repo.needs_build("--tag", f"fleet-2612012-{second[:7]}", "--commit", second)[0], 0)

    def test_a_mistyped_high_stamp_on_main_holds_every_later_stamp_above_it(self):
        repo = Repo(self)
        first = repo.commit()
        mistyped = repo.tag("9912310", first)
        second = repo.commit({"CHANGELOG.md": "y\n"})
        self.refused(repo, f"fleet-2612020-{second[:7]}", second, [mistyped])
        self.assertEqual(repo.needs_build("--tag", f"fleet-9912311-{second[:7]}", "--commit", second)[0], 0)

    def test_the_previous_release_is_the_newest_earlier_one_of_the_family(self):
        tags = "fleet-2612010-aaaaaaa\nfleet-2612011-bbbbbbb\nfleet-20261130-50fb217\nexoy-2612019-ccccccc\n" \
               "fleet-2612030-ddddddd\nfleet-2612012-eeeeeee\n"
        for tag, want in (("fleet-2612020-fffffff", "fleet-2612012-eeeeeee"),
                          ("fleet-2612011-fffffff", "fleet-2612010-aaaaaaa"), ("fleet-2612010-fffffff", "")):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                sys.stdin, saved = io.StringIO(tags), sys.stdin
                try:
                    self.assertEqual(bundle.main(["previous", "--family", "fleet", "--tag", tag]), 0)
                finally:
                    sys.stdin = saved
            self.assertEqual(out.getvalue().strip(), want, tag)


class Base(unittest.TestCase):
    def test_a_base_path_reads_the_checkout_the_port_builds_on(self):
        base = Repo(self, files={"fleet/overlays/cube.json": {"def": {"on": False}}})
        base.commit()
        table = copy.deepcopy(TABLE)
        table["inputs"].append("base:fleet/patches/**")
        table["lamps"]["spare"]["cfg"] = ["base:fleet/overlays/cube.json"]
        port = Repo(self, table, {"wledlab.py": None})
        commit = port.commit()
        tag = port.tag("2612010", commit)
        out = port.out(self)
        code, _, err = run("build", "--table", port.table, "--images", port.images(self), "--tag", tag,
                           "--commit", commit, "--out", out, "--base", base.dir)
        self.assertEqual(code, 0, err)
        doc = manifest(out)
        self.assertEqual(doc["lamps"]["spare"]["cfg"], [
            {"path": "lamps/spare/cfg/0-cube.json", "sha256": sha(json.dumps({"def": {"on": False}}).encode())}])
        hashes = []
        for patch in ("a\n", "b\n"):
            base.commit({"fleet/patches/a.patch": patch})
            hashes.append(run("source-hash", "--table", port.table, "--image", "img_a", "--commit", commit,
                              "--base", base.dir)[1])
        self.assertNotEqual(hashes[0], hashes[1])

    def test_a_ports_wled_release_is_its_bases_whether_or_not_it_tracks_a_tag_file_of_its_own(self):
        # A port names no WLED release: it builds on the one its base's fleet/wled-tag names, which moves with the pin.
        for own in (None, "v16.0.1\n"):
            with self.subTest(own=own):
                base = Repo(self, files={"fleet/wled-tag": "v16.0.2\n"})
                base.commit()
                port = Repo(self, files={"wledlab.py": None, "fleet/wled-tag": own})
                commit = port.commit()
                tag = port.tag("2612010", commit)
                out = port.out(self)
                code, _, err = run("build", "--table", port.table, "--images", port.images(self), "--tag", tag,
                                   "--commit", commit, "--out", out, "--base", base.dir)
                self.assertEqual(code, 0, err)
                self.assertEqual(manifest(out)["wled"], "16.0.2")
                before = run("source-hash", "--table", port.table, "--image", "img_a", "--commit", commit,
                             "--base", base.dir)[1]
                base.commit({"fleet/wled-tag": "v16.0.3\n"})
                self.assertNotEqual(run("source-hash", "--table", port.table, "--image", "img_a", "--commit", commit,
                                        "--base", base.dir)[1], before)


REAL_TABLE = os.path.join(ROOT, "fleet", "bundle-fleet.json")


class RealTree(unittest.TestCase):
    """The fleet's own table on this repository's HEAD."""

    @classmethod
    def setUpClass(cls):
        cls.table = bundle.load_table(REAL_TABLE)
        cls.head = bundle.Tree(ROOT, "HEAD")

    def sources(self, blobs):
        return {name: bundle.source(self.table, name, blobs) for name in self.table["images"]}

    def changed(self, *paths):
        blobs = dict(self.head.blobs)
        for path in paths:
            blobs[path] = "0" * 40
        return self.sources(blobs)

    def test_every_image_input_is_in_the_pull_request_plans_path_list(self):
        # fleet-release.yml builds the images of a pull request only when one of its listed paths changed: a file the
        # table takes as an image's source and the list leaves out would merge unbuilt.
        workflow = (Path(ROOT) / ".github/workflows/fleet-release.yml").read_text()
        listed = re.search(r'git diff --name-only --no-renames "\$PR_BASE" HEAD -- \\\n(.*?)\)\n', workflow, re.S)
        self.assertIsNotNone(listed)
        specs = shlex.split(listed[1].replace("\\\n", " "))
        covered = set(subprocess.run(["git", "-C", str(ROOT), "ls-files", "--", *specs], check=True,
                                     capture_output=True, text=True).stdout.split("\n"))
        missing = set()
        for name, image in self.table["images"].items():
            for pattern in list(self.table.get("inputs", [])) + list(image.get("inputs", [])):
                match = bundle.glob(pattern)
                missing |= {path for path in self.head.blobs
                            if match.match(path) and os.path.basename(path) != "README.md"} - covered
            missing |= {path for path in (image.get("effects"), bundle.WLED_TAG) if path} - covered
        self.assertEqual(missing, set())

    def test_a_change_that_is_no_image_input_leaves_every_source(self):
        before = self.sources(self.head.blobs)
        for path in ("CHANGELOG.md", "tests/test_presets.py", "fleet/overlays/moon-presets.json", "curtain/presets.json",
                     "fleet/squid/squid-arms-8x8.gif", "fleet/squid/new-look-8x8.gif", "wledlab.py",
                     "fleet/bundle.py", "fleet/README.md", ".github/workflows/fleet-release.yml",
                     "fleet/bench/telemetry-frames.patch", "usermods/tycstation_fx/README.md",
                     "usermods/syslog_events/README.md", "glorb/usermod/glorb_fx/README.md"):
            self.assertEqual(self.changed(path), before, path)

    def test_a_changed_patch_or_build_script_changes_every_source(self):
        before = self.sources(self.head.blobs)
        for path in ("fleet/patches/beat88-strip-now.patch", "fleet/build.sh", "usermods/tycstation_fx/tycstation_fx.cpp"):
            after = self.changed(path)
            self.assertFalse([name for name in before if after[name] == before[name]], path)

    def test_a_glorb_usermod_change_rebuilds_the_glorb_image_only(self):
        # glorb_fx is compiled into fleet_glorb alone: fleet_esp32 and fleet_gledopto of fleet-20261130-5b76b6d hold
        # none of its own strings, fleet_glorb of fleet-20261130-50fb217 holds them.
        before, after = self.sources(self.head.blobs), self.changed("glorb/usermod/glorb_fx/glorb_fx.cpp")
        self.assertEqual([name for name in before if after[name] != before[name]], ["fleet_glorb"])

    def test_a_changed_glorb_engine_patch_rebuilds_the_glorb_image_only(self):
        # build.sh applies glorb/patches only to a tree that builds a GLORB env; their code is behind glorb_port's defines.
        before, after = self.sources(self.head.blobs), self.changed("glorb/patches/glorb-output-stage.patch")
        self.assertEqual([name for name in before if after[name] != before[name]], ["fleet_glorb"])

    def test_a_changed_effect_map_rebuilds_its_image_only(self):
        before, after = self.sources(self.head.blobs), self.changed("glorb/wled16-port/effects.json")
        self.assertEqual([name for name in before if after[name] != before[name]], ["fleet_glorb"])

    def test_the_fleet_lamps_pass_the_generator_checks_at_head(self):
        bundle.lamp_entries(self.table, bundle.Sources(self.head), images=None, put=lambda path, data: {"path": path})

    def test_every_lamp_pairs_the_remotes_of_the_overlays_that_write_them_with_its_radio_awake(self):
        # Each lamp's remotes are in its cfg: the couch's overlay names the two.
        with open(os.path.join(ROOT, "fleet", "overlays", "couch-domraem.json")) as f:
            remotes = json.load(f)["nw"]
        for key, lamp in self.table["lamps"].items():
            cfg = {}
            for path in lamp["cfg"]:
                cfg = bundle.merged(cfg, json.loads(bundle.Sources(self.head).read(path)))
            self.assertEqual(cfg["nw"], remotes, key)
            self.assertIs(cfg["wifi"]["sleep"], False, key)


if __name__ == "__main__":
    unittest.main()
