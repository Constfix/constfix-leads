"""Local bench shim (pip blocked): ITU-R BS.1770-4 integrated loudness (K-weighting as in libebur128; 400 ms gating
blocks, 75 % overlap, absolute gate -70 LUFS, relative gate -10 LU), numpy + scipy."""
import math

import numpy as np
from scipy.signal import lfilter


def _k_weighting(fs):
    # stage 1: high shelf (libebur128's analog prototype, bilinear at fs)
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / fs)
    Vh = 10.0 ** (G / 20.0)
    Vb = Vh ** 0.4996667741545416
    a0 = 1.0 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2.0 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1.0, 2.0 * (K * K - 1.0) / a0, (1.0 - K / Q + K * K) / a0]
    # stage 2: high pass
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0 / fs)
    a2 = [1.0, 2.0 * (K * K - 1.0) / (1.0 + K / Q + K * K), (1.0 - K / Q + K * K) / (1.0 + K / Q + K * K)]
    b2 = [1.0, -2.0, 1.0]
    return (b1, a1), (b2, a2)


def integrated_loudness(data, rate):
    x = np.asarray(data, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    block = int(round(0.4 * rate))
    if x.size < block:
        raise ValueError("Audio must have length greater than the block size.")
    (b1, a1), (b2, a2) = _k_weighting(rate)
    y = lfilter(b2, a2, lfilter(b1, a1, x))
    step = int(round(0.1 * rate))
    zs = []
    for start in range(0, x.size - block + 1, step):
        seg = y[start:start + block]
        zs.append(float(np.mean(seg * seg)))
    zs = np.asarray(zs)
    with np.errstate(divide="ignore"):
        lk = -0.691 + 10.0 * np.log10(zs)
    keep = zs[lk >= -70.0]
    if keep.size == 0:
        return float("-inf")
    rel = -0.691 + 10.0 * math.log10(float(np.mean(keep))) - 10.0
    with np.errstate(divide="ignore"):
        keep2 = zs[(lk >= -70.0) & (lk >= rel)]
    if keep2.size == 0:
        return float("-inf")
    return -0.691 + 10.0 * math.log10(float(np.mean(keep2)))
