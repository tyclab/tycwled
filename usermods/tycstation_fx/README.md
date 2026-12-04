# TycStation effects

`tycstation_fx` provides Squid Arms, Squid Skin, Squid Plankton and a palette.
Its C++ routines compute pixels from time, settings, geometry and optional processed volume.
Host checks cover the sampled inputs; they do not measure light or the microphone path.

## Use

Build it through the [fleet build](../../fleet/README.md#build). Select effects by
name in WLED; inspect `/json/eff` before referring to an assigned effect ID.

Before editing colours, read the [colour contract](../../fleet/colour-contract.md).
Drawing code is in [`curtain/squid/draw.js`](../../curtain/squid/draw.js), and the
host checks are in [`tests/test_tycstation_fx.py`](../../tests/test_tycstation_fx.py).
