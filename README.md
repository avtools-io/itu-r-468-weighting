# itu-r-468-weighting

A Python implementation of the ITU-R BS.468-4 audio noise-weighting filter. It models the analog weighting network specified by ITU and reproduces its gain and phase response when filtering digital audio. An optional quasi-peak meter applies the weighting and measures noise levels from audio streams or WAV files.

Use `r468()` to look up the filter gain at a single frequency. The scalar response, waveform filter, and quasi-peak meter are all implemented in pure Python using only the standard library. No compiler or third-party packages are needed at runtime.

```sh
pip install itu-r-468-weighting
```

## Look up the filter gain with `r468()`

```python
from itu_r_468_weighting.filter import r468

r468(frequency_hz=6300)                             # about +12.216734 dB
r468(frequency_hz=2000, reference_hz=2000, unit="linear")  # 1.0
r468(frequency_hz=0)                               # -inf dB
```

All arguments are keyword-only. `frequency_hz` is finite and nonnegative. `reference_hz` is `1000` (default) or `2000`; `unit` is `"db"` (default) or `"linear"`, an amplitude multiplier. The reference frequency has unity gain. DC has zero amplitude gain.

The transfer function is derived from the circuit in [ITU-R BS.468-4 Figure 1a](https://www.itu.int/dms_pubrec/itu-r/rec/bs/R-REC-BS.468-4-198607-I!!PDF-E.pdf), including its unmodified **33.06 nF** capacitor and its 600 Ω source and load. The scalar evaluator uses exact rational component arithmetic for coefficients, then a high-precision decimal working context before returning a Python `float`. It does not round to the table or claim a proof of correct rounding for every input. The circuit as printed gives about +12.216734 dB at 6.3 kHz relative to 1 kHz, not exactly Table 1's +12.2 dB. The 2 kHz reference changes the overall gain only; it does not implement the [SMPTE RP 2054 loudness measurement](https://pub.smpte.org/latest/rp2054/rp2054-2010.pdf).

### Filter response plots

![BS.468-4 filter gain in decibels, normalized at 1 kHz and 2 kHz](images/filter_gain_db.png)

![BS.468-4 linear amplitude gain, normalized at 1 kHz and 2 kHz](images/filter_gain.png)

### Updating from 2.x

`r468(6300, "2khz", "factor")` becomes `r468(frequency_hz=6300, reference_hz=2000, unit="linear")`. `khz_option` and `returns` were removed. Gains now use exact reference normalization rather than legacy offsets, and DC in dB is now `-inf`, not `0.0`.

## Filter a waveform or run the meter

```python
from itu_r_468_weighting.audio import WeightingFilter
from itu_r_468_weighting.meter import QuasiPeakMeter, measure_wav

weighting = WeightingFilter(sample_rate_hz=48000)
weighted = weighting.process(samples=[0.0, 0.1, 0.0])

meter = QuasiPeakMeter(sample_rate_hz=48000, volts_per_full_scale=2.0)
trace = meter.process(samples=[0.0, 0.1, 0.0])  # don't pre-weight the input
peak = meter.finish()                         # includes the post-input response

channels = measure_wav(path="recording.wav", volts_per_full_scale=2.0)
```

- `WeightingFilter` is a causal digital model of the **published analog network**. It uses the network’s impulse response to reproduce both gain and phase. It retains state between calls and returns one sample per input sample. The input-rate implementation folds oversampling and downsampling into equivalent coefficients and retains the 64-sample delay of the original interpolation filter. Pass in zeros to read the remaining response. `verified_band_hz` gives the band exercised by the filter verification at the tested rates; near Nyquist the reconstruction filter changes the response.
- `QuasiPeakMeter` uses a separately **calibrated weighting filter**. It implements the capacitor adjustment described in Figure 1a to target +12.2 dB at 6.3 kHz. Its rectifier and reading-device time constants are implementation choices, not values mandated by ITU. `process()` returns the oversampled indicator trace as an `array('d')`; `trace_sample_rate_hz` gives its rate. Pass `return_trace=False` when you need only the maximum. `finish()` processes three seconds of silence before reporting the maximum indication.
- `weighting="unweighted"` uses a distinct bandwidth-limited path based on Annex 2 rather than bypassing all filtering. This mode requires at least 48 kHz. `attenuation_db` selects a virtual meter range: use `indication_amplitude` / `indication_db` to read the virtual scale, and `amplitude` / `level_db` for the input-referred measurement.
- `measure_wav()` accepts 8-, 16-, 24-, or 32-bit integer PCM supported by Python's `wave` module and returns one result per channel. Truncated data and partial PCM frames raise `wave.Error`. No downmix is applied. `volts_per_full_scale` is the voltage at a sample value of +1; omit it for a digital-relative result (0 dB for a unit-RMS calibrated tone). Only calibrated weighted voltage readings are called **dBqps**. For input samples already in volts, pass `volts_per_full_scale=1.0`.

### Verification and limits

The tests exercise 44.1, 48, 96 and 192 kHz: the representable ITU weighting table points, the Annex 2 unweighted mask on a frequency sweep, single and repetitive bursts, alternate attenuation settings, overload scaling, polarity reversal, overswing and voltage calibration. Unweighted mode rejects 44.1 kHz rather than silently missing part of the Annex 2 response. Neither 44.1 nor 48 kHz can exercise the 31.5 kHz weighted point; upsampling does not recover missing input bandwidth. Other integer rates from 44.1 to 192 kHz are accepted but are not individually qualified by the test suite. These are software checks, not certification of the continuous weighted mask, electrical impedance, ADC clipping, or hardware headroom.

## Development

Install `requirements_dev.txt` and run `python -m pytest`. NumPy and mpmath are test dependencies only. Run `python benchmark.py` for scalar, waveform, meter, and WAV timings. See [verification and benchmark results](docs/verification.rst).
