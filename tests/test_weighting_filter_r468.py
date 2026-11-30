from decimal import Decimal, localcontext
from math import inf, log10

import mpmath
import pytest

from itu_r_468_weighting.filter import r468

from .constants import ITU_TABLE, SMPTE_TABLE


def source_voltage(frequency_hz, mp):
    """Independent direct circuit evaluator, not the generated polynomial."""
    s = 2 * mp.j * mp.pi * frequency_hz
    v = 1
    i = mp.mpf(1) / 600
    i += v * s * mp.mpf("31.47e-9")
    v += i * s * mp.mpf(".02649")
    i += v * s * mp.mpf("9.21e-9")
    v += i / (s * mp.mpf("33.06e-9"))
    i += v * s * mp.mpf("26.82e-9")
    v += i * s * mp.mpf(".01288")
    i += v * s * mp.mpf("13.85e-9")
    return v + 600 * i


@pytest.mark.parametrize("reference_hz", [1000, 2000])
def test_circuit(reference_hz):
    with mpmath.workdps(90):
        frequencies = [row[0] for row in ITU_TABLE] + [5e-324, 1e-80, 1e80, 1.7e308]
        frequencies += [10 ** (n / 24) for n in range(-24, 144)]
        source_reference = source_voltage(reference_hz, mpmath)
        for frequency in frequencies:
            factor = abs(source_reference / source_voltage(frequency, mpmath))
            assert r468(
                frequency_hz=frequency, reference_hz=reference_hz, unit="linear"
            ) == float(factor)
            assert r468(frequency_hz=frequency, reference_hz=reference_hz) == float(
                20 * mpmath.log10(factor)
            )


@pytest.mark.parametrize("reference_hz", [1000, 2000])
def test_reference_and_dc(reference_hz):
    assert r468(frequency_hz=reference_hz, reference_hz=reference_hz) == 0.0
    assert (
        r468(frequency_hz=reference_hz, reference_hz=reference_hz, unit="linear") == 1.0
    )
    assert r468(frequency_hz=0, reference_hz=reference_hz) == -inf
    assert r468(frequency_hz=0, reference_hz=reference_hz, unit="linear") == 0.0
    factor = r468(frequency_hz=6300, reference_hz=reference_hz, unit="linear")
    assert 20 * log10(factor) == pytest.approx(
        r468(frequency_hz=6300, reference_hz=reference_hz)
    )


def test_keyword_only_and_defaults():
    with pytest.raises(TypeError):
        r468(1000, "1khz", "db")
    with pytest.raises(TypeError):
        r468(frequency_hz=1000, khz_option="1khz", returns="db")
    assert r468(frequency_hz=1000) == 0.0


@pytest.mark.parametrize("frequency", [-1, inf, -inf, float("nan")])
def test_invalid_frequency(frequency):
    with pytest.raises(ValueError):
        r468(frequency_hz=frequency)


@pytest.mark.parametrize("frequency", [True, "1000", None, 1j])
def test_invalid_type(frequency):
    with pytest.raises(TypeError):
        r468(frequency_hz=frequency)


@pytest.mark.parametrize(
    "options", [{"unit": "factor"}, {"reference_hz": "2khz"}, {"reference_hz": 6300}]
)
def test_invalid_options_at_dc(options):
    with pytest.raises(ValueError):
        r468(frequency_hz=0, **options)


def test_decimal_context_does_not_leak_into_scalar_results():
    nominal = r468(frequency_hz=6300)
    with localcontext() as context:
        context.prec = 9
        assert r468(frequency_hz=6300) == nominal
    assert nominal > float(Decimal("12.2"))  # not the trimmed meter model


@pytest.mark.parametrize("hz, nominal, lower, upper", SMPTE_TABLE)
def test_smpte_weighting_under_its_test_calibration(hz, nominal, lower, upper):
    adjusted = (
        r468(frequency_hz=hz, reference_hz=2000)
        - r468(frequency_hz=6300, reference_hz=2000)
        + 6.6
    )
    assert lower <= adjusted - nominal <= upper
