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
- `fleet-<YYMMDDN>-<short sha>` tags publish the five-lamp fleet family; the cube and Exoys use
  separate family bundles. tycstation/tyclamps pins and deploys these through `wledlab.py deploy`,
  one lamp at a time (`fleet/README.md`, Release).
- The curtain effect census of 2026-10-07 (census, scored frames, DDP strobe capture and its
  tools) is archived outside git in `~/.local/share/tycwled/census-2026-10-07/`; its
  `ARCHIVED.md` lists the known defects. PR #30 closed it unmerged.
