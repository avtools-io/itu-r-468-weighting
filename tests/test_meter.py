import wave
from math import ceil, pi, sqrt

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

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
    return _response(front.branches, front.internal_rate_hz, front.factor, f)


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


@pytest.mark.parametrize("fs", RATES)
def test_unweighted_mask_sweep_in_representable_band(fs):
    # At 44.1 kHz the source's anti-imaging transition falls inside the
    # 22.4 kHz mask edge. Qualify only through 20 kHz at this rate.
    upper_test_hz = 20000 if fs == 44100 else min(fs / 2 - 1, 100000)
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
    reference = read(fs, steady * gain, attenuation_db=attenuation).amplitude
    assert reference == pytest.approx(target, abs=1e-12)
    for milliseconds, lower, upper in SINGLE:
        burst = tone(fs, milliseconds / 1000)
        burst = np.pad(burst, (0, fs))  # include post-burst maximum
        measured = read(fs, gain * burst, attenuation_db=attenuation).amplitude
        assert lower <= measured / reference <= upper
        # Second procedure: reduce attenuation to restore the indication.
        adjusted = attenuation + 20 * np.log10(measured / reference)
        assert read(
            fs, gain * burst, attenuation_db=adjusted
        ).amplitude == pytest.approx(reference, abs=1e-12)
        assert lower <= 10 ** ((adjusted - attenuation) / 20) <= upper
    t = np.arange(fs * 4)
    for count, lower, upper in REPEATED:
        phase = (t * count % fs) / (count * fs)
        train = np.where(phase < 0.005, np.sin(2 * pi * 5000 * phase), 0)
        reading = read(fs, gain * train, tail=True, attenuation_db=attenuation)
        assert lower <= reading.amplitude / reference <= upper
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
            indication = read(fs, samples, attenuation_db=range_db).level_db
            assert abs(indication - scale_high + input_drop_db) <= 1
    t = np.arange(fs) / fs
    pulses = np.where(np.remainder(t * 100, 1) < 0.1, 1.0, 0.0)
    positive = read(fs, pulses, weighting="unweighted")
    negative = read(fs, -pulses, weighting="unweighted")
    assert "unweighted" in positive.unit
    assert abs(positive.level_db - negative.level_db) <= 0.5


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
        _pcm_samples(data, 3, 2), [[-1, -(2**-23)], [0, 1 - 2**-23]]
    )
