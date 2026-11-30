"""Stateful waveform filtering (requires the optional ``audio`` extra)."""

from functools import lru_cache
from math import ceil, pi

import numpy as np
from scipy import signal
from scipy.optimize import brentq

from ._circuit import CAPACITOR_NF, denominator

_MIN_RATE = 44100
_MAX_RATE = 192000


def _check_rate(sample_rate_hz):
    if type(sample_rate_hz) is not int or not _MIN_RATE <= sample_rate_hz <= _MAX_RATE:
        raise ValueError("sample_rate_hz must be an integer between 44100 and 192000")


def _samples(samples):
    array = np.asarray(samples)
    if array.ndim != 1 or array.dtype.kind not in "fiu" or not np.isfinite(array).all():
        raise ValueError(
            "samples must be a one-dimensional array of finite real numbers"
        )
    return array.astype(float, copy=False)


def _digital_weighting(sample_rate_hz, capacitor_nf):
    # Find poles in dimensionless units to avoid taking roots of a polynomial
    # with coefficients spread over many orders of magnitude.
    scale = 2 * pi * 1000
    a = [float(c) * scale**k for k, c in enumerate(denominator(capacitor_nf))]
    poles = np.roots(a[::-1])
    # Sample the analog impulse response. Its residues are p / D'(p) in
    # dimensionless units, up to a common gain removed at calibration.
    derivative = np.polynomial.polynomial.polyder(a)
    residues = poles / np.polynomial.polynomial.polyval(poles, derivative)
    residues *= scale / sample_rate_hz
    discrete_poles = np.exp(poles * (scale / sample_rate_hz))
    # Real second-order branches in parallel preserve the sampled impulse
    # without converting near-unit poles to a high-order direct form.
    sections = []
    real_terms = []
    for pole, residue in zip(discrete_poles, residues):
        if pole.imag > 0:
            sections.append(
                [
                    2 * residue.real,
                    -2 * (residue * pole.conjugate()).real,
                    0,
                    1,
                    -2 * pole.real,
                    abs(pole) ** 2,
                ]
            )
        elif pole.imag == 0:
            real_terms.append((pole.real, residue.real))
    (p, r), (q, t) = real_terms
    sections.append([r + t, -(r * q + t * p), 0, 1, -(p + q), p * q])
    # Impulse sampling aliases a tiny residual into DC. Subtract that residual
    # in the direct term so the digital model keeps the ladder's DC zero.
    dc = sum((b0 + b1 + b2) / (1 + a1 + a2) for b0, b1, b2, _, a1, a2 in sections)
    sections.append([-dc, 0, 0, 1, 0, 0])
    return tuple(np.array([section]) for section in sections)


def _response(branches, sample_rate_hz, factor, frequencies):
    """Fundamental response, including the causal interpolation filter."""
    response = sum(
        signal.sosfreqz(sos, worN=frequencies, fs=sample_rate_hz)[1] for sos in branches
    )
    _, interpolation = signal.freqz(
        _interpolation(factor) / factor, worN=frequencies, fs=sample_rate_hz
    )
    return response * interpolation


@lru_cache(maxsize=16)
def _sos(sample_rate_hz, factor, mode):
    if mode == "unweighted":
        # Annex 2 realization, not a bypass. Higher orders than the mask's
        # asymptotic slopes leave room for a flat passband at its inner edges.
        high = signal.butter(5, 24.4, "highpass", fs=sample_rate_hz, output="sos")
        low = signal.butter(6, 20800, "lowpass", fs=sample_rate_hz, output="sos")
        branches = (np.vstack((high, low)),)
    else:
        capacitance = CAPACITOR_NF
        if mode == "meter":
            # Trim against the realized response, including the small shifts
            # from discretization and interpolation. Do not alter r468().
            target = 10 ** (12.2 / 20)

            def residual(value):
                candidate = _digital_weighting(sample_rate_hz, str(value))
                ref, anchor = _response(candidate, sample_rate_hz, factor, [1000, 6300])
                return abs(anchor / ref) - target

            capacitance = str(brentq(residual, 32.8, 33.4, xtol=1e-12))
        branches = _digital_weighting(sample_rate_hz, capacitance)
    (reference,) = _response(branches, sample_rate_hz, factor, [1000])
    for branch in branches:
        branch[0, :3] /= abs(reference)
    return branches


@lru_cache(maxsize=16)
def _interpolation(factor):
    return factor * signal.firwin(128 * factor + 1, 1 / factor, window=("kaiser", 10))


class _FrontEnd:
    def __init__(self, sample_rate_hz, mode):
        _check_rate(sample_rate_hz)
        self.factor = ceil(384000 / sample_rate_hz)
        self.internal_rate_hz = self.factor * sample_rate_hz
        self.branches = _sos(self.internal_rate_hz, self.factor, mode)
        self.states = [np.zeros((len(branch), 2)) for branch in self.branches]
        # Streaming polyphase interpolation. Each input sample produces exactly
        # `factor` outputs, independent of how the source is split into blocks.
        taps = _interpolation(self.factor)
        self.phases = [taps[k :: self.factor] for k in range(self.factor)]
        self.phase_states = [np.zeros(len(h) - 1) for h in self.phases]

    def process(self, samples):
        if not len(samples):
            return np.empty(0)
        interpolated = np.empty(len(samples) * self.factor)
        for k, coefficients in enumerate(self.phases):
            shifted, self.phase_states[k] = signal.lfilter(
                coefficients, [1], samples, zi=self.phase_states[k]
            )
            interpolated[k :: self.factor] = shifted
        result = np.zeros_like(interpolated)
        for k, branch in enumerate(self.branches):
            response, self.states[k] = signal.sosfilt(
                branch, interpolated, zi=self.states[k]
            )
            result += response
        return result


class WeightingFilter:
    """Causal Figure 1a weighting at 1 kHz for a single sample stream.

    Output is at the input sample rate. Interpolation adds a fixed delay of 64
    input samples, in addition to the phase response of the weighting circuit.
    Send zeros at end of input to obtain the filter's remaining response.
    """

    def __init__(self, *, sample_rate_hz: int):
        self._front_end = _FrontEnd(sample_rate_hz, "published")

    def process(self, *, samples):
        """Return the next weighted samples, retaining state for the next call."""
        return self._front_end.process(_samples(samples))[:: self._front_end.factor]
