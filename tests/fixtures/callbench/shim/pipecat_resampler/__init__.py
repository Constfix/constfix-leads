"""Local bench shim (pip blocked): a polyphase resampler with pipecat_resampler's Resampler surface."""
import math

import numpy as np
from scipy.signal import resample_poly


class Resampler:
    def __init__(self, in_rate=16000, out_rate=16000, *a, **k):
        self.in_rate, self.out_rate = int(in_rate), int(out_rate)

    def process(self, data, *a, **k):
        x = np.frombuffer(bytes(data), dtype=np.int16) if not isinstance(data, np.ndarray) else data
        if self.in_rate == self.out_rate:
            return x
        g = math.gcd(self.in_rate, self.out_rate)
        y = resample_poly(x.astype(np.float32), self.out_rate // g, self.in_rate // g)
        return np.clip(y, -32768, 32767).astype(np.int16)

    resample = process

    def flush(self, *a, **k):
        return np.zeros(0, dtype=np.int16)

    def reset(self, *a, **k):
        pass


class StreamResampler(Resampler):
    pass
