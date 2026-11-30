"""Causal waveform filtering using only the Python standard library."""

from array import array
from cmath import exp as cexp
from functools import lru_cache
from math import ceil, fsum, pi, sin, sqrt, tan

from ._circuit import FIGURE_1A_SERIES_CAPACITANCE_NF, denominator
from ._dsp import Stream

_MIN_RATE = 44100
_MAX_RATE = 192000
_VERIFIED_RATES = (44100, 48000, 96000, 192000)
_INTERPOLATION_DELAY = 64
_WIDTH = 2 * _INTERPOLATION_DELAY + 1


def _check_rate(sample_rate_hz):
    if type(sample_rate_hz) is not int or not _MIN_RATE <= sample_rate_hz <= _MAX_RATE:
        raise ValueError("sample_rate_hz must be an integer between 44100 and 192000")


def _samples(samples):
    if not isinstance(samples, array) or samples.typecode != "d":
        if (
            isinstance(samples, (bytes, bytearray, str))
            or getattr(samples, "ndim", 1) != 1
        ):
            raise ValueError("samples must be a one-dimensional stream of real numbers")
        try:
            samples = array("d", samples)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError(
                "samples must be a one-dimensional stream of real numbers"
            ) from exc
    return samples


def _value(coefficients, x):
    result = 0
    for value in reversed(coefficients):
        result = result * x + value
    return result


def _roots(a):
    # Aberth iteration on the dimensionless sixth-order ladder polynomial.
    n = len(a) - 1
    derivative = [i * a[i] for i in range(1, n + 1)]
    radius = 2 * max(abs(c / a[-1]) ** (1 / (n - i)) for i, c in enumerate(a[:-1]))
    poles = [radius * cexp(2j * pi * (i + 0.25) / n) for i in range(n)]
    for _ in range(100):
        incoming = []
        for i, p in enumerate(poles):
            ratio = _value(a, p) / _value(derivative, p)
            separation = sum(1 / (p - q) for j, q in enumerate(poles) if i != j)
            incoming.append(p - ratio / (1 - ratio * separation))
        if max(abs(p - q) for p, q in zip(poles, incoming)) < 1e-11:
            return incoming, derivative
        poles = incoming
    raise ArithmeticError("weighting circuit pole calculation did not converge")


def _digital_weighting(rate, capacitor_nf):
    scale = 2 * pi * 1000
    a = [float(c) * scale**k for k, c in enumerate(denominator(capacitor_nf))]
    poles, derivative = _roots(a)
    step = scale / rate
    sections = []
    real_terms = []
    for p in poles:
        if p.real >= 0:
            raise ArithmeticError("non-stable weighting pole")
        residue = p / _value(derivative, p) * step
        z = cexp(p * step)
        if abs(p.imag) < 1e-8:
            real_terms.append((z.real, residue.real))
        elif p.imag > 0:
            sections.append(
                (
                    2 * residue.real,
                    -2 * (residue * z.conjugate()).real,
                    0.0,
                    -2 * z.real,
                    abs(z) ** 2,
                )
            )
    (p, r), (q, t) = real_terms
    sections.append((r + t, -(r * q + t * p), 0.0, -(p + q), p * q))
    dc = sum((b0 + b1 + b2) / (1 + a1 + a2) for b0, b1, b2, a1, a2 in sections)
    sections.append((-dc, 0.0, 0.0, 0.0, 0.0))
    return sections


def _butter(order, cutoff, rate, *, highpass):
    warped = tan(pi * cutoff / rate)
    sections = []
    for k in range((order + 1) // 2):
        pole = cexp(1j * pi * (2 * k + order + 1) / (2 * order))
        analog = warped / pole if highpass else warped * pole
        p = (1 + analog) / (1 - analog)
        zero = 1 if highpass else -1
        if abs(p.imag) < 1e-12:
            gain = (1 + zero * p.real) / 2
            sections.append((gain, -zero * gain, 0.0, -p.real, 0.0))
        else:
            gain = abs(1 + zero * p) ** 2 / 4
            sections.append((gain, -2 * zero * gain, gain, -2 * p.real, abs(p) ** 2))
    return sections


def _i0(x):
    term = result = 1.0
    i = 1
    while term > 1e-17 * result:
        term *= (x / (2 * i)) ** 2
        result += term
        i += 1
    return result


@lru_cache(maxsize=16)
def _interpolation(factor):
    center = _INTERPOLATION_DELAY * factor
    taps = []
    for i in range(2 * center + 1):
        x = (i - center) / factor
        sinc = (
            1 if not x else 0 if (i - center) % factor == 0 else sin(pi * x) / (pi * x)
        )
        taps.append(sinc * _i0(10 * sqrt(1 - ((i - center) / center) ** 2)))
    gain = factor / sum(taps)
    taps = tuple(gain * tap for tap in taps)
    phases = []
    for phase in range(factor):
        part = taps[phase::factor]
        phases.append((0.0,) * (_WIDTH - len(part)) + part[::-1])
    return taps, tuple(phases)


def _response(sections, rate, factor, frequencies, *, cascade=False):
    taps, _ = _interpolation(factor)
    result = []
    for f in frequencies:
        z = cexp(-2j * pi * f / rate)
        values = [
            (b0 + z * (b1 + z * b2)) / (1 + z * (a1 + z * a2))
            for b0, b1, b2, a1, a2 in sections
        ]
        if cascade:
            gain = 1
            for value in values:
                gain *= value
        else:
            gain = sum(values)
        result.append(gain * _value(taps, z) / factor)
    return result


@lru_cache(maxsize=16)
def _design(rate, factor, mode):
    cascade = mode == "unweighted"
    if cascade:
        sections = _butter(5, 24.4, rate, highpass=True) + _butter(
            6, 20800, rate, highpass=False
        )
    elif mode == "meter":
        target = 10 ** (12.2 / 20)
        low, high = 32.8, 33.4
        # The capacitance is a meter-only adjustment. The low end gives the
        # larger gain at 6.3 kHz over this bracket.
        for i in range(42):
            value = low if i == 0 else high if i == 1 else (low + high) / 2
            sections = _digital_weighting(rate, str(value))
            ref, anchor = _response(sections, rate, factor, [1000, 6300])
            residual = abs(anchor / ref) - target
            if i < 2:
                if (i == 0 and residual <= 0) or (i == 1 and residual >= 0):
                    raise ArithmeticError(
                        "failed to bracket meter's capacitor adjustment"
                    )
            elif residual < 0:
                high = value
            else:
                low = value
    else:
        sections = _digital_weighting(rate, FIGURE_1A_SERIES_CAPACITANCE_NF)
    (reference,) = _response(sections, rate, factor, [1000], cascade=cascade)
    gain = abs(reference)
    sections = tuple(
        tuple(
            c / gain if k < 3 and (not cascade or i == 0) else c
            for k, c in enumerate(section)
        )
        for i, section in enumerate(sections)
    )
    return sections, tuple(zip(*sections))


class _FrontEnd:
    def __init__(self, sample_rate_hz, mode):
        _check_rate(sample_rate_hz)
        if mode == "unweighted" and sample_rate_hz < 48000:
            raise ValueError("unweighted measurements require at least 48000 Hz")
        # The waveform path retains a higher analog-model rate for its phase
        # error budget. The detector uses a separately verified lower rate.
        minimum_internal_rate = 384000 if mode == "published" else 192000
        self.factor = ceil(minimum_internal_rate / sample_rate_hz)
        self.internal_rate_hz = self.factor * sample_rate_hz
        self.cascade = mode == "unweighted"
        self.sections, coefficients = _design(self.internal_rate_hz, self.factor, mode)
        _, phases = _interpolation(self.factor)
        self._stream = Stream(phases, coefficients, cascade=self.cascade)

    def process(self, samples, **options):
        return self._stream.process(samples, **options)


@lru_cache(maxsize=16)
def _waveform_design(sample_rate_hz):
    """Fold interpolation, weighting and decimation into one input-rate filter."""
    front = _FrontEnd(sample_rate_hz, "published")
    all_pole = []
    denominator = [1.0]
    for _, _, _, a1, a2 in front.sections:
        if not (a1 or a2):
            continue
        # The downsampled branch poles are the original poles raised to L.
        # The sum of the two powers follows the characteristic recurrence.
        previous, current = 2, -a1
        for _ in range(1, front.factor):
            previous, current = current, -a1 * current - a2 * previous
        a1_low, a2_low = -current, a2**front.factor
        all_pole.append((1.0, 0.0, 0.0, a1_low, a2_low))
        expanded = [0.0] * (len(denominator) + 2)
        for i, value in enumerate(denominator):
            expanded[i] += value
            expanded[i + 1] += a1_low * value
            expanded[i + 2] += a2_low * value
        denominator = expanded
    # Apply the common denominator to the original downsampled impulse.
    # There is no numerator beyond the FIR support plus the denominator order.
    count = _WIDTH + len(denominator) - 1
    impulse, _ = front.process([1.0] + [0.0] * (count - 1))
    numerator = tuple(
        fsum(
            denominator[k] * impulse[i - k] for k in range(min(i + 1, len(denominator)))
        )
        for i in range(count)
    )
    return (numerator[::-1],), tuple(zip(*all_pole))


class WeightingFilter:
    """Causal Figure 1a weighting at 1 kHz, with a delay of 64 samples.

    The verified gain/phase band is available as ``verified_band_hz``. Samples
    beyond that band are accepted, but the interpolation transition near
    Nyquist can change their gain. Send zeros to read the remaining response.
    """

    def __init__(self, *, sample_rate_hz: int):
        _check_rate(sample_rate_hz)
        phases, coefficients = _waveform_design(sample_rate_hz)
        self._stream = Stream(phases, coefficients, cascade=True)
        self.verified_band_hz = (
            (31.5, min(31500, 0.42 * sample_rate_hz))
            if sample_rate_hz in _VERIFIED_RATES
            else None
        )

    def process(self, *, samples):
        """Return weighted samples as an ``array('d')``, retaining state."""
        return self._stream.process(_samples(samples))[0]
