"""Streaming quasi-peak measurements and integer-PCM WAV input."""

import sys
import wave
from array import array
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain, repeat
from math import exp, expm1, gcd, inf, isfinite, log10, pi, sin, sqrt
from os import fsdecode

from ._dsp import detect
from .audio import _check_rate, _FrontEnd, _samples

_REFERENCE_V_RMS = 0.775
_TAIL_SECONDS = 3


def _ballistics(rate, attenuation):
    # Engineering realization, not time constants prescribed by the ITU.
    # See https://docs.jmrp.io/phonometry/devices/broadcast/quasi-peak/.
    return (
        -expm1(-1 / (rate * 0.0014)),
        exp(-1 / (rate * 0.29)),
        -expm1(-1 / (rate * 0.14)),
        attenuation,
    )


@lru_cache(maxsize=16)
def _calibration(sample_rate_hz, mode):
    front = _FrontEnd(sample_rate_hz, mode)
    detector = _ballistics(front.internal_rate_hz, 1)
    # Warm only the linear front end, then reuse its steady-state 1 kHz
    # period for detector calibration. The input phase pattern repeats exactly.
    period = sample_rate_hz // gcd(sample_rate_hz, 1000)
    tone = array(
        "d",
        (
            sqrt(2) * sin(2 * pi * (1000 * i % sample_rate_hz) / sample_rate_hz)
            for i in range(period)
        ),
    )
    front.process(tone * (sample_rate_hz // period))
    cycle, _ = front.process(tone, oversampled=True)
    state = [0.0, 0.0]
    detect(
        chain.from_iterable(repeat(cycle, 5 * sample_rate_hz // period)),
        state,
        detector,
    )
    return 1 / detect(cycle, state, detector)


@dataclass(frozen=True)
class QuasiPeakReading:
    """Input-referred amplitude and level, plus the attenuated indication."""

    amplitude: float
    level_db: float
    unit: str
    indication_amplitude: float
    indication_db: float


class QuasiPeakMeter:
    """Measure a mono stream with a separate virtual attenuator indication.

    For normalized PCM, ``volts_per_full_scale`` is the voltage represented
    by a sample of +1. Without it, readings are digital-relative. Pass 1.0
    for samples already in volts. The reported input level is corrected for
    the selected attenuation; the indication is not.
    """

    def __init__(
        self,
        *,
        sample_rate_hz: int,
        weighting: str = "weighted",
        volts_per_full_scale=None,
        attenuation_db: float = 0
    ):
        _check_rate(sample_rate_hz)
        if weighting not in ("weighted", "unweighted"):
            raise ValueError('weighting must be "weighted" or "unweighted"')
        if volts_per_full_scale is not None and (
            isinstance(volts_per_full_scale, bool)
            or not isfinite(volts_per_full_scale)
            or volts_per_full_scale <= 0
        ):
            raise ValueError("volts_per_full_scale must be finite and positive")
        if not isfinite(attenuation_db) or not 0 <= attenuation_db <= 120:
            raise ValueError("attenuation_db must be between 0 and 120")
        self._attenuation_db = attenuation_db
        self._attenuation = 10 ** (-attenuation_db / 20)
        mode = "meter" if weighting == "weighted" else "unweighted"
        self._front_end = _FrontEnd(sample_rate_hz, mode)
        self._detector = _ballistics(
            self._front_end.internal_rate_hz, self._attenuation
        )
        self._gain = _calibration(sample_rate_hz, mode) * (volts_per_full_scale or 1)
        self._input_rate = sample_rate_hz
        self._weighting = weighting
        self._volts = volts_per_full_scale
        self._peak = 0.0
        self._finished = False

    @property
    def scale_limits_db(self):
        """Virtual display span, relative to the meter reference; not a limiter."""
        return (-18.0, 6.0)

    @property
    def trace_sample_rate_hz(self):
        """Sample rate of the linear indication trace."""
        return self._front_end.internal_rate_hz

    def _process(self, samples, return_trace):
        if self._finished:
            raise RuntimeError("meter already finished")
        trace, peak = self._front_end.process(
            _samples(samples),
            detector=self._detector,
            trace=return_trace,
            trace_gain=self._gain,
        )
        self._peak = max(self._peak, peak)
        return trace

    def process(self, *, samples, return_trace=True):
        """Return linear meter indications, or ``None`` when omitting the trace.

        The trace is an ``array('d')`` at ``trace_sample_rate_hz``, including
        attenuation. Both modes update the same maximum and preserve state.
        """
        trace = self._process(samples, return_trace)
        if return_trace:
            return trace
        return None

    @property
    def reading(self):
        """Maximum input-referred level and virtual scale indication so far."""
        if self._volts is None:
            reference, unit = 1.0, "dB re unit RMS (digital)"
        elif self._weighting == "weighted":
            reference, unit = _REFERENCE_V_RMS, "dBqps"
        else:
            reference, unit = _REFERENCE_V_RMS, "dB re 0.775 V (unweighted quasi-peak)"
        indicated = self._peak * self._gain
        db = 20 * (log10(indicated) - log10(reference)) if indicated else -inf
        return QuasiPeakReading(
            indicated / self._attenuation,
            db + self._attenuation_db,
            unit,
            indicated,
            db,
        )

    def finish(self):
        """Append three seconds of digital silence and return the maximum."""
        if not self._finished:
            silence = array("d", [0]) * self._input_rate
            for _ in range(_TAIL_SECONDS):
                self._process(silence, False)
            self._finished = True
        return self.reading


def _pcm_samples(data, byte_width, channels):
    """Decode interleaved PCM to separate contiguous channel buffers."""
    if len(data) % (byte_width * channels):
        raise wave.Error("WAV data ends in a partial PCM frame")
    scale = 1 / (1 << (8 * byte_width - 1))
    if byte_width == 1:
        values = (value - 128 for value in data)
    elif byte_width in (2, 4):
        packed = array("h" if byte_width == 2 else "i")
        packed.frombytes(data)
        if sys.byteorder != "little":
            packed.byteswap()
        values = packed
    elif byte_width == 3:
        values = (
            int.from_bytes(data[i : i + 3], "little", signed=True)
            for i in range(0, len(data), 3)
        )
    else:
        raise wave.Error("WAV must contain 8-, 16-, 24-, or 32-bit integer PCM")
    interleaved = array("d", (value * scale for value in values))
    return [interleaved[i::channels] for i in range(channels)]


def measure_wav(*, path, volts_per_full_scale=None, weighting="weighted"):
    """Measure each channel of an integer PCM WAV; reject incomplete files."""
    with wave.open(fsdecode(path), "rb") as wav:
        channels, width = wav.getnchannels(), wav.getsampwidth()
        meters = [
            QuasiPeakMeter(
                sample_rate_hz=wav.getframerate(),
                weighting=weighting,
                volts_per_full_scale=volts_per_full_scale,
            )
            for _ in range(channels)
        ]
        expected, decoded = wav.getnframes(), 0
        while decoded < expected:
            data = wav.readframes(min(4096, expected - decoded))
            if not data:
                raise wave.Error("WAV ended before the declared frame count")
            channel_samples = _pcm_samples(data, width, channels)
            decoded += len(channel_samples[0])
            for meter, samples in zip(meters, channel_samples):
                meter.process(samples=samples, return_trace=False)
        # wave uses integer division for getnframes(); detect extra partial bytes.
        if wav.readframes(1):
            raise wave.Error("WAV data ends in a partial PCM frame")
        return tuple(meter.finish() for meter in meters)
