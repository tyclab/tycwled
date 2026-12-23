# GLORB effects

This usermod implements the custom routines used by GLORB factory presets.
The [retained comparisons](../../experiments/2026-08-31-reversing/NOTES.md)
cover specified inputs and software boundaries, not complete lamp behavior.

`audioreactive` must be built in alongside this usermod.

Build and flash it as in the [README](../../../README.md#build-and-flash-the-glorb-port); the default fleet build
(`fleet_glorb`) also carries the fleet's syslog collector. Then follow the
[content installation](../../../README.md#install-glorb-content).
Read `/json/eff` after flashing and point the port presets at whatever IDs your
build assigned.

## Instruction cache

`icache_32kb.py` (a PlatformIO pre-script in the override) links against a copy
of the framework's `memory.ld` whose RAM code starts after both cache banks and
defines `GLORB_ICACHE_32KB`; the usermod then keeps the second bank's RAM
(0x40374000–0x40378000) out of the heap and switches the cache in `setup()`. The
three belong together. The define comes from the script only.

`fleet/check_glorb_icache.py` checks the image/ELF pair; its failures must be
resolved before using a build. See the [build workflow](../../../fleet/README.md#build).

[Retained bench recording summary](https://github.com/tyclab/tycwled/blob/8a2f624910259b290eda57310d58c2954f68e49d/glorb/usermod/glorb_fx/README.md#instruction-cache).
[Retained build notes](https://github.com/tyclab/tycwled/blob/8a2f624910259b290eda57310d58c2954f68e49d/glorb/usermod/glorb_fx/platformio_override.ini).
