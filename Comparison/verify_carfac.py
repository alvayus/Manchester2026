"""Checks carfac_agc.py against André van Schaik's CARFACAGC.ipynb: the notebook's cells 4, 6, 8 and 10 run unchanged
(its 2 s, 700 Hz tone at 48 kHz) and every output is compared with the numba version. Then the frequency responses are
measured as in cell 12 (log sine sweep with b frozen) and plotted, as in the notebook's figure 1.
Usage: python verify_carfac.py [path of CARFACAGC.ipynb]"""
import json
import sys
import time
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import numpy as np
import matplotlib.pyplot as plt
from scipy import signal

from carfac_agc import run_carfac

here = Path(__file__).resolve().parent
nb_path = Path(sys.argv[1]) if len(sys.argv) > 1 else here.parent / 'External' / 'CARFAC_vschaik' / 'CARFACAGC.ipynb'
cells = json.load(open(nb_path, encoding='utf-8'))['cells']
ns = {}
start = time.time()
for i in (4, 6, 8, 10):
    source = ''.join(line for line in cells[i]['source'] if not line.lstrip().startswith('%'))  # %matplotlib magic
    exec(compile(source, f'CARFACAGC cell {i}', 'exec'), ns)
t_notebook = time.time() - start

start = time.time()
out = run_carfac(ns['stimulus'], ns['fs'])
t_numba_first = time.time() - start
start = time.time()
out = run_carfac(ns['stimulus'], ns['fs'])
t_numba = time.time() - start

print(f"Notebook: {t_notebook:.1f} s; numba: {t_numba:.2f} s ({t_numba_first:.1f} s with the compilation) "
      f"for {ns['dur']} s of audio at {ns['fs']:.0f} Hz")
ok = True
for name, ref in (('BM', ns['BM']), ('BM_hpf', ns['BM_hpf']), ('IHC', ns['IHC']), ('AGC', ns['AGC']), ('b', ns['b'])):
    diff = float(np.max(np.abs(out[name] - ref)))
    scale = float(np.max(np.abs(ref)))
    good = diff <= 1e-9 * max(scale, 1e-12)
    ok &= good
    print(f"  {name:7s} max |numba - notebook| = {diff:.3e} (max |notebook| = {scale:.3e}) {'OK' if good else 'DIFFERENT'}")
print('SAME AS THE NOTEBOOK' if ok else 'NOT THE SAME AS THE NOTEBOOK')

# Frequency responses (cell 12): log sine sweep from 10 Hz to fs/2 with b frozen at the end of the tone
fs, npoints, t1 = ns['fs'], ns['npoints'], ns['t1']
sweep = signal.chirp(t1, 10, t1[-1], fs / 2, method='logarithmic', phi=-90)
bm = run_carfac(sweep, fs, b_fixed=out['b'])['BM']
FL = int(np.ceil(np.log2(npoints)))
H = np.fft.fft(bm, 2**FL, axis=1) / np.fft.fft(sweep, 2**FL)
freq = np.linspace(0, fs / 2, 2**FL // 2)
fig, ax = plt.subplots(figsize=(10, 4))
ax.semilogx(freq, 20 * np.log10(np.abs(H[:, :2**FL // 2].T) + 1e-10))
ax.set(title='BM gain (in dB), b frozen after the 700 Hz tone (as in CARFACAGC.ipynb, figure 1)', xlabel='f (in Hz)',
       ylim=(-100, 60))
fig.tight_layout()
fig.savefig(here / 'results' / 'carfac_bm_gain.png', dpi=110)
peak = freq[np.argmax(np.abs(H[:, :2**FL // 2]), axis=1)]
print('Peak frequency of sections 0, 25, 50, 75, 99:', np.round(peak[[0, 25, 50, 75, 99]]).astype(int),
      '| Greenwood f:', np.round(out['f'][[0, 25, 50, 75, 99]]).astype(int))
