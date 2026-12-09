# AGENTS.md — tycwled

Setup: [README.md](README.md).

- Prove mechanisms offline against factory bytes, disassembly or a model before
  flashing. `make verify` confirms a fix; it is not an iterative search tool and
  can pass on cancelling errors. Never widen tolerances to pass a preset;
  justify any change with offline rescore over saved captures.
- Factory palettes are byte-exact.
  Preserve the palette, preset and effect-ID tests. Find gamma, topology or
  rounding mechanisms instead of fitting the reference data.
- Identify a controller from its live MAC/IP before writing; old role labels are
  not reliable. One measurement job per lamp, one flash at a time. Respect
  configured drift refusals and the current authorized hardware scope.
- Never commit vendor firmware under `glorb/firmware/` or `*/segments/`.
  Publish only the verify summary. Keep raw captures, diagnostics and device backups private. Keep wledlab.py
  standard-library-only and preserve the fleet build's required usermods.
- Main is PR-only with merge commits. Preserve that merge policy, hooks and CI.
  Keep private addresses, personal/employer details and credentials out of this
  public repo; use the repo-local identity or a GitHub noreply address.

Before describing or changing colour values (gamma, palettes, GIFs, preset colours,
realtime streams or `light.gc`), read the [colour contract](fleet/colour-contract.md).
`fleet/colour-contract.json` records each family's curve, where it acts and its
origin. State a lamp's curve there only; link to it and use its words elsewhere.
`light.gc` does not locate a table. Which curve the lamps run is the owner's open decision.

Keep code/config comments at or below 20% of nonblank lines; preserve licenses,
tool directives and runtime descriptions. Only the operator may grant a documented,
file-specific exception. See the shared [maintenance policy](https://github.com/tyclab/flakelab/blob/main/docs/agents/maintenance.md)
for exclusions and counting rules. Remove code only with evidence that behavior and
callers are preserved; keep README commands and diagrams aligned with code.

## Claims about a lamp's effects

1. A result names its layer: effect code, engine and timing, colour and output, sound, or the operator's eye.
   A result for one layer is never written as a result for the lamp.
2. The original code is the reference for effect code. For everything else the reference is the real lamp running
   the original firmware, side by side. A lamp or tap measurement is no acceptance of effect code.
3. A black frame is neither a failure nor a pass, and neither is a lit one. The original's frame for the same
   clock, random numbers and sound decides.
4. A check proves something only if a planted error makes it fail. This holds for a check an agent wrote and
   scored itself too. Say how many planted errors it caught.
5. A failing verdict is never overruled by an explanation. Fix the code or fix the check.
6. A change to effect code re-runs the comparison with the original before it is released.
7. A cleanup does not delete a build, a recording or a tool that a written claim rests on, unless the claim is
   marked as resting on something that no longer exists.

"Done" for a lamp is read from its ledger (glorb/LEDGER.md); it is not written by hand.

## Read before the task

- Effects, gamma, palettes, microphones, measurements or transport:
  [measurement traps](docs/agents/measurement.md).
- Builds, flashing, acceptance or publishing: [workflow](docs/agents/workflow.md).

Run `make lint test check-palettes check-ledmaps` before publishing. Hardware
acceptance uses the documented verify path and records its evidence.

Keep repository-wide instructions here; put task-specific guidance in `docs/agents/`
and link it from this file. README owns human setup and architecture; plans hold open work only.

Results name their source: code, emulator, host run, bench wire capture, device read or operator judgment.
Use "exact", "verified" or "measured" only beside the raw file that shows it.
