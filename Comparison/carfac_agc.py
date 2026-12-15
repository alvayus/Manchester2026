"""CARFAC with AGC from André van Schaik's notebook CARFACAGC.ipynb (https://github.com/vschaik/CARFAC, commit 914d2d1),
compiled with numba.

The parameters (cell 4), the AGC coefficients (cell 6), the initial state (cell 8) and the simulation loop (cell 10) are
copied without changes, including the notebook's indexing (the stimulus in BM[-1], t - 1 = -1 at t = 0). The only
differences are:
- fs is an argument instead of 48000 (every coefficient is computed from fs in the notebook too)
- the loop runs in numba: np.roll is written as explicit shifts, and b is an array from the start (1.0 in every section,
  the notebook's scalar b = 1.0)
- b_fixed: optional, runs the loop of cell 12 instead (b frozen, no AGC), used to measure the frequency responses
verify_carfac.py checks that the result is the same as running the notebook's own cells.
"""
import numpy as np
from numba import njit


def carfac_params(fs):
    """Cells 4 and 6 of CARFACAGC.ipynb (the stimulus excluded)."""
    nsec = 100                              # number of sections in the cochlea between
    xlow = 0.1                              # lowest frequency position along the cochlea and
    xhigh = 0.9                             # highest frequency position along the cochlea
    x = np.linspace(xhigh, xlow, nsec)      # position along the cochlea 1 = base, 0 = apex
    f = 165.4 * (10**(2.1 * x) - 1)         # Greenwood for humans
    a0 = np.cos(2 * np.pi * f / fs)         # a0 and c0 control the poles and zeros
    c0 = np.sin(2 * np.pi * f / fs)
    damping = 0.2                           # damping factor
    r1 = 1 - damping * 2 * np.pi * f / fs   # pole & zero radius minimum (set point)
    h = c0                                  # p285 h = c0 puts the zeros 1/2 octave above poles
    scale = 0.1                             # p297 NLF parameter
    offset = 0.04                           # p297 NLF parameter
    d_rz = 0.7 * (1 - r1)                   # p294 relative undamping
    f_hpf = 20                              # p313 20Hz corner for the BM HPF
    c_hpf = 1 / (1 + (2 * np.pi * f_hpf / fs))  # corresponding IIR coefficient
    c = 20
    tau_res = 10e-3                         # p314 transmitter creation time constant
    a_res = 1 / (fs * tau_res)              # p314 corresponding IIR coefficient
    tau_IHC = 80e-6                         # p314 ~8kHz LPF for IHC output
    c_IHC = 1 / (fs * tau_IHC)              # p314 corresponding IIR coefficient
    # AGC loop parameters (cell 6)
    tau_AGC = .002 * 4**np.arange(4)        # p316
    c_AGC = 8 * 2**np.arange(4) / (fs * tau_AGC)
    shiftr_AGC = c_AGC * 0.65 * np.sqrt(2)**np.arange(4)
    spread_sq_AGC = c_AGC * (1.65**2 + 1) * 2**np.arange(4)
    c_L = (spread_sq_AGC + shiftr_AGC**2 - shiftr_AGC) / 2
    c_R = (spread_sq_AGC + shiftr_AGC**2 + shiftr_AGC) / 2
    c_I = 1 - c_L - c_R
    return dict(nsec=nsec, f=f, a0=a0, c0=c0, r1=r1, h=h, scale=scale, offset=offset, d_rz=d_rz, c_hpf=c_hpf, c=float(c),
                a_res=a_res, c_IHC=c_IHC, c_AGC=c_AGC, c_L=c_L, c_R=c_R, c_I=c_I)


@njit(cache=True)
def _smooth(x, cl, ci, cr):
    # c_L * roll(x, 1) + c_I * x + c_R * roll(x, -1)
    n = x.size
    y = np.empty(n)
    for i in range(n):
        y[i] = cl * x[i - 1] + ci * x[i] + cr * x[(i + 1) % n]
    return y


@njit(cache=True)
def _run(stimulus, a0, c0, r1, h, scale, offset, d_rz, c_hpf, c, a_res, c_IHC, c_AGC, c_L, c_R, c_I, b_init, use_agc):
    nsec = a0.size
    npoints = stimulus.size
    W = np.zeros(nsec)
    V = np.zeros(nsec)
    Vold = np.zeros(nsec)
    BM = np.zeros((nsec, npoints))
    BM_hpf = np.zeros((nsec, npoints))
    tr_used = np.zeros(nsec)
    tr_reservoir = np.ones(nsec)
    IHC = np.zeros((nsec, npoints))
    IHCa = np.zeros((nsec, npoints))
    BM[nsec - 1, :] = stimulus                # put stimulus at BM[-1] to provide input to BM[0]
    BM[nsec - 1, npoints - 1] = 0             # hack to make BM_hpf[nsec-1,0] work
    In8 = np.zeros(nsec)
    In16 = np.zeros(nsec)
    In32 = np.zeros(nsec)
    In64 = np.zeros(nsec)
    AGC = np.zeros((nsec, npoints))
    AGC0 = np.zeros(nsec)
    AGC1 = np.zeros(nsec)
    AGC2 = np.zeros(nsec)
    AGC3 = np.zeros(nsec)
    b = b_init.copy()
    for t in range(npoints):
        tm1 = t - 1 if t > 0 else npoints - 1  # The notebook's index t - 1 (-1 at t = 0)
        v_OHC = V - Vold
        Vold = V.copy()
        NLF = 1 / (1 + (scale * v_OHC + offset)**2)
        r = r1 + d_rz * (1 - b) * NLF
        g = (1 - 2 * a0 * r + r * r) / (1 - (2 * a0 - h * c0) * r + r * r)
        for s in range(nsec):
            sm1 = s - 1 if s > 0 else nsec - 1
            Wnew = BM[sm1, t] + r[s] * (a0[s] * W[s] - c0[s] * V[s])
            V[s] = r[s] * (a0[s] * V[s] + c0[s] * W[s])
            W[s] = Wnew
            BM[s, t] = g[s] * (BM[sm1, t] + h[s] * V[s])

        for s in range(nsec):
            BM_hpf[s, t] = c_hpf * (BM_hpf[s, tm1] + BM[s, t] - BM[s, tm1])
        u = np.maximum(BM_hpf[:, t] + 0.175, 0)  # p313
        v_mem = u**3 / (u**3 + u**2 + 0.1)        # p313
        tr_released = v_mem * tr_reservoir         # p313
        tr_used = (1 - a_res) * tr_used + a_res * c * tr_released
        tr_reservoir = 1 - tr_used                 # p313
        for s in range(nsec):
            IHCa[s, t] = (1 - c_IHC) * IHCa[s, tm1] + c_IHC * tr_released[s]
            IHC[s, t] = (1 - c_IHC) * IHC[s, tm1] + c_IHC * IHCa[s, t]

        if not use_agc:  # Cell 12: b frozen, no AGC
            continue
        In8 += IHC[:, t] / 8.0
        if t % 64 == 0:
            AGC3 = (1 - c_AGC[3]) * AGC3 + c_AGC[3] * In64
            AGC3 = _smooth(AGC3, c_L[3], c_I[3], c_R[3])
            In64 *= 0
        if t % 32 == 0:
            AGC2 = (1 - c_AGC[2]) * AGC2 + c_AGC[2] * (In32 + 2 * AGC3)
            AGC2 = _smooth(AGC2, c_L[2], c_I[2], c_R[2])
            In64 += In32
            In32 *= 0
        if t % 16 == 0:
            AGC1 = (1 - c_AGC[1]) * AGC1 + c_AGC[1] * (In16 + 2 * AGC2)
            AGC1 = _smooth(AGC1, c_L[1], c_I[1], c_R[1])
            In32 += In16
            In16 *= 0
        if t % 8 == 0:
            AGC0 = (1 - c_AGC[0]) * AGC0 + c_AGC[0] * (In8 + 2 * AGC1)
            AGC0 = _smooth(AGC0, c_L[0], c_I[0], c_R[0])
            AGC[:, t] = AGC0
            In16 += In8
            In8 *= 0
            b = AGC0.copy()  # b of OHC is equal to AGC0 (r and g are recomputed from b at the next sample)
        else:
            AGC[:, t] = AGC[:, tm1]
    return BM, BM_hpf, IHC, AGC, b


def run_carfac(stimulus, fs, b_fixed=None):
    """Runs the notebook's CARFAC-AGC on a 1-D stimulus. Returns a dict with BM, BM_hpf, IHC, AGC (100 x len(stimulus),
    section 0 = base = highest frequency), the final b and the section frequencies f (Hz)."""
    p = carfac_params(fs)
    use_agc = b_fixed is None
    b_init = np.ones(p['nsec']) if use_agc else np.broadcast_to(np.asarray(b_fixed, float), (p['nsec'],)).copy()
    BM, BM_hpf, IHC, AGC, b = _run(np.ascontiguousarray(stimulus, dtype=np.float64), p['a0'], p['c0'], p['r1'], p['h'],
                                   p['scale'], p['offset'], p['d_rz'], p['c_hpf'], p['c'], p['a_res'], p['c_IHC'],
                                   p['c_AGC'], p['c_L'], p['c_R'], p['c_I'], b_init, use_agc)
    return dict(BM=BM, BM_hpf=BM_hpf, IHC=IHC, AGC=AGC, b=b, f=p['f'])
