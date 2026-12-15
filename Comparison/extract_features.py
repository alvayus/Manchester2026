"""Per-audio features of the three representations, for the comparison of their data quality (analyse_quality.py).

For each trimmed audio (<speaker>/<recording>) it saves results/features/<speaker>_<recording>.npz with:
- ref: log power spectrogram of the audio in N_BANDS ERB-spaced bands (10 ms frames), the reference
- speech / silence: masks of the 10 ms frames inside the Whisper words / farther than SILENCE_MARGIN_S from any word
- for each method, counts_<method> (channels x 10 ms frames) and train_<method> (events of all channels in 0.5 ms bins):
    nas_L, nas_R: FPGA cochlea, left and right ear (64 channels, 0 = highest frequency; both ears got the same signal)
    carfac_nas, carfac_fft: CARFAC events (integrate-and-fire on BM, 100 sections), theta matched to the rate of one ear of
                            the FPGA and to the rate of the FFT encoder (calibrate_theta.py)
    fft: Ed's FFT encoder, run unchanged (128 bands of 172 Hz)
and a row of numbers per audio in results/features/summary.csv.
Usage: python extract_features.py [--workers N] [--carfac-only] <speaker>/<recording> ...   or   --list <file>
--carfac-only recomputes only the CARFAC features of audios already done (after a new theta), keeping the rest."""
import csv
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import stft

here = Path(__file__).resolve().parent
root = here.parent
OUT = here / 'results' / 'features'
FRAME_S = 0.010
TRAIN_BIN_S = 0.0005
N_BANDS = 64
BAND_RANGE_HZ = (50.0, 20000.0)
SILENCE_MARGIN_S = 0.10
THETAS = {'carfac_nas': json.load(open(here / 'carfac_theta.json'))['theta'],
          'carfac_fft': json.load(open(here / 'carfac_theta_fft.json'))['theta']}


def erb_band_edges(n, low, high):
    erb = lambda f: 21.4 * np.log10(1 + 0.00437 * f)
    inv = lambda e: (10**(e / 21.4) - 1) / 0.00437
    return inv(np.linspace(erb(low), erb(high), n + 1))


def reference_spectrogram(samples, fs, n_frames):
    hop = int(round(FRAME_S * fs))
    f, _, z = stft(samples, fs, window='hann', nperseg=1024, noverlap=1024 - hop, boundary='even', padded=True)
    power = np.abs(z)**2
    edges = erb_band_edges(N_BANDS, *BAND_RANGE_HZ)
    bands = np.stack([power[(f >= lo) & (f < hi)].sum(axis=0) for lo, hi in zip(edges[:-1], edges[1:])])
    bands = bands[:, :n_frames]
    if bands.shape[1] < n_frames:
        bands = np.pad(bands, ((0, 0), (0, n_frames - bands.shape[1])), mode='edge')
    return np.log10(bands + 1e-12).astype(np.float32), np.sqrt(edges[:-1] * edges[1:])


def word_masks(txt_path, n_frames):
    centres = (np.arange(n_frames) + 0.5) * FRAME_S
    speech = np.zeros(n_frames, bool)
    near = np.zeros(n_frames, bool)
    for line in open(txt_path, encoding='utf-8'):
        parts = line.rstrip('\n').split('\t')
        if len(parts) == 3:
            start, end = float(parts[0]), float(parts[1])
            speech |= (centres >= start) & (centres < end)
            near |= (centres >= start - SILENCE_MARGIN_S) & (centres < end + SILENCE_MARGIN_S)
    return speech, ~near


def binned(channels, t, n_channels, n_frames, duration):
    counts = np.zeros((n_channels, n_frames), np.int32)
    np.add.at(counts, (channels, np.minimum((t / FRAME_S).astype(np.int64), n_frames - 1)), 1)
    n_train = int(np.ceil(duration / TRAIN_BIN_S))
    train = np.bincount(np.minimum((t / TRAIN_BIN_S).astype(np.int64), n_train - 1), minlength=n_train).astype(np.int32)
    return counts, train


def process(key):
    import AERzip
    from carfac_events import carfac_bm, integrate_and_fire
    sys.path.insert(0, str(root / 'External' / 'event-based-audio-encoding'))
    from src.event_based_audio_encoding.audio_loader import AudioLoader
    from src.event_based_audio_encoding.converters.fft_based_converter import FFTBasedConverter

    speaker, name = key.split('/')
    wav_path = root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav'
    samples, fs = sf.read(wav_path, dtype='float64')
    duration = len(samples) / fs
    n_frames = int(np.ceil(duration / FRAME_S))
    data, row = {}, dict(recording=key, duration_s=duration)
    data['ref'], band_hz = reference_spectrogram(samples, fs, n_frames)
    data['speech'], data['silence'] = word_masks(wav_path.with_suffix('.txt'), n_frames)
    frame_rms = np.sqrt(np.mean(np.pad(samples, (0, n_frames * int(round(FRAME_S * fs)) - len(samples)))
                                .reshape(n_frames, -1)**2, axis=1))
    row['rms_speech'] = float(np.sqrt(np.mean(frame_rms[data['speech']]**2))) if data['speech'].any() else 0.0
    row['rms_silence'] = float(np.sqrt(np.mean(frame_rms[data['silence']]**2))) if data['silence'].any() else 0.0

    # FPGA cochlea
    addresses, timestamps = AERzip.loadCompressedFile(str(root / 'Aedat files' / speaker / f'{name}_spikes.aedat'))
    addresses = np.asarray(addresses, np.int64)
    t = (np.asarray(timestamps, np.int64) - np.min(timestamps)) / 1e8
    for ear, label in ((0, 'nas_L'), (1, 'nas_R')):
        sel = addresses // 128 == ear
        data[f'counts_{label}'], data[f'train_{label}'] = binned((addresses[sel] % 128) // 2, t[sel], 64, n_frames, duration)
        row[f'{label}_events'] = int(sel.sum())
        row[f'{label}_on'] = int((sel & (addresses % 2 == 0)).sum())

    # CARFAC
    start = time.time()
    bm, carfac_f = carfac_bm(samples, fs)
    t_bm = time.time() - start
    for label, theta in THETAS.items():
        start = time.time()
        a, idx = integrate_and_fire(bm, theta)
        row[f'{label}_s'] = t_bm + time.time() - start
        data[f'counts_{label}'], data[f'train_{label}'] = binned(a // 2, idx / fs, 100, n_frames, duration)
        row[f'{label}_events'] = len(a)
        row[f'{label}_on'] = int((a % 2 == 0).sum())
    del bm

    # Ed's FFT encoder, unchanged (his loader reads int16 samples)
    audio = AudioLoader.read_audio_file(str(wav_path))
    converter = FFTBasedConverter()
    start = time.time()
    ev = converter.encode(audio).events
    row['fft_s'] = time.time() - start
    data['counts_fft'], data['train_fft'] = binned(ev['x'], ev['t'] / audio.sample_rate, 128, n_frames, duration)
    row['fft_events'] = len(ev)
    row['fft_on'] = int((ev['p'] == 0).sum())
    del converter, ev

    np.savez_compressed(OUT / f'{speaker}_{name}.npz', band_hz=band_hz, carfac_f=carfac_f, **data)
    return row


def process_carfac(key):
    """Only the CARFAC part of process(), on an audio already done."""
    from carfac_events import carfac_bm, integrate_and_fire
    speaker, name = key.split('/')
    path = OUT / f'{speaker}_{name}.npz'
    with np.load(path) as d:
        data = {k: d[k] for k in d.files}
    samples, fs = sf.read(root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav', dtype='float64')
    duration = len(samples) / fs
    n_frames = len(data['speech'])
    row = {}
    start = time.time()
    bm, _ = carfac_bm(samples, fs)
    t_bm = time.time() - start
    for label, theta in THETAS.items():
        start = time.time()
        a, idx = integrate_and_fire(bm, theta)
        row[f'{label}_s'] = t_bm + time.time() - start
        data[f'counts_{label}'], data[f'train_{label}'] = binned(a // 2, idx / fs, 100, n_frames, duration)
        row[f'{label}_events'] = len(a)
        row[f'{label}_on'] = int((a % 2 == 0).sum())
    np.savez_compressed(path, **data)
    return key, row


def main_carfac(keys, workers):
    summary_path = OUT / 'summary.csv'
    rows = {r['recording']: r for r in csv.DictReader(open(summary_path))}
    print(f'{len(keys)} audios: CARFAC only, theta {THETAS}, {workers} worker(s)', flush=True)
    start = time.time()
    with ProcessPoolExecutor(workers) as ex:
        for i, (key, row) in enumerate(ex.map(process_carfac, keys), 1):
            rows[key].update({k: str(v) for k, v in row.items()})
            if i % 100 == 0 or i == len(keys):
                print(f'{i}/{len(keys)} ({time.time() - start:.0f} s)', flush=True)
                with open(summary_path, 'w', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=list(next(iter(rows.values()))))
                    writer.writeheader()
                    writer.writerows(rows.values())


def main(argv):
    workers = 1
    if argv[:1] == ['--workers']:
        workers, argv = int(argv[1]), argv[2:]
    if argv[:1] == ['--carfac-only']:
        argv = argv[1:]
        keys = [line.strip() for line in open(argv[1]) if line.strip()] if argv[:1] == ['--list'] else argv
        return main_carfac(keys, workers)
    keys = [line.strip() for line in open(argv[1]) if line.strip()] if argv[:1] == ['--list'] else argv
    OUT.mkdir(parents=True, exist_ok=True)
    done = {p.stem for p in OUT.glob('*.npz')}
    todo = [k for k in keys if k.replace('/', '_') not in done]
    print(f'{len(keys)} audios, {len(keys) - len(todo)} already done, {len(todo)} to do with {workers} worker(s)', flush=True)
    summary_path = OUT / 'summary.csv'
    rows = list(csv.DictReader(open(summary_path))) if summary_path.exists() else []
    start = time.time()
    with ProcessPoolExecutor(workers) as ex:
        for i, row in enumerate(ex.map(process, todo), 1):
            rows.append(row)
            if i % 25 == 0 or i == len(todo):
                print(f'{i}/{len(todo)} ({time.time() - start:.0f} s)', flush=True)
                with open(summary_path, 'w', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=list(rows[-1]))
                    writer.writeheader()
                    writer.writerows(rows)


if __name__ == '__main__':
    main(sys.argv[1:])
