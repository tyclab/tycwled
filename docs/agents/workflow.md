# Build, flash and acceptance

Read for this topic; paths below are relative to the repository root unless stated otherwise.

- `make lint test check-palettes check-ledmaps` before pushing; `make verify REF=<factory lamp>
TARGET=<port lamp>` is the acceptance check (~24 min, occupies both lamps, restores presets).
- PR-only main, merge commits. Publish only the verify summary on standard output
  (see [historical runs](../../glorb/experiments/acceptance.md)). Raw captures, diagnostic stderr
  and live device backups stay in private storage.
- NEVER commit anything under `glorb/firmware/` or `*/segments/` — carved vendor firmware, not
  redistributable. gitignored; keep it that way.
- `wledlab.py` is stdlib-only; keep it that way.
- A merge that changes the fleet bundle publishes `fleet-<YYMMDDN>-<short sha>` by itself (a hand tag is the
  fallback) for the five fleet lamps; the cube and Exoys use
  separate family bundles. tycstation/tyclamps pins and deploys these through `wledlab.py deploy`,
  one lamp at a time (`fleet/README.md`, Release).

The 2026-10-07 curtain effect census and its known-defects list are not in git (PR #30, closed unmerged).
