# Syslog events

This usermod sends selected WLED events as RFC3164 UDP messages: startup,
crashes, network changes, low heap, updates and state changes.
UDP delivery is not acknowledged.

## Configure

Enable Syslog in WLED’s Usermods page and set an IPv4 collector address and a
nonzero port; this usermod does not resolve a DNS name.
The settings are declared in [`syslog_events.cpp`](syslog_events.cpp).
Build through the [fleet workflow](../../fleet/README.md#build).

## Crash record

Build with `-D SYSLOG_EVENTS_PANIC_HOOK -Wl,--wrap=esp_panic_handler` (both,
or neither).

Decode the `bt=` addresses with the ELF of that exact build:

Set `PC` to one program-counter address from the crash line.

```sh
xtensa-esp32-elf-addr2line -pfiaC -e firmware.elf "$PC"
```

Use the corresponding ESP32-S3 toolchain for an S3 image. RTC crash records do
not survive power loss.
