"""Whisper-style log-mel features in numpy (for Smart Turn v3).

Same math as ``transformers.WhisperFeatureExtractor`` (Apache-2.0) as used by
Pipecat Smart Turn v3 (BSD-2): 25 ms Hann window, 10 ms hop, 80 Slaney mel
bins, log10, clamp to max-8 dB, scale ``(x + 4) / 4``. Input is 8 s at 16 kHz.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np

N_FFT = 400
HOP = 160
N_MELS = 80
SR = 16000
WINDOW_S = 8


def _hz_to_mel(f: np.ndarray) -> np.ndarray:
    f = np.atleast_1d(np.asarray(f, np.float64))
    mels = 3.0 * f / 200.0
    log_region = f >= 1000.0
    mels[log_region] = 15.0 + np.log(f[log_region] / 1000.0) * (27.0 / np.log(6.4))
    return mels


def _mel_to_hz(m: np.ndarray) -> np.ndarray:
    m = np.atleast_1d(np.asarray(m, np.float64))
    f = 200.0 * m / 3.0
    log_region = m >= 15.0
    f[log_region] = 1000.0 * np.exp(np.log(6.4) / 27.0 * (m[log_region] - 15.0))
    return f


@lru_cache(maxsize=1)
def mel_filters() -> np.ndarray:
    """(n_freq=201, n_mels=80) Slaney-normalised triangular filterbank."""
    mel_pts = np.linspace(
        _hz_to_mel(np.array([0.0]))[0], _hz_to_mel(np.array([SR / 2]))[0], N_MELS + 2
    )
    hz = _mel_to_hz(mel_pts)
    fft_freqs = np.linspace(0, SR // 2, N_FFT // 2 + 1)
    diff = np.diff(hz)
    slopes = hz[None, :] - fft_freqs[:, None]
    down = -slopes[:, :-2] / diff[:-1]
    up = slopes[:, 2:] / diff[1:]
    fb = np.maximum(0.0, np.minimum(down, up))
    fb *= (2.0 / (hz[2 : N_MELS + 2] - hz[:N_MELS]))[None, :]
    return fb


def fit_window(audio: np.ndarray, seconds: int = WINDOW_S) -> np.ndarray:
    """Keep the last ``seconds`` of audio, left-padding with zeros."""
    n = seconds * SR
    x = np.asarray(audio, np.float32)
    if len(x) >= n:
        return x[-n:]
    return np.pad(x, (n - len(x), 0))


def log_mel(audio: np.ndarray, *, normalize: bool = True) -> np.ndarray:
    """float32 (80, 800) features for exactly 8 s of 16 kHz audio."""
    n = WINDOW_S * SR
    x = np.asarray(audio, np.float32)
    x = np.pad(x, (0, max(0, n - len(x))))[:n]
    if normalize:
        x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    padded = np.pad(x.astype(np.float64), (N_FFT // 2, N_FFT // 2), mode="reflect")
    window = np.hanning(N_FFT + 1)[:-1]
    frames = np.lib.stride_tricks.sliding_window_view(padded, N_FFT)[::HOP]
    power = np.abs(np.fft.rfft(frames * window, axis=-1)) ** 2  # (frames, 201)
    mel = np.maximum(1e-10, power @ mel_filters()).T  # (80, frames)
    logs = np.log10(mel)[:, :-1]
    logs = np.maximum(logs, logs.max() - 8.0)
    return ((logs + 4.0) / 4.0).astype(np.float32)


__all__ = ["fit_window", "log_mel", "mel_filters"]
