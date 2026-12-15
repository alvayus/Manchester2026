# Comparison: FPGA cochlea, CARFAC and FFT encoder

The same trimmed audios (`Dataset (Trim)`, 44.1 kHz) through three event-based representations:

| Method | Source | Channels | Events |
|---|---|---|---|
| FPGA cochlea (NAS) | `.aedat` captured from the board (`Aedat files`, read with AERzip) | 64 per ear, 0 = highest frequency (`nas_cutoffs_hz.txt`, from `CFBank_64_20_22000.vhd`) | ON/OFF, address = ear·128 + channel·2 + polarity |
| CARFAC | André van Schaik's `CARFACAGC.ipynb` ([vschaik/CARFAC](https://github.com/vschaik/CARFAC), commit 914d2d1), compiled with numba (`carfac_agc.py`) | 100 sections, 103 Hz to 12.7 kHz (Greenwood) | Integrate-and-fire with polarity on the basilar membrane displacement (`carfac_events.py`) |
| FFT encoder | Ed's `FFTBasedConverter` ([event-based-audio-encoding](https://github.com/Event-based-processing-Manchester/event-based-audio-encoding), commit a421b5c), run unchanged | 128 bands of 172 Hz | ON/OFF when a band changes by more than `delta` |

## Setup

- Python 3.11: `py -3.11 -m venv .venv`, then `.venv\Scripts\python -m pip install -r requirements.txt`
- Both external repositories cloned in `../External/CARFAC_vschaik` and `../External/event-based-audio-encoding`
  (git-ignored; Ed's repository is private)

## Scripts

| Script | What it does |
|---|---|
| `verify_carfac.py` | Runs the notebook's own cells (4, 6, 8, 10) and checks that `carfac_agc.py` gives the same outputs; plots the frequency responses as in the notebook |
| `calibrate_theta_full.py` | Sets both thresholds on a long list of audios (`subset_122x9.txt`), the ones in use; the 10-audio values are kept in `carfac_theta*_10audios.json` |
| `calibrate_theta.py` | Chooses the integrate-and-fire threshold of CARFAC: the rate of one FPGA ear (`carfac_theta.json`) or a given rate (`--target-rate`, e.g. the FFT encoder: `carfac_theta_fft.json`) |
| `compare_prototype.py` | Figure per audio with the three representations, and their event rates |
| `extract_features.py` | Per-audio features (10 ms counts per channel, 0.5 ms event trains, speech/silence masks from the Whisper words) for the quality analysis; `--carfac-only` recomputes only CARFAC after a new θ |
| `analyse_quality.py` | Data quality without classification: rates and cost, speech/silence contrast, level dependence, frequency map, spectral fidelity (linear decoding, one speaker left out), pitch, agreement of the two FPGA ears |

`subset_122x9.txt` lists the 1,098 audios used: the 122 sentences recorded by all 9 speakers, with labels that match
the sentence of their position.

Adaptations, outside the models themselves:
- CARFAC runs at fs = 44.1 kHz (every coefficient is computed from fs in the notebook too), with 0.3 s of silence
  before the audio (the notebook starts with the transmitter reservoir full, which gives a burst in the first ~50 ms)
- The threshold of CARFAC is set from the event rate (`calibrate_theta.py`)

Results go to `results/` (git-ignored); the figures of the quality analysis are copied to `figures/` and summarised in
[RESULTS.md](RESULTS.md).
