"""Streaming quasi-peak measurements and integer-PCM WAV input."""

import wave
from dataclasses import dataclass
from functools import lru_cache
from math import exp, expm1, inf, isfinite, log10, pi, sqrt
from os import fspath

import numpy as np
from scipy import signal

from .audio import _check_rate, _FrontEnd, _samples

_REFERENCE_V_RMS = 0.775
_TAIL_SECONDS = 3


class _Detector:
    def __init__(self, sample_rate_hz):
        # An engineering realization, not time constants prescribed by ITU.
        # Envelope plus a first-order reading device, following the model
        # discussed at https://docs.jmrp.io/phonometry/devices/broadcast/quasi-peak/.
        self.attack = -expm1(-1 / (sample_rate_hz * 0.0014))
        self.release = exp(-1 / (sample_rate_hz * 0.29))
        self.indicator = -expm1(-1 / (sample_rate_hz * 0.14))
        self.envelope = 0.0
        self.state = [0.0]

    def process(self, samples):
        if not len(samples):
            return np.empty(0)
        peaks = np.empty(len(samples))
        envelope = self.envelope
        attack, release = self.attack, self.release
        for i, value in enumerate(abs(samples)):
            if value > envelope:
                envelope += attack * (value - envelope)
            else:
                envelope *= release
            peaks[i] = envelope
        self.envelope = envelope
        reading, self.state = signal.lfilter(
            [self.indicator], [1, self.indicator - 1], peaks, zi=self.state
        )
        return reading


@lru_cache(maxsize=16)
def _calibration(sample_rate_hz, mode):
    front_end = _FrontEnd(sample_rate_hz, mode)
    detector = _Detector(front_end.internal_rate_hz)
    # A unit-RMS, steady 1 kHz tone. Discard startup and read the last block.
    for second in range(6):
        indices = np.arange(sample_rate_hz) + second * sample_rate_hz
        tone = sqrt(2) * np.sin((2 * pi * 1000 / sample_rate_hz) * indices)
        reading = detector.process(front_end.process(tone))
    return 1 / float(np.max(reading))


@dataclass(frozen=True)
class QuasiPeakReading:
    """Maximum meter indication, its level, and the name of that level scale."""

    amplitude: float
    level_db: float
    unit: str


class QuasiPeakMeter:
    """Measure a mono stream, with optional volts per input sample unit.

    For normalized PCM, ``volts_per_full_scale`` is the voltage represented
    by a sample of +1. Without it, readings are relative to a unit-RMS digital
    input, not dBqps. For samples already in volts, pass ``1.0``. The
    indication includes the selected attenuator setting; it is not
    corrected back to the input level when ``attenuation_db`` is nonzero.
    """

    def __init__(
        self,
        *,
        sample_rate_hz: int,
        weighting: str = "weighted",
        volts_per_full_scale=None,
        attenuation_db: float = 0,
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
        self._attenuation = 10 ** (-attenuation_db / 20)
        mode = "meter" if weighting == "weighted" else "unweighted"
        self._front_end = _FrontEnd(sample_rate_hz, mode)
        self._detector = _Detector(self._front_end.internal_rate_hz)
        self._calibration = _calibration(sample_rate_hz, mode)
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
        """Sample rate of the meter trace returned by ``process``."""
        return self._front_end.internal_rate_hz

    def process(self, *, samples):
        """Return linear calibrated meter readings at ``trace_sample_rate_hz``."""
        if self._finished:
            raise RuntimeError("meter already finished")
        weighted = self._front_end.process(_samples(samples))
        readings = self._detector.process(weighted * self._attenuation)
        readings *= self._calibration
        if self._volts is not None:
            readings *= self._volts
        if len(readings):
            self._peak = max(self._peak, float(np.max(readings)))
        return readings

    @property
    def reading(self):
        """Maximum indication so far, without advancing the meter."""
        if self._volts is None:
            reference, unit = 1.0, "dB re unit RMS (digital)"
        elif self._weighting == "weighted":
            reference, unit = _REFERENCE_V_RMS, "dBqps"
        else:
            reference, unit = _REFERENCE_V_RMS, "dB re 0.775 V (unweighted quasi-peak)"
        db = 20 * (log10(self._peak) - log10(reference)) if self._peak else -inf
        return QuasiPeakReading(self._peak, db, unit)

    def finish(self):
        """Append three seconds of digital silence and return the maximum."""
        if not self._finished:
            silence = np.zeros(self._input_rate)
            for _ in range(_TAIL_SECONDS):
                self.process(samples=silence)
            self._finished = True
        return self.reading


def _pcm_samples(data, byte_width, channels):
    if byte_width == 1:
        samples = np.frombuffer(data, dtype="u1").astype(float) - 128
    elif byte_width == 2:
        samples = np.frombuffer(data, dtype="<i2")
    elif byte_width == 3:
        raw = np.frombuffer(data, dtype="u1").reshape(-1, 3).astype(np.int32)
        samples = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        samples = (samples ^ (1 << 23)) - (1 << 23)
    elif byte_width == 4:
        samples = np.frombuffer(data, dtype="<i4")
    else:
        raise ValueError("WAV must contain 8-, 16-, 24-, or 32-bit integer PCM")
    return samples.reshape(-1, channels) / float(1 << (8 * byte_width - 1))


def measure_wav(*, path, volts_per_full_scale=None, weighting="weighted"):
    """Read integer PCM without mixing channels; return one result per channel."""
    with wave.open(fspath(path), "rb") as wav:
        channels = wav.getnchannels()
        meters = [
            QuasiPeakMeter(
                sample_rate_hz=wav.getframerate(),
                weighting=weighting,
                volts_per_full_scale=volts_per_full_scale,
            )
            for _ in range(channels)
        ]
        while True:
            data = wav.readframes(4096)
            if not data:
                break
            samples = _pcm_samples(data, wav.getsampwidth(), channels)
            for i, meter in enumerate(meters):
                meter.process(samples=samples[:, i])
        return tuple(meter.finish() for meter in meters)
