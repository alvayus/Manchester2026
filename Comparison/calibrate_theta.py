"""Chooses one integrate-and-fire threshold theta for CARFAC (carfac_events.py) for the whole dataset: the one that gives
CARFAC the same events per second as one ear of the FPGA cochlea on the calibration audios (carfac_theta.json), or, with
--target-rate R, R events per second (e.g. the rate of the FFT encoder; saved in carfac_theta_<name>.json with --name).
Usage: python calibrate_theta.py [--target-rate R --name NAME] <speaker>/<recording> ..."""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
import AERzip

from carfac_events import carfac_bm, integrate_and_fire, LEAD_IN_S

here = Path(__file__).resolve().parent
root = here.parent
args = sys.argv[1:]
target_rate, out_name = None, 'carfac_theta.json'
if args[:1] == ['--target-rate']:
    target_rate, out_name, args = float(args[1]), f'carfac_theta_{args[3]}.json', args[4:]
keys = args
bms, nas_left, duration = [], 0, 0.0
for key in keys:
    speaker, name = key.split('/')
    samples, fs = sf.read(root / 'Dataset (Trim)' / speaker / f'{name}_trimmed.wav', dtype='float64')
    bms.append(carfac_bm(samples, fs)[0])
    addresses, _ = AERzip.loadCompressedFile(str(root / 'Aedat files' / speaker / f'{name}_spikes.aedat'))
    nas_left += int((np.asarray(addresses) < 128).sum())  # Ear 0 (addresses 0-127)
    duration += len(samples) / fs
target = nas_left / duration if target_rate is None else target_rate


def rate(theta):
    return sum(len(integrate_and_fire(bm, theta)[0]) for bm in bms) / duration


low, high = 1e-4, 10.0  # rate(low) > target > rate(high)
for _ in range(40):
    mid = np.sqrt(low * high)
    if rate(mid) > target:
        low = mid
    else:
        high = mid
theta = float(np.sqrt(low * high))
result = dict(theta=theta, carfac_events_per_s=rate(theta), target_events_per_s=target,
              target='one ear of the FPGA cochlea' if target_rate is None else 'given rate', audios=keys,
              duration_s=duration, signal='BM_hpf (signed)', lead_in_s=LEAD_IN_S)
json.dump(result, open(here / out_name, 'w'), indent=2)
print(result)
