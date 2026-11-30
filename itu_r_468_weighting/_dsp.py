"""Standard-library streaming DSP shared by the waveform and meter APIs."""

from array import array
from math import isfinite
from operator import mul

try:
    from math import sumprod as _dot
except ImportError:  # Python 3.9–3.11

    def _dot(left, right):
        return sum(map(mul, left, right))


_BLOCK = 256


def detect(samples, state, settings, trace=None, trace_gain=1.0):
    """Run one detector block; both callers share the same state updates."""
    attack, release, display, attenuation = settings
    envelope, indicator = state
    magnitude, peak = abs, 0.0
    append = trace.append if trace is not None else None
    for sample in samples:
        value = magnitude(sample * attenuation)
        if value > envelope:
            envelope += attack * (value - envelope)
        else:
            envelope *= release
        indicator += display * (envelope - indicator)
        if indicator > peak:
            peak = indicator
        if append is not None:
            append(indicator * trace_gain)
    if not isfinite(peak * trace_gain):
        raise OverflowError("non-finite meter indication")
    state[:] = envelope, indicator
    return peak


class Stream:
    """Keep history, coefficients, and delays in separate arrays by field."""

    def __init__(self, phases, coefficients, *, cascade):
        self._phases = phases
        self._factor = len(phases)
        self._history = [0.0] * (len(phases[0]) - 1)
        self._coefficients = coefficients
        self._cascade = cascade
        self._delay_one = [0.0] * len(coefficients[0])
        self._delay_two = [0.0] * len(coefficients[0])
        self._detector = [0.0, 0.0]

    def _upsample(self, samples, history):
        phases = self._phases
        factor, size = self._factor, len(samples)
        if not any(samples) and not any(history):
            return [0.0] * (size * factor)
        window = history + samples
        # Traverse chronological windows; the phase kernels are reversed.
        width = len(phases[0])
        delay = width // 2
        if factor == 1:
            taps = phases[0]
            output = [_dot(taps, window[i : i + width]) for i in range(size)]
            history[:] = window[-(width - 1) :]
            return output
        output = [0.0] * (size * factor)
        output[::factor] = [phases[0][delay] * v for v in window[delay : delay + size]]
        phase_rows = phases[1:]
        dot = _dot
        # One window slice per input sample, shared by all fractional phases.
        for start in range(size):
            recent = window[start : start + width]
            base = start * factor
            for phase, taps in enumerate(phase_rows, 1):
                output[base + phase] = dot(taps, recent)
        history[:] = window[-(width - 1) :]
        return output

    def _filter(self, signal, delay_one, delay_two):
        cascade = self._cascade
        weighted = signal if cascade else [0.0] * len(signal)
        for section, (b0, b1, b2, a1, a2) in enumerate(zip(*self._coefficients)):
            d1, d2 = delay_one[section], delay_two[section]
            if not cascade and not (b1 or b2 or a1 or a2):
                for i, x in enumerate(signal):
                    weighted[i] += b0 * x
                continue
            for i, x in enumerate(signal):
                y = b0 * x + d1
                d1 = b1 * x - a1 * y + d2
                d2 = b2 * x - a2 * y
                if cascade:
                    weighted[i] = y
                else:
                    weighted[i] += y
            delay_one[section], delay_two[section] = d1, d2
        if not all(map(isfinite, weighted)):
            raise OverflowError("non-finite filter output")
        return weighted

    def process(
        self, samples, *, detector=None, trace=True, trace_gain=1.0, oversampled=False
    ):
        if not all(map(isfinite, samples)):
            raise ValueError("samples must be finite")
        # Update the persistent fields only after the whole call succeeds.
        history = self._history.copy()
        d1, d2 = self._delay_one.copy(), self._delay_two.copy()
        detector_state = self._detector.copy()
        output, peak = array("d"), 0.0
        for start in range(0, len(samples), _BLOCK):
            chunk = list(samples[start : start + _BLOCK])
            weighted = self._filter(self._upsample(chunk, history), d1, d2)
            if detector is None:
                output.extend(weighted[:: 1 if oversampled else self._factor])
            else:
                block_peak = detect(
                    weighted,
                    detector_state,
                    detector,
                    output if trace else None,
                    trace_gain,
                )
                peak = max(peak, block_peak)
        self._history, self._delay_one, self._delay_two = history, d1, d2
        self._detector = detector_state
        return output, peak
