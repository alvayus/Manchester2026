# Data quality of the three representations (before classification)

1,098 audios (`subset_122x9.txt`: 122 sentences x 9 speakers, 1.18 h), `analyse_quality.py`. Figures and numbers in
`figures/` (`quality_summary.json`). FPGA: left ear unless said otherwise. CARFAC at two thresholds set on these 1,098 audios
(`calibrate_theta_full.py`): θ = 0.262 gives the rate of one FPGA ear and θ = 2.82 that of the FFT encoder.

| | FPGA cochlea | CARFAC (θ 0.262) | CARFAC (θ 2.82) | FFT encoder |
|---|---|---|---|---|
| Events / s (whole audio) | 477k | 477k | 24.6k | 24.6k |
| Events / s in speech / in silence (median) | 526k / 200k | 530k / 11k | 29k / 2 | 28k / 4.5k |
| Speech/silence contrast (median, IQR) | 4.1 dB (3.2–5.0) | 16.4 dB (11–22) | 30 dB (16–39) | 8.1 dB (4.7–11) |
| Level slope (log rate vs log RMS) | 0.38 | 0.94 | 1.70 | 0.40 |
| Channels with a best frequency | 41 / 64 | 69 / 100 | 98 / 100 | 88 / 128 |
| Best vs nominal frequency, 100 Hz–8 kHz (median) | 0.40 oct | 0.17 oct | 2.0 oct | 0.04 oct |
| Tuning width (median) | 2.1 oct | 1.7 oct | 6.8 oct | 1.9 oct |
| Spectral decoding R² (mean; <0.5 / 0.5–2 / 2–8 / >8 kHz) | 0.45 (0.73 / 0.63 / 0.55 / <0) | 0.36 (0.84 / 0.70 / 0.31 / <0) | 0.11 (0.61 / 0.43 / 0.05 / <0) | 0.45 (0.34 / 0.50 / 0.68 / 0.14) |
| Voiced windows whose events show the F0 | 70% | 65% | 55% | 61% |
| Computation time / audio time | hardware, real time | 0.35 | 0.32 | 1.58 |

## Main differences

- **Cost.** The FPGA cochlea gives 0.48 M events/s, 19 times the FFT encoder; CARFAC is compared at both rates. A θ
  chosen on 10 audios did not hold for the 1,098 (35–50% more events), because the rate of CARFAC grows much faster
  with the level (below): θ has to be set on the whole set. On the CPU, CARFAC runs 4.5 times faster than the FFT
  encoder.
- **Silence.** The FPGA fires a lot in silence (200k events/s, 38% of the speech rate): a contrast of only 4 dB. The FFT
  encoder also reacts to the background noise (8 dB). CARFAC is almost silent outside speech (16–30 dB), because its
  integrate-and-fire threshold works as a noise gate.
- **Level.** The FPGA and the FFT encoder compress the level (rate ∝ RMS^0.4). CARFAC does not (slope 0.9–1.7: its AGC
  does not reach the integrate-and-fire stage), so a quiet speaker gives ten times fewer events than a loud one: a
  normalisation of the input level or of the events would be needed before classification.
- **Frequency map.** The FFT encoder follows its nominal frequencies exactly (0.04 oct) and CARFAC at θ 0.262 closely
  (0.17 oct). The FPGA follows its design (`CFBank_64_20_22000.vhd`) at low frequencies (channels 40–55, 100–300 Hz)
  and around 5 kHz, but its channels are broad with speech and its highest channels (above ~10 kHz) do not follow the
  spectrum. At θ 2.82, CARFAC only keeps the channels below ~1 kHz: the others fire only for loud vowels and follow the
  overall loudness.
- **Spectral content.** The FPGA and the FFT encoder carry the same amount of the spectrum (R² 0.45, against 0.36 for CARFAC at the same rate as the FPGA), with opposite
  strengths: the FPGA and CARFAC are best below 2 kHz (vowels, formants), the FFT encoder above 2 kHz (fricatives).
  CARFAC loses everything above ~3 kHz (each section passes lower frequencies, so vowel energy reaches the high
  sections); at the rate of the FFT encoder it keeps very little (R² 0.11 against 0.45). None of them carries the spectrum above ~10 kHz, which speech hardly uses.
- **Timing.** The F0 is visible in the event trains of 55–70% of the voiced windows, best in the FPGA. The FFT encoder
  shows it although its frames are spectral, because with one-sample hops each glottal pulse changes the spectrum.
- **FPGA ears.** Both ears give the same rates (right/left 1.00) and similar patterns (correlation of the counts 0.96,
  IQR 0.93–0.97): the analog chain differs a little, so the second ear can be used as data augmentation, not as a
  second view.

## Limits

- No classification yet: these measures say what each representation keeps, not how well a sentence is recognised.
- The FPGA sees the analog output of the PC sound card; CARFAC and the FFT encoder read the file.
- The events of CARFAC depend on our conversion (integrate-and-fire with polarity on the basilar membrane) and on θ.
- The FFT encoder runs unchanged: its `delta` argument is ignored (fixed at 0.4), and its STFT is set for 48 kHz while
  the audios are 44.1 kHz (bin k is k·172 Hz). Worth telling Ed.
- The reference spectrum (64 ERB bands, 50 Hz–20 kHz) and the speech/silence masks (Whisper word times) are ours.
