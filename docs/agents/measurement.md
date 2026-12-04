# Measurement and firmware traps

What a colour value means on each lamp family, where its curve acts and what a realtime stream gets is in
the [colour contract](../../fleet/colour-contract.md): read it before any statement about gamma, on any lamp.

- The recorded GLORB/S3 setup required `I2S_USE_16BIT_SAMPLES` for a usable PDM response.
  Preserve the flag for that build; the hardware-wide mechanism was not established.

Prove a mic with AGC gain correlated against an independent sound meter, with a known-good mic
as positive control.

One measurement job per lamp at a time.

Identify a controller by MAC or IP (`/json/info`) before any write, never by role words: use the device's reported identity.

Liveview and firmware ABL estimates do not measure electrical or optical output.
For acquisition commands, see [Verifying against a factory lamp](../../README.md#verifying-against-a-factory-lamp).

The retained curtain liveview record describes 2:1 row downsampling at about
10–12 Hz; that sampling cannot establish higher-frequency output. The transport
record reports output on three rows with 1440 data bytes per DDP packet and
across the panel with payloads of at most 1200 bytes. It also names `TCP_MAXSEG` around 1100 for the HTTP client.
These are the recorded transfer conditions, not universal device limits
(`git show 8a2f624:docs/agents/measurement.md`, lines 43–48).
