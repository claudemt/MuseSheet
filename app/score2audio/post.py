from __future__ import annotations

import math
from typing import Tuple

import numpy as np
from scipy.ndimage import maximum_filter1d, uniform_filter1d
from scipy.signal import butter, istft, lfilter, sosfilt, stft

SR = 44100
_HUGE_FRAMES = 32_000_000
_BLOCK = 2_000_000


def _mono(x: np.ndarray) -> np.ndarray:
    return x.mean(axis=1) if x.ndim > 1 else x


def load_wav(path: str) -> Tuple[np.ndarray, int]:
    import soundfile as sf
    x, sr = sf.read(path, dtype='float32', always_2d=False)
    if x.ndim == 2:
        x = x.mean(axis=1)
    return x, sr


def resample(x: np.ndarray, sr: int, to: int = SR) -> np.ndarray:
    if sr == to:
        return x
    idx = np.linspace(0, len(x) - 1, int(round(len(x) * to / sr)))
    return np.interp(idx, np.arange(len(x)), x).astype(np.float32)


def active_rms(x: np.ndarray, floor_db: float = -50.0, win: float = 0.05) -> float:
    n = max(1, int(SR * win))
    m = (len(x) // n) * n
    if m == 0:
        return float(np.sqrt(np.mean(x ** 2)) + 1e-12)
    fr = x[:m].reshape(-1, n)
    rms = np.sqrt((fr ** 2).mean(axis=1)) + 1e-12
    pk = float(rms.max()) + 1e-12
    thr = pk * (10 ** (floor_db / 20))
    act = rms[rms > thr]
    if act.size == 0:
        return pk
    return float(np.sqrt(np.mean(act ** 2)))


def normalize(x: np.ndarray, target_rms_db: float = -20.0) -> np.ndarray:
    rms = active_rms(x)
    return x * (10 ** (target_rms_db / 20) / rms)


def _process_blocks(x: np.ndarray, process, block_seconds: float = 20.0,
                    pad_seconds: float = 2.0):
    block = max(1, int(SR * block_seconds))
    pad = max(1, int(SR * pad_seconds))
    if len(x) <= block:
        return process(x)
    out = np.empty_like(x)
    for start in range(0, len(x), block):
        end = min(len(x), start + block)
        left = max(0, start - pad)
        right = min(len(x), end + pad)
        processed = process(x[left:right])
        out[start:end] = processed[start - left:end - left]
    return out


def shape_vocal(x: np.ndarray, formant: float) -> np.ndarray:
    active = x != 0
    if not active.any():
        return x
    hop = 256
    first = int(active.argmax())
    last = len(x) - int(active[::-1].argmax())
    start = max(0, (first - 4096) // hop * hop)
    end = min(len(x), ((last + 4096 + hop - 1) // hop) * hop)
    processed = formant_shift(artifact_suppress(x[start:end]), formant)
    if start == 0 and end == len(x):
        return processed
    return np.pad(processed, (start, len(x) - end))


def formant_shift(x: np.ndarray, factor: float, sr: int = SR,
                  n_fft: int = 1024, hop: int = 256, lifter: int = 42) -> np.ndarray:
    if abs(factor - 1.0) < 1e-3 or len(x) < n_fft * 2:
        return x

    def process(seg):
        _, _, Z = stft(seg, fs=sr, nperseg=n_fft, noverlap=n_fft - hop, boundary='zeros')
        mag = np.abs(Z)
        logm = np.log(mag + 1e-9)
        cep = np.fft.irfft(logm, n=n_fft, axis=0)
        cep[lifter:n_fft - lifter + 1] = 0.0
        env = np.fft.rfft(cep, axis=0).real
        nb = env.shape[0]
        src = np.arange(nb) / factor
        src = np.clip(src, 0, nb - 1)
        lo = np.floor(src).astype(int)
        hi = np.minimum(lo + 1, nb - 1)
        fr = (src - lo)[:, None]
        new_env = env[lo] * (1 - fr) + env[hi] * fr
        gain = np.exp(new_env - env)
        gain = np.clip(gain, 0.2, 5.0)
        y = istft(Z * gain, fs=sr, nperseg=n_fft, noverlap=n_fft - hop, boundary='zeros')[1]
        y = y[:len(seg)]
        if len(y) < len(seg):
            y = np.pad(y, (0, len(seg) - len(y)))
        return y.astype(np.float32)

    y = _process_blocks(x, process)
    a = float(np.sqrt(np.mean(x ** 2)) + 1e-12)
    b = float(np.sqrt(np.mean(y ** 2)) + 1e-12)
    return (y * (a / b)).astype(np.float32)


def _iir_filter(b, a, x, axis: int = 0):
    if x.shape[0] <= _HUGE_FRAMES:
        y = lfilter(b, a, x, axis=axis)
        return y.astype(np.float32, copy=False) if x.dtype == np.float32 else y
    out = np.empty(x.shape, dtype=np.float32 if x.dtype == np.float32 else np.float64)
    order = max(len(a), len(b)) - 1
    if x.ndim == 1:
        zi = np.zeros(order)
        for start in range(0, x.shape[0], _BLOCK):
            seg, zi = lfilter(b, a, x[start:start + _BLOCK], zi=zi)
            out[start:start + len(seg)] = seg
    else:
        for channel in range(x.shape[1]):
            zi = np.zeros(order)
            for start in range(0, x.shape[0], _BLOCK):
                seg, zi = lfilter(b, a, x[start:start + _BLOCK, channel], zi=zi)
                out[start:start + len(seg), channel] = seg
    return out


def _sos(x, f, kind, order=2, sr: int = SR):
    if kind == 'hp':
        sos = butter(order, f / (sr / 2), 'highpass', output='sos')
    else:
        sos = butter(order, min(f / (sr / 2), 0.99), 'lowpass', output='sos')
    if x.shape[0] <= _HUGE_FRAMES:
        y = sosfilt(sos, x, axis=0)
        return y.astype(np.float32, copy=False) if x.dtype == np.float32 else y
    out = np.empty(x.shape, dtype=np.float32 if x.dtype == np.float32 else np.float64)
    if x.ndim == 1:
        zi = np.zeros((sos.shape[0], 2))
        for start in range(0, x.shape[0], _BLOCK):
            seg, zi = sosfilt(sos, x[start:start + _BLOCK], zi=zi)
            out[start:start + len(seg)] = seg
    else:
        for channel in range(x.shape[1]):
            zi = np.zeros((sos.shape[0], 2))
            for start in range(0, x.shape[0], _BLOCK):
                seg, zi = sosfilt(sos, x[start:start + _BLOCK, channel], zi=zi)
                out[start:start + len(seg), channel] = seg
    return out


def peak_eq(x, f, gain_db, q=1.0, sr: int = SR):
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * f / sr
    al = np.sin(w) / (2 * q)
    b = [1 + al * A, -2 * np.cos(w), 1 - al * A]
    a = [1 + al / A, -2 * np.cos(w), 1 - al / A]
    return _iir_filter(b, a, x, axis=0)


def _shelf_coeffs(f, gain_db, high=True, sr: int = SR):
    A = 10 ** (gain_db / 40)
    w = 2 * np.pi * f / sr
    al = np.sin(w) / 2 * np.sqrt(2)
    cw, sA = np.cos(w), np.sqrt(A)
    if high:
        b = [A * ((A + 1) + (A - 1) * cw + 2 * sA * al),
             -2 * A * ((A - 1) + (A + 1) * cw),
             A * ((A + 1) + (A - 1) * cw - 2 * sA * al)]
        a = [(A + 1) - (A - 1) * cw + 2 * sA * al,
             2 * ((A - 1) - (A + 1) * cw),
             (A + 1) - (A - 1) * cw - 2 * sA * al]
    else:
        b = [A * ((A + 1) - (A - 1) * cw + 2 * sA * al),
             2 * A * ((A - 1) - (A + 1) * cw),
             A * ((A + 1) - (A - 1) * cw - 2 * sA * al)]
        a = [(A + 1) + (A - 1) * cw + 2 * sA * al,
             -2 * ((A - 1) + (A + 1) * cw),
             (A + 1) + (A - 1) * cw + 2 * sA * al]
    return b, a


def shelf(x, f, gain_db, high=True, sr: int = SR):
    b, a = _shelf_coeffs(f, gain_db, high, sr)
    return _iir_filter(b, a, x, axis=0)


def _deess_long(x, f, amount, sr):
    hi = _sos(x, f, 'hp', order=2, sr=sr)
    win = max(1, int(sr * 0.02))
    pad = win // 2 + 2
    a = np.exp(-1 / (sr * 0.05))
    channels = 1 if x.ndim == 1 else x.shape[1]
    zi = [np.zeros(1) for _ in range(channels)]
    block = sr * 60
    for start in range(0, x.shape[0], block):
        end = min(x.shape[0], start + block)
        left = max(0, start - pad)
        right = min(x.shape[0], end + pad)
        env = maximum_filter1d(np.abs(hi[left:right]), size=win, axis=0)
        core = env[start - left:end - left]
        over = np.clip((core - 0.06) * 7.0, 0, 1.0) * amount
        if x.ndim == 1:
            sm, zi[0] = lfilter([1 - a], [1, -a], over, zi=zi[0])
            x[start:end] -= hi[start:end] * sm
        else:
            sm = np.empty(over.shape, dtype=np.float32)
            for channel in range(channels):
                out, zi[channel] = lfilter([1 - a], [1, -a], over[:, channel], zi=zi[channel])
                sm[:, channel] = out
            x[start:end] -= hi[start:end] * sm
    return x


def deess(x, f=5400.0, amount=0.5, sr: int = SR):
    if x.shape[0] > _HUGE_FRAMES:
        return _deess_long(x, f, amount, sr)
    hi = _sos(x, f, 'hp', order=2, sr=sr)
    env = maximum_filter1d(np.abs(hi), size=max(1, int(sr * 0.02)), axis=0)
    over = np.clip((env - 0.06) * 7.0, 0, 1.0) * amount
    a = np.exp(-1 / (sr * 0.05))
    over = lfilter([1 - a], [1, -a], over, axis=0)
    return x - hi * over


def _compress_long(x, thresh_db, ratio, attack, release, makeup_db, knee_db, sr):
    mono = x.mean(axis=1) if x.ndim > 1 else x.copy()
    mono = mono.astype(np.float32, copy=False)
    np.abs(mono, out=mono)
    mono += np.float32(1e-9)
    np.log10(mono, out=mono)
    mono *= np.float32(20.0)
    over = mono - np.float32(thresh_db)
    del mono
    slope = np.float32(1.0 - 1.0 / ratio)
    gr = np.zeros_like(over)
    hard = over > knee_db / 2
    gr[hard] = over[hard] * slope
    soft = (over > -knee_db / 2) & ~hard
    if soft.any():
        gr[soft] = ((over[soft] + np.float32(knee_db / 2)) ** 2
                    / np.float32(2 * knee_db)) * slope
    del over, hard, soft
    gr = maximum_filter1d(gr, size=max(1, int(sr * attack)))
    a_r = float(np.exp(-1.0 / (sr * release)))
    gr = _iir_filter([1 - a_r], [1, -a_r], gr)
    gr *= np.float32(-math.log(10) / 20)
    gr += np.float32(makeup_db * math.log(10) / 20)
    np.exp(gr, out=gr)
    block = sr * 60
    for start in range(0, x.shape[0], block):
        end = min(x.shape[0], start + block)
        gain = gr[start:end]
        if x.ndim > 1:
            x[start:end] *= gain[:, None]
        else:
            x[start:end] *= gain
    return x


def compress(x, thresh_db=-18.0, ratio=2.5, attack=0.010, release=0.18,
             makeup_db=0.0, knee_db=4.0, sr: int = SR):
    if x.shape[0] > _HUGE_FRAMES:
        return _compress_long(x, thresh_db, ratio, attack, release, makeup_db, knee_db, sr)
    mono = _mono(x).astype(np.float32, copy=False)
    lvl = np.log10(np.abs(mono) + np.float32(1e-9)).astype(np.float32)
    lvl *= np.float32(20.0)
    over = lvl - np.float32(thresh_db)
    del lvl
    slope = np.float32(1.0 - 1.0 / ratio)
    gr = np.zeros_like(over)
    hard = over > knee_db / 2
    gr[hard] = over[hard] * slope
    soft = (over > -knee_db / 2) & ~hard
    if soft.any():
        gr[soft] = ((over[soft] + np.float32(knee_db / 2)) ** 2
                    / np.float32(2 * knee_db)) * slope
    del over, hard, soft
    gr = maximum_filter1d(gr, size=max(1, int(sr * attack)))
    a_r = float(np.float32(np.exp(-1.0 / (sr * release))))
    gr = lfilter([1 - a_r], [1, -a_r], gr).astype(np.float32, copy=False)
    g = np.exp((np.float32(makeup_db) - gr) * np.float32(math.log(10) / 20))
    del gr
    if x.ndim > 1:
        g = g[:, None]
    y = x * g
    return y.astype(x.dtype, copy=False) if x.dtype.kind == 'f' else y.astype(np.float32)


def _soft_gate_long(x, thresh_db, ratio, attack, release, sr):
    mono = x.mean(axis=1) if x.ndim > 1 else x.copy()
    mono = mono.astype(np.float32, copy=False)
    np.abs(mono, out=mono)
    env = maximum_filter1d(mono, size=max(1, int(sr * attack)))
    del mono
    a_r = float(np.exp(-1.0 / (sr * release)))
    env = _iir_filter([1 - a_r], [1, -a_r], env)
    env += np.float32(1e-9)
    np.log10(env, out=env)
    env *= np.float32(20.0)
    env -= np.float32(thresh_db)
    np.minimum(env, np.float32(0.0), out=env)
    env *= np.float32((1.0 - ratio) * math.log(10) / 20)
    np.exp(env, out=env)
    block = sr * 60
    for start in range(0, x.shape[0], block):
        end = min(x.shape[0], start + block)
        gain = env[start:end]
        if x.ndim > 1:
            x[start:end] *= gain[:, None]
        else:
            x[start:end] *= gain
    return x


def soft_gate(x: np.ndarray, thresh_db: float = -50.0, ratio: float = 0.2,
              attack: float = 0.004, release: float = 0.12, sr: int = SR) -> np.ndarray:
    if x.shape[0] > _HUGE_FRAMES:
        return _soft_gate_long(x, thresh_db, ratio, attack, release, sr)
    mono = _mono(x)
    env = np.abs(mono)
    env = maximum_filter1d(env, size=max(1, int(sr * attack)))
    a_r = np.exp(-1.0 / (sr * release))
    env = lfilter([1 - a_r], [1, -a_r], env)
    lvl = 20 * np.log10(env + 1e-9)
    over = np.minimum(lvl - thresh_db, 0.0)
    gain_db = over * (1.0 - ratio)
    g = 10 ** (gain_db / 20.0)
    y = x * (g[:, None] if x.ndim > 1 else g)
    return y.astype(x.dtype, copy=False) if x.dtype == np.float32 else y


def pan(x: np.ndarray, p: float) -> np.ndarray:
    x = _mono(x)
    ang = (max(-1.0, min(1.0, p)) + 1) * np.pi / 4
    if x.ndim == 1 and x.shape[0] > _HUGE_FRAMES:
        out = np.empty((x.shape[0], 2), dtype=np.float32)
        left, right = np.float32(np.cos(ang)), np.float32(np.sin(ang))
        for start in range(0, x.shape[0], _BLOCK):
            seg = x[start:start + _BLOCK]
            out[start:start + len(seg), 0] = seg * left
            out[start:start + len(seg), 1] = seg * right
        return out
    return np.stack([x * np.cos(ang), x * np.sin(ang)], axis=1).astype(np.float32)


def artifact_suppress(x: np.ndarray, sr: int = SR, n_fft: int = 2048, hop: int = 256,
                      lo_hz: float = 2800.0, hi_hz: float = 6500.0,
                      hf_thr: float = 0.50, floor_db: float = -15.0) -> np.ndarray:
    if x.ndim > 1:
        outs = [artifact_suppress(np.ascontiguousarray(x[:, c]), sr, n_fft, hop,
                                  lo_hz, hi_hz, hf_thr, floor_db)
                for c in range(x.shape[1])]
        return np.stack(outs, axis=1)

    def process(seg):
        if len(seg) < n_fft * 4:
            return seg
        f, t, Z = stft(seg, fs=sr, nperseg=n_fft, noverlap=n_fft - hop, boundary='zeros')
        mag = np.abs(Z).astype(np.float32)
        band = f >= 3000.0
        if not band.any():
            return seg
        tot = mag[(f > 80) & (f < 11000)].sum(axis=0) + 1e-9
        hf = mag[band].sum(axis=0)
        lf = mag[(f > 80) & (f < 1500)].sum(axis=0)
        hf_ratio = hf / tot
        band_m = (f >= lo_hz) & (f <= hi_hz)
        bad = (hf_ratio > hf_thr) & (lf > 0.05) & (hf > 0.02)
        if not bad.any():
            return seg
        bad_f = bad.astype(np.float32)
        bad_f = uniform_filter1d(bad_f, size=7)
        bad_f = np.clip(bad_f * 1.6, 0, 1)
        depth = bad_f * floor_db
        g = np.ones((int(band_m.sum()), len(t)), dtype=np.float32)
        g[:] = (10.0 ** (depth[None, :] / 20.0))
        G = np.ones_like(mag)
        G[band_m] = g
        y = istft(Z * G, fs=sr, nperseg=n_fft, noverlap=n_fft - hop, boundary='zeros')[1]
        y = y[:len(seg)]
        if len(y) < len(seg):
            y = np.pad(y, (0, len(seg) - len(y)))
        return y.astype(np.float32)

    if len(x) < n_fft * 4:
        return x
    return _process_blocks(x, process)
