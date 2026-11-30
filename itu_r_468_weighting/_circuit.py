"""Figure 1a ladder model, shared by the scalar and waveform evaluators."""

from decimal import Context, Decimal, localcontext
from fractions import Fraction
from functools import lru_cache

# Parse the printed decimal directly to preserve the exact nominal value.
FIGURE_1A_SERIES_CAPACITANCE_NF = "33.06"
# More digits than the working precision of the scalar evaluator.
_PI = Decimal(
    "3.141592653589793238462643383279502884197169399375105820974944592307816406286208998628"
)
_CONTEXT = Context(prec=64)
_LOG_CONTEXT = Context(prec=36)


@lru_cache(maxsize=32)
def denominator(capacitor_nf=FIGURE_1A_SERIES_CAPACITANCE_NF):
    """Exact ascending coefficients of D(s) in H(s)=K*s/D(s), with D(0)=1."""
    voltage = {0: Fraction(1)}
    current = {0: Fraction(1, 600)}
    # Traversed from the 600 ohm load towards the source. A shunt changes
    # current, a series element changes voltage; powers of s may be negative.
    for series, power, multiplier in (
        (False, 1, Fraction("31.47e-9")),
        (True, 1, Fraction("26.49e-3")),
        (False, 1, Fraction("9.21e-9")),
        (True, -1, 1 / (Fraction(capacitor_nf) * Fraction("1e-9"))),
        (False, 1, Fraction("26.82e-9")),
        (True, 1, Fraction("12.88e-3")),
        (False, 1, Fraction("13.85e-9")),
        (True, 0, Fraction(600)),
    ):
        target, source = (voltage, current) if series else (current, voltage)
        for exponent, value in source.items():
            index = exponent + power
            target[index] = target.get(index, 0) + value * multiplier
    return tuple(voltage[k - 1] / voltage[-1] for k in range(7))


@lru_cache(maxsize=4)
def _decimal_coefficients(capacitor_nf):
    with localcontext(_CONTEXT):
        return tuple(
            Decimal(c.numerator) / c.denominator for c in denominator(capacitor_nf)
        )


def _denominator_power(frequency, capacitor_nf):
    a = _decimal_coefficients(capacitor_nf)
    w = 2 * _PI * frequency
    w2 = w * w
    real = ((-a[6] * w2 + a[4]) * w2 - a[2]) * w2 + a[0]
    imag = ((a[5] * w2 - a[3]) * w2 + a[1]) * w
    return real * real + imag * imag


@lru_cache(maxsize=8)
def _reference_power(reference_hz, capacitor_nf):
    with localcontext(_CONTEXT):
        return _denominator_power(Decimal(reference_hz), capacitor_nf)


def normalized_gain(frequency, reference_hz, unit):
    """Compute magnitude from the same squared ratio for both output units."""
    with localcontext(_CONTEXT):
        frequency = Decimal(frequency)
        ratio = frequency / reference_hz
        power = (
            ratio
            * ratio
            * _reference_power(reference_hz, FIGURE_1A_SERIES_CAPACITANCE_NF)
            / _denominator_power(frequency, FIGURE_1A_SERIES_CAPACITANCE_NF)
        )
        if unit == "db":
            return float(10 * power.log10(context=_LOG_CONTEXT))
        return float(power.sqrt())
