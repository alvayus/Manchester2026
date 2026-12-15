"""Events from CARFAC by integrate-and-fire with polarity, as the FPGA cochlea (NAS) does with the band-pass output of
each channel: the signed basilar membrane displacement of each section (BM_hpf) is accumulated sample by sample; an ON
event is fired (and theta subtracted) each time the accumulator goes over +theta, an OFF event (and theta added) each
time it goes under -theta. The event rate is then proportional to the amplitude of the signal (pulse frequency
modulation). Addresses follow the NAS layout of one ear: section * 2 + polarity (0 = ON, 1 = OFF), section 0 = base =
highest frequency."""
import numpy as np
from numba import njit

from carfac_agc import run_carfac

LEAD_IN_S = 0.3  # Silence before the audio (adaptation, not part of the model): the notebook starts with the
#                  transmitter reservoir full, which gives a burst in the first ~50 ms; it settles in the silence


@njit(cache=True)
def integrate_and_fire(x, theta):
    """x: (sections, samples). Returns (addresses, sample indices) of the events, in time order."""
    n_sec, n_t = x.shape
    acc = np.zeros(n_sec)
    capacity = 1 << 20
    addresses = np.empty(capacity, np.int64)
    samples = np.empty(capacity, np.int64)
    n = 0
    for t in range(n_t):
        for s in range(n_sec):
            acc[s] += x[s, t]
            while acc[s] >= theta or acc[s] <= -theta:
                if n == capacity:
                    capacity *= 2
                    new_a = np.empty(capacity, np.int64)
                    new_s = np.empty(capacity, np.int64)
                    new_a[:n] = addresses[:n]
                    new_s[:n] = samples[:n]
                    addresses, samples = new_a, new_s
                if acc[s] >= theta:
                    acc[s] -= theta
                    addresses[n] = 2 * s
                else:
                    acc[s] += theta
                    addresses[n] = 2 * s + 1
                samples[n] = t
                n += 1
    return addresses[:n], samples[:n]


def carfac_bm(samples, fs):
    """BM_hpf (sections x samples) of the audio, without the lead-in silence."""
    lead = int(round(LEAD_IN_S * fs))
    out = run_carfac(np.concatenate([np.zeros(lead), np.asarray(samples, np.float64)]), fs)
    return np.ascontiguousarray(out['BM_hpf'][:, lead:]), out['f']


def carfac_events(samples, fs, theta):
    """Returns addresses, timestamps (s) and the section frequencies (Hz)."""
    bm, f = carfac_bm(samples, fs)
    addresses, idx = integrate_and_fire(bm, theta)
    return addresses, idx / fs, f
