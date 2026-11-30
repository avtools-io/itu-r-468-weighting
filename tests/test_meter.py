import wave
from array import array
from math import ceil, pi, sqrt

import numpy as np
import pytest

from itu_r_468_weighting.audio import WeightingFilter, _FrontEnd, _response
from itu_r_468_weighting.meter import QuasiPeakMeter, _pcm_samples, measure_wav

from .constants import ITU_TABLE

RATES = (44100, 48000, 96000, 192000)
SINGLE = (
    (1, 0.135, 0.214),
    (2, 0.224, 0.316),
    (5, 0.34, 0.46),
    (10, 0.41, 0.55),
    (20, 0.44, 0.60),
    (50, 0.50, 0.68),
    (100, 0.58, 0.78),
    (200, 0.68, 0.92),
)
REPEATED = ((2, 0.43, 0.53), (10, 0.72, 0.82), (100, 0.94, 1.00))


def response(fs, mode, f):
    front = _FrontEnd(fs, mode)
    return np.array(
        _response(
            front.sections,
            front.internal_rate_hz,
            front.factor,
            f,
            cascade=front.cascade,
        )
    )


def analog_voltage(f):
    s = 2j * pi * np.asarray(f)
    v, i = 1, 1 / 600
    i = i + s * 31.47e-9 * v
    v = v + s * 0.02649 * i
    i = i + s * 9.21e-9 * v
    v = v + i / (s * 33.06e-9)
    i = i + s * 26.82e-9 * v
    v = v + s * 0.01288 * i
    i = i + s * 13.85e-9 * v
    return v + 600 * i


@pytest.mark.parametrize("fs", RATES)
def test_weighted_table(fs):
    rows = [row for row in ITU_TABLE if row[0] < fs / 2]
    gain = 20 * np.log10(abs(response(fs, "meter", [row[0] for row in rows])))
    for value, (hz, nominal, lower, upper) in zip(gain, rows):
        error = value - nominal
        if hz == 6300:
            # Numerical residue of the calibration solve, not mask tolerance.
            assert abs(error) < 2e-10
        else:
            assert lower <= error <= upper


@pytest.mark.parametrize("fs", RATES[1:])
def test_unweighted_mask_sweep_in_representable_band(fs):
    upper_test_hz = min(fs / 2 - 1, 100000)
    f = np.unique(
        np.r_[
            np.geomspace(1, upper_test_hz, 3000),
            [22.4, 31.5, 16000],
            [22400] if fs > 44800 else [],
        ]
    )
    gain = 20 * np.log10(abs(response(fs, "unweighted", f)))
    upper = (
        0.5
        + np.minimum(12 * np.log2(f / 22.4), 0)
        - np.maximum(18 * np.log2(f / 22400), 0)
    )
    lower = np.where(
        (f >= 31.5) & (f <= 16000),
        -0.5,
        np.where((f >= 22.4) & (f <= 22400), -6, -np.inf),
    )
    assert np.all(gain <= upper)
    assert np.all(gain >= lower)


@pytest.mark.parametrize("fs", RATES)
def test_published_waveform_gain_and_phase(fs):
    # Ignore the documented interpolation latency when comparing to the analog
    # transfer. Stay clear of the source Nyquist reconstruction transition.
    f = np.geomspace(31.5, min(31500, fs * 0.42), 500)
    ref = abs(analog_voltage(1000)) / analog_voltage(f)
    digital = response(fs, "published", f) * np.exp(2j * pi * f * 64 / fs)
    np.testing.assert_allclose(digital / ref, 1, atol=2e-4, rtol=0)
    weighting = WeightingFilter(sample_rate_hz=fs)
    lo, hi = weighting.verified_band_hz
    assert (lo, hi) == (f[0], f[-1])
    # Public downsampled impulse response includes every alias and the
    # actual decimation phase; compare its DTFT, not the internal design.
    impulse = [1.0] + [0.0] * 4095
    y = np.asarray(weighting.process(samples=impulse))
    measured = np.exp(-2j * pi * np.outer(f, np.arange(len(y))) / fs) @ y
    measured *= np.exp(2j * pi * f * 64 / fs)
    np.testing.assert_allclose(measured / ref, 1, atol=2e-4, rtol=0)


def test_waveform_transient_against_analog_bandlimited_reference():
    fs = 96000
    x = np.zeros(fs)
    time = np.arange(0, 0.005, 1 / fs)
    x[2048 : 2048 + len(time)] = np.sin(2 * pi * 5000 * time) * np.hanning(len(time))
    frequencies = np.fft.rfftfreq(len(x), 1 / fs)
    transfer = np.zeros_like(frequencies, dtype=complex)
    transfer[1:] = abs(analog_voltage(1000)) / analog_voltage(frequencies[1:])
    expected = np.fft.irfft(np.fft.rfft(x) * transfer, n=len(x))
    whole = WeightingFilter(sample_rate_hz=fs).process(samples=x)
    stream = WeightingFilter(sample_rate_hz=fs)
    chunked = np.concatenate(
        [stream.process(samples=chunk) for chunk in np.array_split(x, 17)]
    )
    np.testing.assert_allclose(chunked, whole, atol=3e-14, rtol=0)
    np.testing.assert_allclose(whole[64:], expected[:-64], atol=3e-5, rtol=0)


def read(fs, samples, *, weighting="weighted", tail=False, attenuation_db=0):
    meter = QuasiPeakMeter(
        sample_rate_hz=fs,
        weighting=weighting,
        volts_per_full_scale=1,
        attenuation_db=attenuation_db,
    )
    meter.process(samples=samples)
    return meter.finish() if tail else meter.reading


def tone(fs, seconds, frequency=5000):
    return np.sin(2 * pi * frequency * np.arange(ceil(fs * seconds)) / fs)


@pytest.mark.parametrize("fs", RATES)
def test_bursts_calibration_and_overswing(fs):
    steady = tone(fs, 4)
    scale_low, scale_high = QuasiPeakMeter(sample_rate_hz=fs).scale_limits_db
    assert scale_high - scale_low >= 20 and 2 <= scale_high <= 10
    target = 0.8 * 0.775 * 10 ** (scale_high / 20)
    attenuation = 20
    gain = target * 10 ** (attenuation / 20) / read(fs, steady).amplitude
    reference = read(fs, steady * gain, attenuation_db=attenuation).indication_amplitude
    assert reference == pytest.approx(target, abs=1e-12)
    for milliseconds, lower, upper in SINGLE:
        burst = tone(fs, milliseconds / 1000)
        burst = np.pad(burst, (0, fs))  # include post-burst maximum
        measured = read(
            fs, gain * burst, attenuation_db=attenuation
        ).indication_amplitude
        assert lower <= measured / reference <= upper
        # Second procedure: reduce attenuation to restore the indication.
        adjusted = attenuation + 20 * np.log10(measured / reference)
        assert read(
            fs, gain * burst, attenuation_db=adjusted
        ).indication_amplitude == pytest.approx(reference, abs=1e-12)
        assert lower <= 10 ** ((adjusted - attenuation) / 20) <= upper
    t = np.arange(fs * 4)
    for count, lower, upper in REPEATED:
        phase = (t * count % fs) / (count * fs)
        train = np.where(phase < 0.005, np.sin(2 * pi * 5000 * phase), 0)
        # With a linear attenuator ahead of a positively homogeneous
        # detector, the ratio is invariant at every range. Exercise both
        # endpoints and the nominal setting through the real processing path.
        for range_db in (0, attenuation, 120):
            signal = gain * train * 10 ** ((range_db - attenuation) / 20)
            reading = read(fs, signal, tail=True, attenuation_db=range_db)
            assert lower <= reading.indication_amplitude / reference <= upper
    calibrated = 0.775 * sqrt(2) * tone(fs, 4, 1000)
    result = read(fs, calibrated)
    assert result.unit == "dBqps"
    assert abs(result.level_db) < 2e-9  # numerical steady signal and calibration
    assert read(fs, np.r_[np.zeros(fs // 20), calibrated]).level_db < 0.3


@pytest.mark.parametrize("fs", RATES)
def test_overload_scaling_and_reversibility(fs):
    burst = np.pad(tone(fs, 0.0006), (0, fs))
    _, scale_high = QuasiPeakMeter(sample_rate_hz=fs).scale_limits_db
    scale_amplitude = 0.775 * 10 ** (scale_high / 20)
    full_scale = scale_amplitude * burst / read(fs, burst).amplitude
    for range_db in (0, 20):
        for input_drop_db in (0, 5, 10, 15, 20, -21):
            samples = full_scale * 10 ** ((range_db - input_drop_db) / 20)
            indication = read(fs, samples, attenuation_db=range_db).indication_db
            assert abs(indication - scale_high + input_drop_db) <= 1
    if fs < 48000:
        with pytest.raises(ValueError, match="at least 48000"):
            read(fs, [0], weighting="unweighted")
        return
    t = np.arange(fs)
    pulses = ((t * 100 % fs) * 10 < fs).astype(float)
    target = 0.8 * scale_amplitude
    pulses *= target / read(fs, pulses, weighting="unweighted", tail=True).amplitude
    positive = read(fs, pulses, weighting="unweighted", tail=True)
    negative = read(fs, -pulses, weighting="unweighted", tail=True)
    assert positive.indication_amplitude == pytest.approx(target, abs=1e-12)
    assert "unweighted" in positive.unit
    assert abs(positive.indication_db - negative.indication_db) <= 0.5


def test_wav_channels_volts_and_tail(tmp_path):
    fs = 48000
    pcm = (tone(fs, 0.005) * 16000).astype("<i2")
    path = tmp_path / "burst.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, fs, 0, "NONE", "not compressed"))
        wav.writeframes(np.column_stack((pcm, np.zeros_like(pcm))).tobytes())
    samples = pcm / 32768
    meter = QuasiPeakMeter(sample_rate_hz=fs)
    meter.process(samples=samples[:19])
    meter.process(samples=samples[19:])
    before_tail = meter.reading.amplitude
    expected = meter.finish()
    assert expected.amplitude > before_tail
    assert meter.finish() == expected
    with pytest.raises(RuntimeError):
        meter.process(samples=[])
    left, right = measure_wav(path=path)
    assert left.amplitude == pytest.approx(expected.amplitude, abs=1e-13)
    assert "digital" in left.unit
    assert right.level_db == -np.inf
    left, _ = measure_wav(path=path, volts_per_full_scale=2)
    assert left.amplitude == pytest.approx(2 * expected.amplitude)
    assert left.unit == "dBqps"


def test_pcm_signed_24_bit():
    data = bytes.fromhex("000080 ffffff 000000 ffff7f")
    np.testing.assert_array_equal(
        _pcm_samples(data, 3, 2), [[-1, 0], [-(2**-23), 1 - 2**-23]]
    )


def test_virtual_attenuation_and_optional_trace():
    fs = 48000
    samples = array("d", tone(fs, 0.05))
    full = QuasiPeakMeter(sample_rate_hz=fs, volts_per_full_scale=2)
    attenuated = QuasiPeakMeter(
        sample_rate_hz=fs, volts_per_full_scale=2, attenuation_db=20
    )
    trace = full.process(samples=samples)
    assert isinstance(trace, array)
    assert max(trace) == full.reading.indication_amplitude
    assert attenuated.process(samples=samples, return_trace=False) is None
    assert full.finish().level_db == pytest.approx(
        attenuated.finish().level_db, abs=1e-10
    )
    assert full.reading.amplitude == pytest.approx(attenuated.reading.amplitude)
    assert attenuated.reading.indication_db == pytest.approx(
        full.reading.indication_db - 20
    )


@pytest.mark.parametrize("remove", [99, 100, 200])
def test_rejects_truncated_wav(tmp_path, remove):
    path = tmp_path / "broken.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(200))
    path.write_bytes(path.read_bytes()[:-remove])
    with pytest.raises(wave.Error, match="partial PCM frame|declared frame count"):
        measure_wav(path=path)


@pytest.mark.parametrize("fs", RATES)
def test_weighted_mask_with_explicit_anchor_alignment(fs):
    # Diagnostic, not a claim about how ITU resolves the difference between
    # the theoretical Fig. 1a center and the printed 6.3 kHz table anchor.
    points = [31.5, 100, 1000, 5000, 6300, 20000, 31500]
    upper_hz = 31500 if fs >= 96000 else 20000
    frequencies = np.unique(
        np.r_[np.geomspace(31.5, upper_hz, 2000), [f for f in points if f <= upper_hz]]
    )
    actual = response(fs, "meter", frequencies)
    nominal = analog_voltage(6300) / analog_voltage(frequencies)
    error = 20 * np.log10(abs(actual / nominal)) - 12.2
    tolerance = np.interp(
        np.log(frequencies), np.log(points), [2, 1, 0.5, 0.5, 0, 2, 2.8]
    )
    lower = np.where(frequencies > 20000, -np.inf, -tolerance)
    # Exclude only the zero-width anchor, checked independently in Table 1.
    valid = frequencies != 6300
    assert np.all(error[valid] >= lower[valid])
    assert np.all(error[valid] <= tolerance[valid])


@pytest.mark.parametrize(
    "width, data, expected",
    [
        (1, "00 80 ff", [-1, 0, 127 / 128]),
        (2, "0080 0000 ff7f", [-1, 0, 32767 / 32768]),
        (4, "00000080 00000000 ffffff7f", [-1, 0, 2147483647 / 2147483648]),
    ],
)
def test_pcm_formats(width, data, expected):
    assert list(_pcm_samples(bytes.fromhex(data), width, 1)[0]) == expected


def test_rejected_sample_block_does_not_advance_state():
    first = WeightingFilter(sample_rate_hz=48000)
    second = WeightingFilter(sample_rate_hz=48000)
    samples = array("d", [1, 0, 0] * 30)
    assert first.process(samples=[]) == array("d")
    with pytest.raises(ValueError, match="finite"):
        first.process(samples=[0.1, float("nan"), 0.2])
    assert first.process(samples=samples) == second.process(samples=samples)
    assert WeightingFilter(sample_rate_hz=88200).verified_band_hz is None


@pytest.mark.parametrize("fs", [*RATES, 88200])
def test_input_rate_filter_matches_oversampled_reference(fs):
    t = np.arange(640) / fs
    samples = array(
        "d", np.sin(2 * pi * 440 * t) + 0.2 * np.cos(2 * pi * 0.48 * fs * t)
    )
    reference = _FrontEnd(fs, "published").process(samples)[0]
    waveform = WeightingFilter(sample_rate_hz=fs)
    actual = waveform.process(samples=samples[:23]) + waveform.process(
        samples=samples[23:]
    )
    # The different arithmetic order affects cancellation when the poles are
    # closest to unity (192 kHz). This bounds numerical error, not mask error.
    np.testing.assert_allclose(actual, reference, rtol=0, atol=2e-11)
