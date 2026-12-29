#!/usr/bin/env bash
# usage: fleet/build.sh <WLED checkout at the tag fleet/wled-tag names> [env ...]   (default: fleet_esp32 fleet_glorb)
# Needs pio and node on PATH, e.g. nix shell nixpkgs#platformio-core nixpkgs#nodejs --command ...
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
wled=$(cd "${1:?usage: fleet/build.sh <WLED checkout> [env ...]}" && pwd)
shift
envs=("$@")
[ ${#envs[@]} -gt 0 ] || envs=(fleet_esp32 fleet_glorb)

# fleet/wled-tag names the one WLED release the patches, the effect ids and every fleet config are checked against;
# Renovate moves it, and the cube's and the Exoys' builds read it from their pinned checkout of this repository.
want=$(tr -d '[:space:]' < "$repo/fleet/wled-tag")
tag=$(git -C "$wled" describe --tags --exact-match 2>/dev/null || true)
{ [ -n "$want" ] && [ "$tag" = "$want" ]; } || { echo "WLED checkout is at '${tag:-untagged}', expected '$want' (fleet/wled-tag)" >&2; exit 1; }

# Fixes the pinned release lacks go into every build; the GLORB patches (glorb/patches) into a tree that builds an env
# named *glorb*, the bench telemetry (fleet/bench) only into fleet_glorb_telemetry's. Those act only under their envs'
# defines, and their few lines outside the defines do what the stock code does, so another env built in the same tree
# behaves as without them; the release builds each image alone in its own checkout. An already-applied patch passes,
# drifted source fails.
patches=("$repo"/fleet/patches/*.patch)
for e in "${envs[@]}"; do
  if [[ $e == *glorb* ]]; then patches+=("$repo"/glorb/patches/*.patch); break; fi
done
for e in "${envs[@]}"; do
  if [[ $e == fleet_glorb_telemetry ]]; then patches+=("$repo"/fleet/bench/*.patch); break; fi
done
for patch in "${patches[@]}"; do
  if git -C "$wled" apply --reverse --check "$patch" 2>/dev/null; then
    echo "already applied: $(basename "$patch")"
  else
    git -C "$wled" apply --check "$patch"
    git -C "$wled" apply "$patch"
    echo "applied: $(basename "$patch")"
  fi
done

ln -sfn "$repo/glorb/usermod/glorb_fx" "$wled/usermods/glorb_fx"
ln -sfn "$repo/usermods/syslog_events" "$wled/usermods/syslog_events"
ln -sfn "$repo/usermods/tycstation_fx" "$wled/usermods/tycstation_fx"
cat "$repo/glorb/usermod/glorb_fx/platformio_override.ini" "$repo/fleet/platformio_override.ini" \
  > "$wled/platformio_override.ini"
# Upstream CI stamps the build day the same way, so /json/info "vid" tells builds apart.
# Decode crashes with the release ELF; rebuilding the same commit and vid does not recover its exact bytes.
sed -i -r -e "s/define VERSION .+/define VERSION ${WLED_VID:-$(date +%y%m%d0)}/" "$wled/wled00/wled.h"

args=()
for e in "${envs[@]}"; do args+=(-e "$e"); done
(cd "$wled" && pio run "${args[@]}")

mkdir -p "$repo/fleet/out"
for e in "${envs[@]}"; do
  cp "$wled/.pio/build/$e/firmware.bin" "$repo/fleet/out/$e.bin"
  cp "$wled/.pio/build/$e/firmware.elf" "$repo/fleet/out/$e.elf"  # decodes crash backtraces
done
ls -l "$repo/fleet/out"
