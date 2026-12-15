"""Comparison of the data quality of the three representations (no classification): reads the features of
extract_features.py and writes figures and results/quality/summary.json.

A. Activity and cost: events per second in speech and in silence, ON fraction, computation time
B. Speech/silence contrast: 10 log10(rate in speech / rate in silence) per audio
C. Level dependence: slope of log10(rate in speech) against log10(RMS of the speech)
D. Frequency map: best frequency of each channel, from the correlation of its counts with the audio spectrum over the
   speech frames, with the overall loudness removed from both (per-frame mean across channels / bands)
E. Spectral fidelity: ridge decoder of the audio log spectrogram (64 ERB bands) from log(1 + counts) with +-2 frames of
   context, leaving one speaker out (alpha chosen inside the training speakers); R2 per band
F. Pitch: share of voiced 40 ms windows where the autocorrelation of the events (all channels, 0.5 ms bins) peaks at the
   F0 of the audio
G. Hardware variability: agreement between the two ears of the FPGA cochlea (same signal in both)
Usage: python analyse_quality.py [list of keys, default subset_122x9.txt]"""
import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import soundfile as sf

here = Path(__file__).resolve().parent
root = here.parent
FEAT = here / 'results' / 'features'
OUT = here / 'results' / 'quality'
METHODS = ['nas_L', 'carfac_nas', 'carfac_fft', 'fft']
NAMES = {'nas_L': 'FPGA cochlea (NAS)', 'nas_R': 'FPGA cochlea, right ear', 'carfac_nas': 'CARFAC (theta: FPGA rate)',
         'carfac_fft': 'CARFAC (theta: FFT rate)', 'fft': 'FFT encoder (Ed)'}
COLORS = {'nas_L': '#1f77b4', 'carfac_nas': '#d62728', 'carfac_fft': '#ff9896', 'fft': '#2ca02c'}
FRAME_S, TRAIN_BIN_S = 0.010, 0.0005
CONTEXT = 2


def reference_spectrogram(samples, fs, n_frames, n_bands=64, low=50.0, high=20000.0):
    """Log power of the audio in ERB-spaced bands (10 ms frames). A band narrower than the STFT bin spacing takes the
    bin nearest to its centre (the extraction left those bands empty)."""
    from scipy.signal import stft
    from extract_features import erb_band_edges
    hop = int(round(FRAME_S * fs))
    f, _, z = stft(samples, fs, window='hann', nperseg=1024, noverlap=1024 - hop, boundary='even', padded=True)
    power = np.abs(z)**2
    edges = erb_band_edges(n_bands, low, high)
    centres = np.sqrt(edges[:-1] * edges[1:])
    bands = []
    for lo, hi, c in zip(edges[:-1], edges[1:], centres):
        sel = (f >= lo) & (f < hi)
        bands.append(power[sel].sum(axis=0) if sel.any() else power[np.argmin(np.abs(f - c))])
    bands = np.stack(bands)[:, :n_frames]
    if bands.shape[1] < n_frames:
        bands = np.pad(bands, ((0, 0), (0, n_frames - bands.shape[1])), mode='edge')
    return np.log10(bands + 1e-12), centres


def load(keys):
    data = {}
    for key in keys:
        d = np.load(FEAT / f"{key.replace('/', '_')}.npz")
        data[key] = {k: d[k] for k in d.files}
        speaker, name = key.split('/')
        samples, fs = sf.read(root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav', dtype='float64')
        data[key]['ref'], data[key]['band_hz'] = reference_spectrogram(samples, fs, len(d['speech']))
    return data


def channel_freqs(sample):
    """Nominal frequency of each channel: FPGA, geometric mean of the designed cutoffs of the two low-pass filters whose
    difference is the channel (CFBank_64_20_22000.vhd); CARFAC, Greenwood f; FFT, bin centre."""
    cut = np.loadtxt(here / 'nas_cutoffs_hz.txt')
    return {'nas_L': np.sqrt(cut[:-1] * cut[1:]), 'carfac_nas': sample['carfac_f'], 'carfac_fft': sample['carfac_f'],
            'fft': np.arange(128) * 44100 / 256}


def rates(data, summary):
    out = {m: dict(speech=[], silence=[], contrast_db=[], level_x=[], level_y=[]) for m in METHODS + ['nas_R']}
    for key, d in data.items():
        for m in out:
            c = d[f'counts_{m}'].sum(axis=0)
            sp, si = d['speech'], d['silence']
            r_sp = c[sp].mean() / FRAME_S if sp.any() else np.nan
            r_si = c[si].mean() / FRAME_S if si.any() else np.nan
            out[m]['speech'].append(r_sp)
            out[m]['silence'].append(r_si)
            if si.sum() >= 10:  # At least 100 ms of silence; a floor of one event in the whole silence
                floor = 1 / (si.sum() * FRAME_S)
                out[m]['contrast_db'].append(10 * np.log10(r_sp / max(r_si, floor)))
            out[m]['level_x'].append(np.log10(float(summary[key]['rms_speech'])))
            out[m]['level_y'].append(np.log10(max(r_sp, 1)))
    return {m: {k: np.array(v) for k, v in o.items()} for m, o in out.items()}


def best_frequencies(data, method):
    """Best frequency (Hz) and tuning width (octaves where the correlation is over half its peak) of each channel."""
    X, Y, lx, ly = [], [], [], []
    for d in data.values():
        sp = d['speech']
        X.append(np.log1p(d[f'counts_{method}'][:, sp].astype(np.float64)))
        Y.append(d['ref'][:, sp])
        lx.append(np.log1p(d[f'counts_{method}'][:, sp].sum(axis=0).astype(np.float64)))  # Overall activity
        ly.append(np.log10(np.sum(10**d['ref'][:, sp], axis=0)))  # Overall audio power
    X, Y = np.hstack(X), np.hstack(Y)

    def residual(M, level):
        # Loudness removed: each row minus its linear regression on the overall level of the frame
        level = np.vstack([np.hstack(level), np.ones(M.shape[1])]).T
        coef, *_ = np.linalg.lstsq(level, M.T, rcond=None)
        R = M - (level @ coef).T
        return (R - R.mean(axis=1, keepdims=True)) / (R.std(axis=1, keepdims=True) + 1e-12)

    X, Y = residual(X, lx), residual(Y, ly)
    corr = X @ Y.T / X.shape[1]  # channels x bands
    band_hz = next(iter(data.values()))['band_hz']
    bf = np.where(corr.max(axis=1) >= 0.2, band_hz[np.argmax(corr, axis=1)], np.nan)  # Unestimated if weak
    widths = []
    for row in corr:
        above = np.where(row >= 0.5 * row.max())[0]
        widths.append(np.log2(band_hz[above.max()] / band_hz[above.min()]) if row.max() > 0 else np.nan)
    return bf, np.array(widths), corr


def stack_context(x):
    n = x.shape[1]
    idx = np.clip(np.arange(n)[None, :] + np.arange(-CONTEXT, CONTEXT + 1)[:, None], 0, n - 1)
    return x[:, idx].transpose(2, 1, 0).reshape(n, -1)  # frames x (context * channels)


def decode(data, method, alphas=10.0**np.arange(-2, 6)):
    speakers = sorted({k.split('/')[0] for k in data}, key=int)
    feats = {k: stack_context(np.log1p(d[f'counts_{method}'].astype(np.float64))) for k, d in data.items()}
    targets = {k: d['ref'].T.astype(np.float64) for k, d in data.items()}

    def fit(keys):
        X = np.vstack([feats[k] for k in keys])
        Y = np.vstack([targets[k] for k in keys])
        mx, sx, my = X.mean(0), X.std(0) + 1e-9, Y.mean(0)
        U, s, Vt = np.linalg.svd((X - mx) / sx, full_matrices=False)
        UtY = U.T @ (Y - my)
        return mx, sx, my, s, Vt, UtY

    def predict(model, alpha, keys):
        mx, sx, my, s, Vt, UtY = model
        W = Vt.T @ ((s / (s**2 + alpha))[:, None] * UtY)
        X = np.vstack([feats[k] for k in keys])
        return (X - mx) / sx @ W + my

    sse = np.zeros(64)
    sst = np.zeros(64)
    chosen = []
    for test in speakers:
        train = [s for s in speakers if s != test]
        inner_a, inner_b = train[::2], train[1::2]
        model = fit([k for k in data if k.split('/')[0] in inner_a])
        val_keys = [k for k in data if k.split('/')[0] in inner_b]
        Yv = np.vstack([targets[k] for k in val_keys])
        alpha = min(alphas, key=lambda a: ((predict(model, a, val_keys) - Yv)**2).sum())
        chosen.append(float(alpha))
        model = fit([k for k in data if k.split('/')[0] in train])
        test_keys = [k for k in data if k.split('/')[0] == test]
        Yt = np.vstack([targets[k] for k in test_keys])
        sse += ((predict(model, alpha, test_keys) - Yt)**2).sum(0)
        sst += ((Yt - Yt.mean(0))**2).sum(0)
    return 1 - sse / sst, chosen


def pitch_agreement(data, methods, win_s=0.040, fmin=70.0, fmax=400.0, voicing=0.5, tol=0.06):
    """Share of voiced speech windows where the event train shows the F0 of the audio."""
    hits = {m: 0 for m in methods}
    n_voiced = 0
    for key, d in data.items():
        speaker, name = key.split('/')
        samples, fs = sf.read(root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav', dtype='float64')
        w = int(win_s * fs)
        lag_lo, lag_hi = int(fs / fmax), int(fs / fmin)
        wb = int(win_s / TRAIN_BIN_S)
        blo, bhi = int(1 / fmax / TRAIN_BIN_S), int(np.ceil(1 / fmin / TRAIN_BIN_S))
        for frame in np.where(d['speech'])[0][::2]:  # Every other speech frame (windows overlap by 75%)
            start = int(frame * FRAME_S * fs)
            seg = samples[start:start + w]
            if len(seg) < w:
                continue
            seg = seg - seg.mean()
            ac = np.correlate(seg, seg, 'full')[w - 1:]
            if ac[0] <= 0:
                continue
            ac = ac / ac[0]
            lag = lag_lo + int(np.argmax(ac[lag_lo:lag_hi]))
            if ac[lag] < voicing:
                continue
            period = lag / fs
            n_voiced += 1
            b0 = int(frame * FRAME_S / TRAIN_BIN_S)
            for m in methods:
                tr = d[f'train_{m}'][b0:b0 + wb].astype(np.float64)
                if len(tr) < wb or tr.sum() == 0:
                    continue
                tr = tr - tr.mean()
                act = np.correlate(tr, tr, 'full')[wb - 1:]
                if act[0] <= 0:
                    continue
                peak = blo + int(np.argmax(act[blo:bhi]))
                if abs(peak * TRAIN_BIN_S - period) <= max(tol * period, TRAIN_BIN_S):
                    hits[m] += 1
    return {m: hits[m] / max(n_voiced, 1) for m in methods}, n_voiced


def ear_agreement(data):
    corr, ratio = [], []
    for d in data.values():
        sp = d['speech']
        a = np.log1p(d['counts_nas_L'][:, sp].ravel().astype(np.float64))
        b = np.log1p(d['counts_nas_R'][:, sp].ravel().astype(np.float64))
        if a.std() > 0 and b.std() > 0:
            corr.append(np.corrcoef(a, b)[0, 1])
        ratio.append(d['counts_nas_R'].sum() / max(d['counts_nas_L'].sum(), 1))
    return np.array(corr), np.array(ratio)


def main(list_path):
    keys = [line.strip() for line in open(list_path) if line.strip()]
    keys = [k for k in keys if (FEAT / f"{k.replace('/', '_')}.npz").exists()]
    OUT.mkdir(parents=True, exist_ok=True)
    summary = {r['recording']: r for r in csv.DictReader(open(FEAT / 'summary.csv'))}
    data = load(keys)
    sample = next(iter(data.values()))
    total_s = sum(float(summary[k]['duration_s']) for k in keys)
    result = dict(audios=len(keys), speakers=len({k.split('/')[0] for k in keys}), duration_s=total_s, methods={})

    # A, B, C
    r = rates(data, summary)
    for m in METHODS + ['nas_R']:
        x, y = r[m]['level_x'], r[m]['level_y']
        slope, intercept = np.polyfit(x, y, 1)
        events = sum(int(summary[k][f'{m}_events']) for k in keys)
        on = sum(int(summary[k][f'{m}_on']) for k in keys)
        res = dict(events_per_s=events / total_s, on_fraction=on / events,
                   speech_rate_median=float(np.nanmedian(r[m]['speech'])),
                   silence_rate_median=float(np.nanmedian(r[m]['silence'])),
                   contrast_db_median=float(np.median(r[m]['contrast_db'])),
                   contrast_db_iqr=[float(v) for v in np.percentile(r[m]['contrast_db'], [25, 75])],
                   level_slope=float(slope), level_r=float(np.corrcoef(x, y)[0, 1]))
        if m in ('carfac_nas', 'carfac_fft', 'fft'):
            res['compute_s_per_audio_s'] = sum(float(summary[k][f'{m}_s']) for k in keys) / total_s
        result['methods'][m] = res
        print(m, {k: v for k, v in res.items()}, flush=True)

    fig, axes = plt.subplots(1, 3, figsize=(15, 4.5), layout='constrained')
    for i, m in enumerate(METHODS):
        axes[0].boxplot([r[m]['speech'], r[m]['silence']], positions=[i * 3, i * 3 + 1], widths=0.8, patch_artist=True,
                        boxprops=dict(facecolor=COLORS[m]), showfliers=False)
    axes[0].set(yscale='log', ylabel='Events / s', xticks=[i * 3 + 0.5 for i in range(len(METHODS))],
                xticklabels=[NAMES[m].replace(' (', '\n(') for m in METHODS], title='Event rate: speech (left) / silence (right)')
    axes[1].boxplot([r[m]['contrast_db'] for m in METHODS], patch_artist=True, showfliers=False)
    for patch, m in zip(axes[1].patches, METHODS):
        patch.set_facecolor(COLORS[m])
    axes[1].set(xticks=range(1, len(METHODS) + 1), xticklabels=[NAMES[m].replace(' (', '\n(') for m in METHODS],
                ylabel='dB', title='Speech / silence contrast (event rate)')
    for m in METHODS:
        x, y = r[m]['level_x'], r[m]['level_y']
        axes[2].scatter(10**x, 10**y, s=4, alpha=0.3, color=COLORS[m])
        xs = np.linspace(x.min(), x.max(), 10)
        slope, intercept = np.polyfit(x, y, 1)
        axes[2].plot(10**xs, 10**(slope * xs + intercept), color=COLORS[m], label=f'{NAMES[m]}: slope {slope:.2f}')
    axes[2].set(xscale='log', yscale='log', xlabel='RMS of the speech', ylabel='Events / s in speech',
                title='Level dependence')
    axes[2].legend(fontsize=8)
    fig.savefig(OUT / 'A_B_C_rates_contrast_level.png', dpi=110)
    plt.close(fig)

    # D
    nominal = channel_freqs(sample)
    fig, axes = plt.subplots(1, 4, figsize=(17, 4.2), layout='constrained')
    for ax, m in zip(axes, METHODS):
        bf, width, corr = best_frequencies(data, m)
        result['methods'][m]['best_frequency_hz'] = [float(v) for v in bf]
        result['methods'][m]['tuning_width_oct_median'] = float(np.nanmedian(width))
        ax.imshow(corr, aspect='auto', origin='upper', cmap='RdBu_r', vmin=-0.6, vmax=0.6,
                  extent=[0, corr.shape[1], corr.shape[0] - 0.5, -0.5])
        band_hz = sample['band_hz']
        ticks = [100, 300, 1000, 3000, 10000]
        ax.set_xticks([np.argmin(np.abs(band_hz - t)) for t in ticks], [str(t) for t in ticks])
        ok_bf = ~np.isnan(bf)
        ax.plot([np.argmin(np.abs(band_hz - f)) for f in bf[ok_bf]], np.arange(len(bf))[ok_bf], 'k.', ms=3,
                label='best frequency')
        if m in nominal:
            nom = nominal[m]
            ok = (nom >= band_hz[0]) & (nom <= band_hz[-1])
            ax.plot([np.argmin(np.abs(band_hz - f)) for f in nom[ok]], np.arange(len(nom))[ok], 'g-', lw=1,
                    label='nominal frequency')
        ax.set(title=f'{NAMES[m]}\nmedian width {np.nanmedian(width):.2f} oct', xlabel='Audio band (Hz)',
               ylabel='Channel')
        ax.legend(fontsize=7, loc='lower left')
    fig.savefig(OUT / 'D_frequency_map.png', dpi=110)
    plt.close(fig)
    for m in METHODS:
        bf = result['methods'][m]['best_frequency_hz']
        nom = nominal[m]
        bf = np.array(bf)
        ok = ~np.isnan(bf) & (nom >= 100) & (nom <= 8000)
        err = np.abs(np.log2(bf[ok] / nom[ok]))
        result['methods'][m]['best_vs_nominal_oct_median'] = float(np.median(err)) if ok.any() else None
        result['methods'][m]['channels_estimated'] = int((~np.isnan(bf)).sum())
        print(m, 'channels with a best frequency:', int((~np.isnan(bf)).sum()), 'of', len(bf),
              '| median |log2(best / nominal)| (100 Hz - 8 kHz):', round(float(np.median(err)), 2) if ok.any() else None,
              flush=True)

    # E
    fig, ax = plt.subplots(figsize=(8, 4.5), layout='constrained')
    band_hz = sample['band_hz']
    for m in METHODS:
        r2, alphas = decode(data, m)
        result['methods'][m]['decoding_r2_mean'] = float(r2.mean())
        regions = {'<0.5 kHz': band_hz < 500, '0.5-2 kHz': (band_hz >= 500) & (band_hz < 2000),
                   '2-8 kHz': (band_hz >= 2000) & (band_hz < 8000), '>8 kHz': band_hz >= 8000}
        result['methods'][m]['decoding_r2_by_region'] = {k: float(r2[v].mean()) for k, v in regions.items()}
        result['methods'][m]['decoding_alphas'] = alphas
        ax.semilogx(band_hz, r2, color=COLORS[m], label=f'{NAMES[m]}: mean {r2.mean():.2f}')
        print(m, 'decoding R2', round(float(r2.mean()), 3), result['methods'][m]['decoding_r2_by_region'], flush=True)
    ax.set(xlabel='Audio band (Hz)', ylabel='R2 (held-out speaker)', ylim=(0, 1),
           title='Spectral fidelity: linear decoding of the audio spectrogram')
    ax.legend(fontsize=8)
    fig.savefig(OUT / 'E_spectral_fidelity.png', dpi=110)
    plt.close(fig)

    # F
    pitch, n_voiced = pitch_agreement(data, METHODS)
    for m in METHODS:
        result['methods'][m]['pitch_agreement'] = pitch[m]
    result['voiced_windows'] = n_voiced
    print('pitch agreement', pitch, 'voiced windows', n_voiced, flush=True)

    # G
    corr, ratio = ear_agreement(data)
    result['fpga_ears'] = dict(corr_median=float(np.median(corr)), corr_iqr=[float(v) for v in np.percentile(corr, [25, 75])],
                               right_left_ratio_median=float(np.median(ratio)))
    print('FPGA ears', result['fpga_ears'], flush=True)
    json.dump(result, open(OUT / 'summary.json', 'w'), indent=1)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else here / 'subset_122x9.txt')
