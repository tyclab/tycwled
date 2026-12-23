"""Run the configured GLORB PDM envelope clock at different main-loop cadences."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

from check_glorb_mic_filter import configured_source, function

# Bench, 2026-11-21, sound transmission off as on the installed lamps: the factory image crossed
# Running's three-to-two-step threshold at 12.00 and 11.96 s (345 Hz) and 14.57 and 14.49 s (1,378 Hz),
# a 429 us microphone clock at 12.07 and 14.52 s (one run), a 467 us clock at 13.93 and 16.41 s. 467 us
# had been fitted on the factory image while it transmitted its audio values. Not measured: this clock
# against the factory image with sound transmission on.
PERIOD_US = 429


def firmware_clock(source):
    dispatch = re.search(r"if\s*\(dmType == 5\)\s*\{\s*updatePdmEnvelope\(\);", source)
    if not dispatch:
        raise ValueError("The GLORB local PDM path does not use the envelope clock")
    constants = []
    for name in ("samplesFFT", "SAMPLE_RATE"):
        match = re.search(r"constexpr \w+ " + name + r" = (\d+);", source)
        if not match:
            raise ValueError(f"Missing configured {name}")
        constants.append(f"constexpr uint32_t {name} = {match[1]};")
    tables = re.findall(r"^const (?:float|double) agc\w+\[\d+\] = \{[^}]+\};", source, re.M)
    # ESP32 unsigned long is 32 bits, including the PI controller's persistent clock.
    agc = function(source, "void agcAvg").replace("unsigned long", "uint32_t")
    clock = function(source, "void updatePdmEnvelope")
    period = re.search(r"constexpr uint32_t periodUs = (\d+);", clock)
    if not period or int(period[1]) != PERIOD_US:
        raise ValueError(f"The GLORB PDM envelope period is not the calibrated {PERIOD_US} us")
    return "\n".join([*constants, "namespace pi {", *tables, agc, "}", clock])


def limiter_path(source):
    """The configured limiter, the envelope clock and the loop's code after the sampling, as one host program."""
    limiter = function(source, "void limitSampleDynamics").replace("unsigned long", "uint32_t")
    head = re.search(r"void loop\(\)\s*override\s*\{", source)
    if not head:
        raise ValueError("AudioReactive's loop() is missing")
    loop = function(source[head.start():].replace("override", "", 1), "void loop")
    start = loop.find("lastUMRun = t_now;")
    end = loop.find("limitSampleDynamics();", start)
    if start < 0 or end < 0:
        raise ValueError("The loop's volume and limiter step after the sampling is missing")
    tail = loop[start + len("lastUMRun = t_now;"):end + len("limitSampleDynamics();")]
    clock = function(source, "void updatePdmEnvelope")
    return "\n".join([limiter, clock, "void passTail() {", tail, "}"])


DRIVER = r"""
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdlib>

uint64_t nowUs, startUs;
uint32_t samples, lastAgcMs;
int64_t esp_timer_get_time() { return static_cast<int64_t>(nowUs); }
uint32_t millis() { return static_cast<uint32_t>(nowUs / 1000); }
namespace pi {
    int soundAgc = 1, last_soundAgc = 1, soundSquelch = 0;
    float sampleReal = 0, multAgc = 1, sampleAgc = 0;
    int16_t rawSampleAgc = 0;
    double sampleMax = 0, control_integrated = 1;
}
void getSample() { ++samples; }
int soundAgc = 1;
float sampleAgc = 0, sampleAvg = 0, volumeSmth = 0, pdmVolumeSmth = 0;
uint32_t limiterSteps;
void limitSampleDynamics(unsigned long when = 0, bool scheduled = false) {
    // WLED 0.14.4 runs the limiter once per main-loop pass, after that pass's one sample step
    assert(scheduled && when == lastAgcMs && limiterSteps + 1 == samples);
    ++limiterSteps;
}
bool checkSequence = true;
void agcAvg(uint32_t when, bool scheduled) {
    assert(scheduled);
    if (checkSequence) {
        const uint32_t expectedMs = (startUs + uint64_t(samples - 1) * PERIOD_US) / 1000;
        assert(when == expectedMs);
    }
    lastAgcMs = when;
}
"""

CHECK = r"""
void expectPiUpdate(uint32_t stamp, bool scheduled, bool expected) {
    // With a quiet input each PI update decays its nonzero integrator.
    const double before = pi::control_integrated;
    if (scheduled) pi::agcAvg(stamp, true);
    else pi::agcAvg(stamp);
    assert((pi::control_integrated != before) == expected);
}

int main(int argc, char **argv) {
    nowUs = 1008000;
    expectPiUpdate(1000, false, true);
    expectPiUpdate(1002, false, false);
    expectPiUpdate(0, false, true);     // Legacy zero uses the wall clock at 1008 ms.
    nowUs = 1011000;
    expectPiUpdate(2000, false, true);  // Legacy future stamp uses 1011 ms.
    nowUs = 1030000;                   // The task resumes late for the scheduled samples.
    expectPiUpdate(1012, true, false);
    expectPiUpdate(1014, true, true);
    nowUs = ((uint64_t(1) << 32) + 20) * 1000;
    expectPiUpdate(UINT32_MAX - 5, true, true);
    expectPiUpdate(UINT32_MAX - 4, true, false);
    expectPiUpdate(UINT32_MAX - 2, true, true);
    expectPiUpdate(0, true, true);      // Scheduled zero is a real sample at rollover.
    expectPiUpdate(1, true, false);
    expectPiUpdate(3, true, true);

    startUs = std::strtoull(argv[1], nullptr, 10);
    const uint32_t loopUs = std::strtoul(argv[2], nullptr, 10);
    const uint32_t runUs = 1000000;
    for (uint32_t elapsed = 0;; elapsed = std::min(elapsed + loopUs, runUs)) {
        nowUs = startUs + elapsed;
        updatePdmEnvelope();
        // One update at t=0 and one per calibrated period, whatever the main-loop cadence; one limiter step each.
        assert(samples == 1 + elapsed / PERIOD_US && limiterSteps == samples);

        if (elapsed == runUs) break;
    }
    // One retained 512-sample FFT block at 22,050 Hz spans about 23 ms.
    // When service resumes after a longer stall, only one fresh peak is available.
    checkSequence = false;
    const uint32_t priorSamples = samples;
    nowUs += 200000;
    updatePdmEnvelope();
    assert(samples == priorSamples + 1 && lastAgcMs == uint32_t(nowUs / 1000));
    nowUs += PERIOD_US - 1;
    updatePdmEnvelope();
    assert(samples == priorSamples + 1);
    ++nowUs;
    updatePdmEnvelope();
    assert(samples == priorSamples + 2);

    // A suspended local microphone can resume after the 32-bit micros counter wraps.
    const uint64_t microsecondWrap = uint64_t(1) << 32;
    for (const uint32_t offset : {100U, 10000U}) {
        const uint32_t before = samples;
        nowUs += microsecondWrap + offset;
        updatePdmEnvelope();
        assert(samples == before + 1 && lastAgcMs == uint32_t(nowUs / 1000));
    }
}
"""


# The limiter path with the lamps' limiter (rise 80 ms, fall 1400 ms): sampleAgc steps from 200 to 0 at 2 s. WLED 0.14.4
# limits once per main-loop pass and counts each pass as at least 1 ms, so its fall takes 200 / (196 / 1400) = 1429
# passes; on the 429 us clock that is 1429 x 0.429 ms = 0.613 s, whatever the main loop's own rate.
LIMITER = r"""
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cmath>
uint64_t nowUs;
int64_t esp_timer_get_time() { return static_cast<int64_t>(nowUs); }
uint32_t millis() { return static_cast<uint32_t>(nowUs / 1000); }
bool limiterOn = true;
uint16_t attackTime = 80, decayTime = 1400;
uint8_t soundAgc = 1, dmType = 5;
float sampleAgc = 0, sampleAvg = 0, volumeSmth = 0, pdmVolumeSmth = 0, my_magnitude = 0, FFT_Magnitude = 1, multAgc = 1;
int16_t volumeRaw = 0, rawSampleAgc = 0, sampleRaw = 0;
uint32_t t_now;
void getSample() {}
void agcAvg(uint32_t when, bool) { sampleAgc = when < 2000 ? 200.0f : 0.0f; }
"""

LIMITER_DRIVER = r"""
int main(int argc, char **argv) {
    const uint32_t loopUs = std::strtoul(argv[1], nullptr, 10);
    double fallS = -1;
    for (nowUs = 0; nowUs < 4000000; nowUs += loopUs) {
        t_now = millis();
        updatePdmEnvelope();
        passTail();
        if (nowUs >= 2000000 && fallS < 0 && volumeSmth <= 0.0f) fallS = (nowUs - 2000000) / 1e6;
    }
    const double want = std::ceil(200.0 / (196.0 / 1400.0)) * PERIOD_US / 1e6;
    std::printf("main loop every %u us: volume falls 200 -> 0 in %.4f s (0.14.4 on the %u us clock: %.4f s)\n",
                loopUs, fallS, PERIOD_US, want);
    if (fallS < 0 || std::fabs(fallS - want) > (PERIOD_US + loopUs) / 1e6) return 1;
}
"""


# The receive path (UDP sound sync): the sender transmits the volume from before its limiter and 0.14.4 limits what it
# receives once per main-loop pass, as it does its own microphone's. Measured 2026-12-23 on the two GLORBs with the
# port receiving the factory lamp's sound (WLED 16's per-pass limiter, about 3,550 passes a second): Colorloop's
# colour ran 13 % slower on the port than on the sender, 0.2 % apart with sound off.
def receive_path(source):
    """The configured limiter and the receive path's clock as one host program; the receive branch must use that clock."""
    head = re.search(r"void loop\(\)\s*override\s*\{", source)
    if not head:
        raise ValueError("AudioReactive's loop() is missing")
    loop = function(source[head.start():].replace("override", "", 1), "void loop")
    start = loop.find("syncVolumeSmth = volumeSmth;")
    branch = loop[start:start + 600] if start >= 0 else ""
    if "limitReceivedEnvelope(volumeSmth);" not in branch or "limitSampleDynamics();" in branch:
        raise ValueError("The GLORB receive path does not limit on the envelope clock")
    limiter = function(source, "void limitSampleDynamics").replace("unsigned long", "uint32_t")
    return "\n".join([limiter, function(source, "void limitReceivedEnvelope")])


RECEIVE_DRIVER = r"""
int main(int argc, char **argv) {
    const uint32_t loopUs = std::strtoul(argv[1], nullptr, 10);
    double fallS = -1;
    for (nowUs = 0; nowUs < 4000000; nowUs += loopUs) {
        volumeSmth = nowUs < 2000000 ? 200.0f : 0.0f;  // the received volume, as the branch restores it each pass
        limitReceivedEnvelope(volumeSmth);
        if (nowUs >= 2000000 && fallS < 0 && volumeSmth <= 0.0f) fallS = (nowUs - 2000000) / 1e6;
    }
    const double want = std::ceil(200.0 / (196.0 / 1400.0)) * PERIOD_US / 1e6;
    std::printf("receiving, main loop every %u us: volume falls 200 -> 0 in %.4f s (the microphone path: %.4f s)\n",
                loopUs, fallS, want);
    if (fallS < 0 || std::fabs(fallS - want) > (PERIOD_US + loopUs) / 1e6) return 1;
}
"""


def verify(database):
    source = configured_source(database)
    clock = firmware_clock(source)
    with tempfile.TemporaryDirectory() as directory:
        cpp = Path(directory) / "clock.cpp"
        binary = cpp.with_suffix("")
        cpp.write_text(f"#include <cstdint>\nconstexpr uint32_t PERIOD_US = {PERIOD_US};\n" + DRIVER + clock + CHECK)
        subprocess.run(["c++", "-std=c++17", "-O2", cpp, "-o", binary], check=True)
        # Include both the ESP's microsecond and millisecond counter rollover.
        for start in (0, 2**32 - 100000, (2**32 - 98) * 1000):
            for interval in (50, PERIOD_US, 340, 1550, 5000, 22000):
                subprocess.run([binary, str(start), str(interval)], check=True)
        constants = "\n".join(line for line in clock.splitlines() if line.startswith("constexpr uint32_t "))
        cpp.write_text(LIMITER + f"constexpr uint32_t PERIOD_US = {PERIOD_US};\n" + constants + "\n"
                       + limiter_path(source) + LIMITER_DRIVER)
        subprocess.run(["c++", "-std=c++17", "-O2", cpp, "-o", binary], check=True)
        for interval in (50, 280, PERIOD_US, 900, 1550, 5000):
            subprocess.run([binary, str(interval)], check=True)
        cpp.write_text(LIMITER + f"constexpr uint32_t PERIOD_US = {PERIOD_US};\n" + constants + "\n"
                       + receive_path(source) + RECEIVE_DRIVER)
        subprocess.run(["c++", "-std=c++17", "-O2", cpp, "-o", binary], check=True)
        for interval in (50, 280, PERIOD_US, 900, 1550, 5000):
            subprocess.run([binary, str(interval)], check=True)
    print("Extracted envelope/limiter code passes host clock, rollover, stall and receive cases", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compile_database", type=Path)
    verify(parser.parse_args().compile_database)
