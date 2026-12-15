"""Calibration of the two CARFAC thresholds on many audios (calibrate_theta.py keeps them in memory, fine for ~10 audios):
CARFAC runs once per audio and its events are counted for a grid of thetas around each current value; each theta is then
interpolated (log rate against log theta) to give the target rate on the whole list:
- carfac_theta.json: the rate of one FPGA ear, the left one (nas_L_events of results/features/summary.csv)
- carfac_theta_fft.json: the rate of Ed's FFT encoder (fft_events of the same file)
The previous files are kept as carfac_theta*_10audios.json.
Usage: python calibrate_theta_full.py [--workers N] <file with one key per line>"""
import csv
import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from numba import njit

here = Path(__file__).resolve().parent
root = here.parent
TARGETS = {'carfac_theta.json': 'nas_L_events', 'carfac_theta_fft.json': 'fft_events'}
GRID = np.geomspace(0.6, 3.0, 25)  # Factors applied to the current theta


@njit(cache=True)
def count_events(x, thetas):
    """Events of integrate_and_fire (carfac_events.py) for each theta, without storing them."""
    n_sec, n_t = x.shape
    counts = np.zeros(len(thetas), np.int64)
    for k in range(len(thetas)):
        theta = thetas[k]
        for s in range(n_sec):
            acc = 0.0
            for t in range(n_t):
                acc += x[s, t]
                while acc >= theta or acc <= -theta:
                    acc += -theta if acc >= theta else theta
                    counts[k] += 1
    return counts


def process(args):
    key, thetas = args
    from carfac_events import carfac_bm
    speaker, name = key.split('/')
    samples, fs = sf.read(root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav', dtype='float64')
    bm = np.ascontiguousarray(carfac_bm(samples, fs)[0])
    return count_events(bm, thetas)


def main(argv):
    workers = 1
    if argv[:1] == ['--workers']:
        workers, argv = int(argv[1]), argv[2:]
    keys = [line.strip() for line in open(argv[0]) if line.strip()]
    summary = {r['recording']: r for r in csv.DictReader(open(here / 'results' / 'features' / 'summary.csv'))}
    duration = sum(float(summary[k]['duration_s']) for k in keys)
    current = {name: json.load(open(here / name))['theta'] for name in TARGETS}
    thetas = np.concatenate([current[name] * GRID for name in TARGETS])
    totals = np.zeros(len(thetas), np.int64)
    with ProcessPoolExecutor(workers) as ex:
        for i, counts in enumerate(ex.map(process, [(k, thetas) for k in keys], chunksize=4), 1):
            totals += counts
            if i % 100 == 0 or i == len(keys):
                print(f'{i}/{len(keys)}', flush=True)
    rates = totals / duration
    for j, (name, column) in enumerate(TARGETS.items()):
        target = sum(int(summary[k][column]) for k in keys) / duration
        th, r = thetas[j * len(GRID):(j + 1) * len(GRID)], rates[j * len(GRID):(j + 1) * len(GRID)]
        if not r.min() <= target <= r.max():
            raise SystemExit(f'{name}: target {target:.0f} ev/s outside the grid ({r.min():.0f}-{r.max():.0f})')
        theta = float(np.exp(np.interp(np.log(target), np.log(r[::-1]), np.log(th[::-1]))))
        old = here / name.replace('.json', '_10audios.json')
        if not old.exists():
            shutil.copy(here / name, old)
        result = dict(theta=theta, target_events_per_s=target, target=column.replace('_events', ''),
                      audios=argv[0], n_audios=len(keys), duration_s=duration, signal='BM_hpf (signed)',
                      grid_theta=[float(v) for v in th], grid_events_per_s=[float(v) for v in r])
        json.dump(result, open(here / name, 'w'), indent=1)
        print(name, 'theta', current[name], '->', theta, f'(target {target:.0f} ev/s)', flush=True)


if __name__ == '__main__':
    main(sys.argv[1:])
