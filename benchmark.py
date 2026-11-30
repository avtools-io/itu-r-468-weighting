"""Benchmark the public scalar, streaming, and WAV paths without extra packages."""

import platform
import wave
from array import array
from inspect import signature
from math import pi, sin
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from timeit import repeat

from itu_r_468_weighting.audio import WeightingFilter
from itu_r_468_weighting.filter import r468
from itu_r_468_weighting.meter import QuasiPeakMeter, _calibration, measure_wav


def report(label, action, iterations):
    elapsed = median(repeat(action, number=iterations, repeat=5)) / iterations
    print(f"{label:37s} {elapsed * 1000:10.4f} ms")


def benchmark():
    rate = 48000
    samples = array("d", (0.3 * sin(2 * pi * 5000 * i / rate) for i in range(rate)))
    chunks = [samples[i : i + 256] for i in range(0, rate, 256)]
    frequencies = [31.5 * 1000 ** (i / 1023) for i in range(1024)]
    print(platform.platform(), platform.python_version())
    report("Scalar dB lookup", lambda: r468(frequency_hz=6300), 2000)
    report("Scalar linear lookup", lambda: r468(frequency_hz=6300, unit="linear"), 2000)
    report(
        "Scalar sweep (1024 frequencies)",
        lambda: [r468(frequency_hz=f) for f in frequencies],
        5,
    )
    report("Waveform setup (warm)", lambda: WeightingFilter(sample_rate_hz=rate), 100)
    weighting = WeightingFilter(sample_rate_hz=rate)
    report("Waveform (1 s, one block)", lambda: weighting.process(samples=samples), 5)

    def stream():
        for chunk in chunks:
            weighting.process(samples=chunk)

    report("Waveform (1 s, 256-frame blocks)", stream, 5)

    def cold_meter():
        _calibration.cache_clear()
        QuasiPeakMeter(sample_rate_hz=rate)

    report("Meter setup (calibration uncached)", cold_meter, 1)
    report("Meter setup (warm)", lambda: QuasiPeakMeter(sample_rate_hz=rate), 100)
    meter = QuasiPeakMeter(sample_rate_hz=rate)
    report("Weighted meter (1 s, trace)", lambda: meter.process(samples=samples), 3)
    no_trace = (
        {"return_trace": False}
        if "return_trace" in signature(meter.process).parameters
        else {}
    )
    report(
        "Weighted meter (1 s, summary)",
        lambda: meter.process(samples=samples, **no_trace),
        3,
    )
    unweighted = QuasiPeakMeter(sample_rate_hz=rate, weighting="unweighted")
    report(
        "Unweighted meter (1 s, summary)",
        lambda: unweighted.process(samples=samples, **no_trace),
        3,
    )

    with TemporaryDirectory() as directory:
        path = Path(directory) / "stereo.wav"
        pcm = array(
            "h", (int(x * 32767) for sample in samples for x in (sample, -sample))
        )
        with wave.open(str(path), "wb") as wav:
            wav.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
        report("WAV (1 s stereo + meter tails)", lambda: measure_wav(path=path), 1)


if __name__ == "__main__":
    benchmark()
