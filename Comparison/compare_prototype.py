"""Prototype of the comparison on a few trimmed audios: the FPGA cochlea (NAS, .aedat captured from the board), CARFAC
(André van Schaik's CARFACAGC.ipynb, carfac_agc.py) and Ed's FFT-based event encoder (event-based-audio-encoding, run
unchanged). For each audio: one figure with the three representations on the same time axis, and their numbers.
Usage: python compare_prototype.py <speaker>/<recording> ...   (e.g. 1/r_0 2/r_1)"""
import csv
import json
import sys
import time
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import soundfile as sf
import AERzip

from carfac_events import carfac_events

here = Path(__file__).resolve().parent
root = here.parent
sys.path.insert(0, str(root / 'External' / 'event-based-audio-encoding'))  # Ed's repository, imported as he does
from src.event_based_audio_encoding.audio_loader import AudioLoader  # noqa: E402
from src.event_based_audio_encoding.converters.fft_based_converter import FFTBasedConverter  # noqa: E402

BIN_S = 0.010  # Time bins of the figures (10 ms)
NAS_CHANNELS = 64  # Address = ear * 128 + channel * 2 + polarity; channel 0 = highest frequency (checked with a sweep)
TS_PER_SECOND = 1e8


def nas_sonogram(aedat_path, duration_s):
    addresses, timestamps = AERzip.loadCompressedFile(str(aedat_path))
    addresses = np.asarray(addresses, np.int64)
    t = (np.asarray(timestamps, np.int64) - np.min(timestamps)) / TS_PER_SECOND
    ear, channel = addresses // 128, (addresses % 128) // 2
    n_bins = int(np.ceil(duration_s / BIN_S))
    left = ear == 0
    sonogram = np.zeros((NAS_CHANNELS, n_bins))
    np.add.at(sonogram, (channel[left], np.minimum((t[left] / BIN_S).astype(int), n_bins - 1)), 1)
    return sonogram, dict(nas_events=len(addresses), nas_events_left=int(left.sum()))


CARFAC_THETA = json.load(open(here / 'carfac_theta.json'))['theta']  # calibrate_theta.py


def carfac_sonogram(samples, fs, duration_s):
    start = time.time()
    addresses, t, f = carfac_events(samples, fs, CARFAC_THETA)
    elapsed = time.time() - start
    n_bins = int(np.ceil(duration_s / BIN_S))
    sonogram = np.zeros((len(f), n_bins))
    np.add.at(sonogram, (addresses // 2, np.minimum((t / BIN_S).astype(int), n_bins - 1)), 1)
    return sonogram, f, dict(carfac_events=len(addresses), carfac_on=int((addresses % 2 == 0).sum()), carfac_s=elapsed)


def fft_events(wav_path):
    audio = AudioLoader.read_audio_file(str(wav_path))  # Ed's loader (scipy: int16 samples)
    converter = FFTBasedConverter()
    start = time.time()
    events = converter.encode(audio)
    elapsed = time.time() - start
    ev = events.events
    t = ev['t'] * events.time_resolution
    n_bins = int(np.ceil(len(audio.samples) / audio.sample_rate / BIN_S))
    n_freq = converter.fft_data_input.spectrogram.shape[0]
    histogram = np.zeros((n_freq, n_bins))
    np.add.at(histogram, (ev['x'], np.minimum((t / BIN_S).astype(int), n_bins - 1)), 1)
    # Ed's STFT keeps fs = 48000 when the audio has another rate, but the spectrum is computed on the samples: bin k is
    # k * fs_audio / 256 Hz
    bin_hz = np.arange(n_freq) * audio.sample_rate / 256
    return histogram, bin_hz, dict(fft_events=len(ev), fft_on=int((ev['p'] == 0).sum()), fft_s=elapsed)


def main(keys):
    out_dir = here / 'results' / 'prototype'
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for key in keys:
        speaker, name = key.split('/')
        wav_path = root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav'
        samples, fs = sf.read(wav_path, dtype='float64')
        duration = len(samples) / fs
        nas, nas_info = nas_sonogram(root / 'Aedat files' / speaker / f'{name}_spikes.aedat', duration)
        carfac, carfac_f, carfac_info = carfac_sonogram(samples, fs, duration)
        fft_hist, fft_f, fft_info = fft_events(wav_path)
        label = open(wav_path.with_suffix('.txt'), encoding='utf-8').read()
        sentence = next((line.split(': ', 1)[1] for line in label.splitlines() if line.startswith('Transcription: ')), '')

        fig, axes = plt.subplots(4, 1, figsize=(11, 11), sharex=True, layout='constrained',
                                 gridspec_kw=dict(height_ratios=[1, 2, 2, 2]))
        axes[0].plot(np.arange(len(samples)) / fs, samples, lw=0.4, color='k')
        axes[0].set(ylabel='Audio', xlim=(0, duration), title=f'{key}: "{sentence}"')
        # Channel and section 0 are the highest frequency: drawn at the top (row 0 at the top)
        panels = [(nas, 'FPGA cochlea (NAS), left ear\nchannel (0 = highest f)', 'Events / 10 ms'),
                  (carfac, f'CARFAC (van Schaik), integrate-and-fire on BM\nsection (0 = {carfac_f[0]/1000:.1f} kHz, 99 = {carfac_f[-1]:.0f} Hz)',
                   'Events / 10 ms')]
        for ax, (image, ylabel, cbar) in zip(axes[1:3], panels):
            im = ax.imshow(image, aspect='auto', origin='upper', extent=[0, duration, image.shape[0] - 0.5, -0.5],
                           cmap='magma', interpolation='nearest', vmin=None if image.min() < 0 else 0,
                           vmax=np.percentile(image, 99.5))
            ax.set_ylabel(ylabel)
            fig.colorbar(im, ax=ax, pad=0.01, label=cbar)
        im = axes[3].imshow(np.log1p(fft_hist), aspect='auto', origin='lower', extent=[0, duration, fft_f[0], fft_f[-1]],
                            cmap='magma', interpolation='nearest')
        axes[3].set_ylabel('FFT encoder (Ed)\nfrequency (Hz)')
        fig.colorbar(im, ax=axes[3], pad=0.01, label='log(1 + events / 10 ms)')
        axes[3].set_xlabel('Time (s)')
        fig.savefig(out_dir / f'{speaker}_{name}.png', dpi=100)
        plt.close(fig)

        row = dict(recording=key, duration_s=round(duration, 3), rms=round(float(np.sqrt(np.mean(samples**2))), 4),
                   peak=round(float(np.max(np.abs(samples))), 4), **nas_info, **carfac_info, **fft_info)
        row['nas_ev_per_s'] = round(row['nas_events'] / duration)
        row['fft_ev_per_s'] = round(row['fft_events'] / duration)
        row['nas_left_ev_per_s'] = round(row['nas_events_left'] / duration)
        row['carfac_ev_per_s'] = round(row['carfac_events'] / duration)
        rows.append(row)
        print(row, flush=True)
    with open(out_dir / 'summary.csv', 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    main(sys.argv[1:])
