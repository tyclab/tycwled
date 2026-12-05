# Syslog events

This usermod sends selected WLED events as RFC3164 UDP messages: boot with its
reset reason, the crash record of the previous run, the first Wi-Fi connection
and each reconnect after a loss, low heap and its recovery, OTA start and
failure, WLED error codes, live-override changes and a periodic status line.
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

## What it cannot see

- Playlist load failures return silently in WLED and never set `errorFlag`. A
  missing preset names its id only when it was requested over the JSON API;
  playlists, buttons and timers apply presets without one.
  `errorFlag` itself is cleared by the next `/json/state` read, so a busy UI can
  hide a code between two loop passes.
- A live-override line names the path, not the client: `via websocket`
  (the WLED web UI while its socket is open), `via HTTP JSON`, `via MQTT`,
  `via preset` and so on for a JSON `lor`, taken from the JSON buffer's lock
  holder within 2 s. `via HTTP API` is an `LO=` command (`/win`, MQTT or UDP
  text API, IR, remote or preset macros); `after live data ended` is WLED
  clearing "once" when the stream stops. The client IP is not available.
- ArduinoOTA uploads block the loop and never call the usermod hook; they show
  up only as `reset=SW` on the next boot.
- ESP32 family only.
