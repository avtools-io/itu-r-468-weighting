Verification and performance
============================

The table below describes software evidence, not hardware certification.
Unless noted, the meter tests run at 44.1, 48, 96 and 192 kHz. The bare
``WeightingFilter`` uses the published Figure 1a component values. The
meter uses the separately adjusted realization; a detector indication for
an off-reference tone is not a measurement of the linear front-end gain.

.. list-table:: ITU-R BS.468-4 checks
   :header-rows: 1
   :widths: 24 76

   * - Requirement
     - Evidence and limitations
   * - §1: weighted response
     - Representable Table 1 points pass. The 6.3 kHz front-end calibration
       is checked with a small numerical allowance for the solver, not a
       widened engineering tolerance. A dense sweep also checks the Figure 2
       tolerance shape with the two responses explicitly aligned at 6.3 kHz;
       this is a diagnostic using a stated interpretation, not a proof of
       continuous-mask conformance. 31.5 kHz is tested at 96 and 192 kHz only.
   * - §2.1: single bursts
     - All Table 2 durations pass under fixed and adjusted indication levels.
   * - §2.2: repetitive bursts
     - All three Table 3 repetition rates pass at 0, 20 and 120 dB attenuation.
       A positive scalar attenuator and the positively homogeneous detector
       make the burst-to-steady ratio invariant between the tested settings
       when there is no clipping or overflow.
   * - §2.3: overload and linearity
     - Software indication follows the specified input steps across 20 dB
       and remains unclipped at +21 dB over virtual full scale at the tested
       settings. No analog or ADC headroom is inferred.
   * - §2.4: polarity reversal
     - At 48, 96 and 192 kHz, the unweighted pulse test is performed at 80%
       of virtual full scale, then repeated with opposite polarity.
   * - §§2.5–2.6: overswing and calibration
     - The switched-on 1 kHz tone passes the overswing check. The 0.775 V RMS
       reference reads 0 dBqps at zero attenuation; the virtual scale spans
       −18 to +6 dB. Reports distinguish scale indication from input level.
   * - §2.7: impedance and termination
     - Requires physical hardware. The modeled 600 Ω ladder source/load do
       not establish the input impedance of an ADC or measuring instrument.
   * - Annex 2: unweighted bandwidth
     - Frequency sweeps pass over the checked portions of the mask at 48,
       96 and 192 kHz, including the 22.4 kHz edge. 44.1 kHz is rejected for
       unweighted measurements. No claim is made above the input Nyquist
       frequency or between every pair of points in the sweep.

The public waveform filter's gain and phase checks cover 31.5 Hz through
``min(31500, 0.42 * sample_rate_hz)`` at the four verified sample rates.
These checks use the returned, downsampled impulse response and account for
64 input samples of interpolation delay. Frequencies closer to Nyquist
are accepted but outside this verification band. Other supported integer
sample rates are not individually qualified.

Performance
-----------

``python benchmark.py`` uses only standard-library modules and the installed
package. It reports medians of five runs, with input generation outside the
STREAMING timings. The figures below compare PR #63 before the review fixes
(``e6a91b7``, NumPy/SciPy backend) with the bundled C backend on Apple Silicon,
CPython 3.12.9, at 48 kHz. Times are milliseconds per operation; stream
operations process one second of input. WAV timing includes both post-rolls.

.. list-table:: Local benchmark
   :header-rows: 1

   * - Operation
     - Before (ms)
     - After (ms)
   * - Scalar dB lookup
     - 0.0541
     - 0.0294
   * - Scalar linear lookup
     - 0.0066
     - 0.0067
   * - Scalar sweep, 1024 frequencies
     - 56.04
     - 31.80
   * - Waveform setup, warm
     - 0.0037
     - 0.0009
   * - Waveform, one block
     - 20.43
     - 17.87
   * - Waveform, 256-frame blocks
     - 50.61
     - 17.62
   * - Meter setup, calibration uncached
     - 394.91
     - 129.26
   * - Meter setup, warm
     - 0.0042
     - 0.0013
   * - Weighted meter, with trace
     - 65.27
     - 20.07
   * - Weighted meter, summary only
     - 66.57¹
     - 19.90
   * - Unweighted meter, summary only
     - 58.21¹
     - 22.03
   * - Stereo 16-bit WAV with tail
     - 520.88
     - 166.79

¹ The old meter always built the trace, even when the caller only needed a
summary. Its best available path is used in the comparison.

The DSP kernel uses contiguous channel buffers and structure-of-arrays
storage for filter coefficients and state. One processing loop handles
waveform output, indicator traces and summary-only metering. The summary
path does not allocate an oversampled trace. The scalar API retains high
precision; it is still slower than the original 2.x float implementation.
