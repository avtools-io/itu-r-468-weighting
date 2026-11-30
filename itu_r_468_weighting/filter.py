"""Scalar response of the published ITU-R BS.468-4 weighting circuit."""

from math import inf, isfinite
from typing import Union

from ._circuit import normalized_gain


def r468(
    *, frequency_hz: Union[int, float], reference_hz: int = 1000, unit: str = "db"
) -> float:
    """Return the noise-weighting filter gain at a single frequency.

    The gain is derived from Figure 1a and referenced to 1000 Hz or 2000 Hz.
    ``frequency_hz`` must be finite and nonnegative. ``unit`` is ``"db"``
    or ``"linear"`` (an amplitude multiplier). DC returns negative infinity
    in dB or zero in linear units. This is not a quasi-peak measurement.
    """
    if isinstance(frequency_hz, bool) or not isinstance(frequency_hz, (int, float)):
        raise TypeError("frequency_hz must be a real number (int or float)")
    if (
        isinstance(frequency_hz, float) and not isfinite(frequency_hz)
    ) or frequency_hz < 0:
        raise ValueError("frequency_hz must be finite and nonnegative")
    if type(reference_hz) is not int or reference_hz not in (1000, 2000):
        raise ValueError("reference_hz must be 1000 or 2000")
    if unit not in ("db", "linear"):
        raise ValueError('unit must be "db" or "linear"')
    if frequency_hz == 0:
        return -inf if unit == "db" else 0.0
    return normalized_gain(frequency_hz, reference_hz, unit)
