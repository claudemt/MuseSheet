from __future__ import annotations

import json
import os
from math import log10
from pathlib import Path
from typing import Dict

import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

from . import post as P
from . import ensemble
from .spoken import digest

SR = P.SR

STAGE = {
    'soprano': (-0.44, 0.10),
    'alto': (-0.16, 0.18),
    'tenor': (0.20, 0.30),
    'baritone': (0.46, 0.42),
    'bass': (0.62, 0.55),
}

SECTION_GAIN = {
    'soprano': 0.0,
    'alto': 0.25,
    'tenor': 0.5,
    'baritone': 0.9,
    'bass': 1.25,
}

LOW_VOICE_HP = {'tenor': 0.88, 'baritone': 0.78, 'bass': 0.65}

DEFAULTS = {
    'pre_roll': 1.0,
    'voice_rms': -21.0,
    'voice_hp': 88.0,
    'voice_comp': [-20.0, 2.2],
    'deess': 0.55,
    'rev_vocal': 0.20,
    'rev_piano': 0.20,
    'piano_below': 8.0,
    'piano_gain': 0.0,
    'piano_hp': 42.0,
    'piano_comp': [-22.0, 1.8],
    'piano_width': 1.12,
    'ir_seconds': 2.35,
    'ir_predelay': 0.024,
    'master_comp': [-14.0, 1.6],
}


def pre_roll_samples(cfg: dict = None) -> int:
    value = (cfg or {}).get('pre_roll', DEFAULTS['pre_roll'])
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        seconds = DEFAULTS['pre_roll']
    return max(0, int(round(SR * seconds)))


def write_mix(path: str, bus: np.ndarray, cfg: dict = None) -> int:
    import soundfile as sf
    lead = pre_roll_samples(cfg)
    with sf.SoundFile(path, 'w', SR, 2) as handle:
        if lead:
            handle.write(np.zeros((lead, 2), dtype=np.float32))
        handle.write(bus.astype(np.float32, copy=False))
    return lead


def make_ir(seconds=2.35, predelay=0.024, seed=11):
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    t = np.arange(n) / SR
    out = []
    for ch in range(2):
        ir = np.zeros(n)
        for lo, hi, rt, g in [(25, 320, 2.0, 1.0), (320, 2400, 2.35, 0.82),
                              (2400, 17000, 1.75, 0.62)]:
            nz = rng.standard_normal(n)
            sos = butter(2, [lo / (SR / 2), min(hi / (SR / 2), 0.99)], 'band', output='sos')
            nz = sosfilt(sos, nz)
            ir += nz * np.exp(-t / (rt / 6.9)) * g
        for delay, amp in [(0.008, .30), (0.016, .24), (0.023, .19), (0.031, .15),
                           (0.044, .11), (0.058, .08), (0.074, .05)]:
            i = int((delay + 0.0035 * ch) * SR)
            if i < n:
                ir[i] += amp * (1 if ch == 0 else -1) * rng.uniform(.65, 1.0)
        ir = np.concatenate([np.zeros(int(predelay * SR)), ir])[:n]
        ir /= np.sqrt((ir ** 2).sum()) + 1e-9
        out.append(ir)
    return np.stack(out, axis=1).astype(np.float32)


def convolve(x: np.ndarray, ir: np.ndarray) -> np.ndarray:
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    out = np.empty((len(x), 2), dtype=np.float32)
    for c in range(2):
        out[:, c] = fftconvolve(x[:, c], ir[:, c])[:len(x)]
    return out


def _depth_eq(y: np.ndarray, depth: float) -> np.ndarray:
    if depth <= 0:
        return y
    y = P.shelf(y, 5200, -3.0 * depth, high=True)
    y = P.peak_eq(y, 420, 1.2 * depth, q=0.8)
    return y


def _delay(x: np.ndarray, ms: float) -> np.ndarray:
    n = int(SR * ms / 1000.0)
    if n <= 0:
        return x
    return np.pad(x, ((n, 0), (0, 0)) if x.ndim > 1 else (n, 0))


def _frame_power_long(signal: np.ndarray) -> np.ndarray:
    from scipy.signal import butter, lfilter, sosfilt
    b, a = P._shelf_coeffs(1680, 3.0, True, SR)
    sos = butter(2, 38 / (SR / 2), 'highpass', output='sos')
    width = SR // ensemble.FPS
    channels = 1 if signal.ndim == 1 else signal.shape[1]
    zi_a = [np.zeros(max(len(a), len(b)) - 1) for _ in range(channels)]
    zi_s = [np.zeros((sos.shape[0], 2)) for _ in range(channels)]
    chunks = []
    block = width * 200
    for start in range(0, len(signal), block):
        end = min(len(signal), start + block)
        seg = signal[start:end]
        if channels == 1:
            shelf, zi_a[0] = lfilter(b, a, seg, zi=zi_a[0])
            hp, zi_s[0] = sosfilt(sos, shelf, zi=zi_s[0])
            power = np.square(hp.astype(np.float32, copy=False))
        else:
            power = np.empty((end - start, channels), dtype=np.float32)
            for channel in range(channels):
                shelf, zi_a[channel] = lfilter(b, a, seg[:, channel], zi=zi_a[channel])
                hp, zi_s[channel] = sosfilt(sos, shelf, zi=zi_s[channel])
                power[:, channel] = hp * hp
            power = power.mean(axis=1)
        full = len(power) // width
        if full:
            chunks.append(power[:full * width].reshape(full, width).mean(axis=1))
        if full * width < len(power):
            chunks.append(np.array([power[full * width:].mean()], dtype=np.float32))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


def _frame_power(signal: np.ndarray) -> np.ndarray:
    if not signal.size:
        return np.zeros(0)
    if signal.shape[0] > P._HUGE_FRAMES:
        return _frame_power_long(signal)
    weighted = P._sos(P.shelf(signal, 1680, 3.0), 38, 'hp')
    power = np.square(weighted)
    if power.ndim > 1:
        power = power.mean(axis=1)
    width = SR // ensemble.FPS
    full = len(power) // width
    frames = power[:full * width].reshape(full, width).mean(axis=1)
    if full * width < len(power):
        frames = np.append(frames, power[full * width:].mean())
    return frames


def _active_level(signal: np.ndarray) -> float:
    return _level(_frame_power(signal))


def _level(frames):
    if not frames.size:
        return 0.
    threshold = max(10 ** (-56 / 10), float(frames.max()) * 10 ** (-32 / 10))
    active = frames[frames >= threshold]
    return float(np.sqrt(active.mean())) if active.size else 0.0


def _calibration_gain(level: float, target_db: float) -> float:
    if not level:
        return 1.0
    gain_db = np.clip(target_db - 20 * log10(level), -12.0, 6.0)
    return 10 ** (gain_db / 20)


def _fader(db: float) -> float:
    return 10 ** (db / 20)


def _needs_streaming(info: dict, stems: str, limit: int) -> bool:
    import soundfile as sf
    total = 0
    for meta in info['parts'].values():
        longest = 0
        for voice in meta.get('voices') or []:
            path = os.path.join(stems, voice['stem'])
            if os.path.exists(path):
                info_ = sf.info(path)
                frames = info_.frames if info_.samplerate == SR else int(round(info_.frames * SR / info_.samplerate))
                longest = max(longest, frames + int(SR * float(voice.get('delay_ms', 0.0)) / 1000))
        total += longest * 8
        if total > limit:
            return True
    return False


def _stem_power(path: str, fps: int = ensemble.FPS) -> np.ndarray:
    import soundfile as sf
    source = sf.info(path)
    hop = max(1, int(round(source.samplerate / fps)))
    chunks = []
    with sf.SoundFile(path) as handle:
        block_size = hop * 100
        while True:
            block = handle.read(block_size, dtype='float32', always_2d=True)
            if not len(block):
                break
            mono = block.mean(axis=1)
            usable = (len(mono) // hop) * hop
            if usable:
                frames = mono[:usable].reshape(-1, hop)
                chunks.append((frames * frames).mean(axis=1).astype(np.float32))
            tail = mono[usable:]
            if len(tail):
                chunks.append(np.array([float((tail * tail).mean())], dtype=np.float32))
            if len(block) < block_size:
                break
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)


def _approx_powers(info: dict, stems: str, cfg: dict, choir: bool) -> dict:
    powers = {}
    for pid, meta in info['parts'].items():
        voices = [v for v in (meta.get('voices') or [])
                  if os.path.exists(os.path.join(stems, v['stem']))]
        if not voices:
            continue
        parts = [_stem_power(os.path.join(stems, v['stem'])) for v in voices]
        longest = max(len(p) for p in parts)
        total = np.zeros(longest, dtype=np.float32)
        for p in parts:
            total[:len(p)] += p
        level = _level(total)
        makeup = _calibration_gain(level, cfg['voice_rms'] - 3.0) if choir else 1.0
        powers[pid] = total * makeup ** 2
    return powers


def _timeline_length(info: dict, stems: str, speech: dict, cfg: dict) -> int:
    import soundfile as sf

    def resampled(path: str) -> int:
        if not os.path.isfile(path):
            return 0
        data = sf.info(path)
        return data.frames if data.samplerate == SR else int(round(data.frames * SR / data.samplerate))

    lengths = []
    for meta in info['parts'].values():
        longest = 0
        for voice in meta.get('voices') or []:
            path = os.path.join(stems, voice['stem'])
            if os.path.exists(path):
                longest = max(longest, resampled(path) + int(SR * float(voice.get('delay_ms', 0.0)) / 1000))
        if longest:
            lengths.append(longest)
    for stem in (info.get('rhythmic') or {}).values():
        size = resampled(os.path.join(stems, stem))
        if size:
            lengths.append(size)
    for data in speech.values():
        size = resampled(data['path'])
        if size:
            lengths.append(size)
    for instrument in (info.get('instruments') or {}).values():
        size = resampled(os.path.join(stems, instrument['stem']))
        if size:
            lengths.append(size)
    piano_rows = info.get('piano_rows') or ([{'stem': 'piano.wav'}] if info.get('piano') else [])
    for row in piano_rows:
        size = resampled(os.path.join(stems, row['stem']))
        if size:
            lengths.append(size)
    if not lengths:
        raise SystemExit('没有可用音频分轨')
    return max(lengths) + int(SR * (cfg['ir_seconds'] + 0.6))


def _add_reverb(bus: np.ndarray, send: np.ndarray, ir: np.ndarray) -> None:
    from scipy.signal import butter, fftconvolve, sosfilt
    n = len(send)
    m = len(ir)
    sos = butter(2, 180 / (SR / 2), 'highpass', output='sos')
    block = SR * 30
    state = [np.zeros((sos.shape[0], 2)) for _ in range(2)]
    for c in range(2):
        carry = np.zeros(m - 1)
        for a in range(0, n, block):
            b = min(n, a + block)
            count = b - a
            wet = fftconvolve(send[a:b, c], ir[:, c], mode='full')
            wet[:m - 1] += carry
            take = wet[:count]
            carry = wet[count:count + m - 1].copy()
            filtered, state[c] = sosfilt(sos, take, zi=state[c])
            bus[a:b, c] += filtered.astype(np.float32)


def _extra_row(pid: str, path: str, reviewed: dict | None) -> dict:
    row = {'part': pid, 'kind': 'speech' if reviewed else 'rhythmic_voice', 'path': os.path.abspath(path)}
    if reviewed:
        if digest(Path(path)) != reviewed['sha256']:
            raise ValueError(f'{pid} 的说白 WAV 在验收后改变')
        row.update({key: reviewed[key] for key in ('sha256', 'fingerprint', 'manifest', 'timing', 'receipt')})
        row['events'] = reviewed['expected']
    return row


def _voice_bus(meta: dict, stems: str, pid: str, p_pan: float, cfg: dict, inputs: list):
    bus = None
    count = 0
    for voice in meta.get('voices') or []:
        path = os.path.join(stems, voice['stem'])
        if not os.path.exists(path):
            continue
        x, sr = P.load_wav(path)
        x = P.resample(x, sr)
        if x.size == 0:
            continue
        count += 1
        inputs.append({'part': pid, 'kind': 'pitched_voice', 'path': os.path.abspath(path)})
        x = P.shape_vocal(x, float(voice.get('formant', 1.0)))
        x = P.normalize(x, cfg['voice_rms'] + float(voice.get('rms_db', 0.0)))
        x = _delay(x, float(voice.get('delay_ms', 0.0)))
        sp = P.pan(x, p_pan + float(voice.get('pan', 0.0)))
        sp *= 10 ** (float(voice.get('gain_db', 0.0)) / 20.0)
        if bus is None:
            bus = sp
        else:
            size = max(len(bus), len(sp))
            if len(bus) < size:
                bus = np.pad(bus, ((0, size - len(bus)), (0, 0)))
            bus[:len(sp)] += sp
    return bus, count


def _voice_chain(bus: np.ndarray, role: str, depth: float, cfg: dict) -> np.ndarray:
    floor = max(24.0, cfg['voice_hp'] * LOW_VOICE_HP.get(role, 1.0))
    y = P._sos(bus, floor, 'hp')
    y = P.peak_eq(y, 265, -0.9 if role in LOW_VOICE_HP else -1.8, 0.85)
    y = np.stack([P.peak_eq(y[:, c], 3100, 1.4, 1.1) for c in range(2)], 1)
    y = P.shelf(y, 7200, 1.6, high=True)
    y = P.deess(y, 5400, cfg['deess'])
    y = P.compress(y, cfg['voice_comp'][0], cfg['voice_comp'][1])
    return _depth_eq(y, depth)


def _load_instruments(info: dict, stems: str, inputs: list) -> dict:
    import soundfile as sf
    instrument_buses = {}
    for pid, instrument in (info.get('instruments') or {}).items():
        path = os.path.join(stems, instrument['stem'])
        wave, sr = sf.read(path, dtype='float32', always_2d=True)
        if wave.shape[1] == 1:
            wave = np.repeat(wave, 2, axis=1)
        instrument_buses[pid] = np.column_stack([P.resample(channel, sr) for channel in wave.T])
        inputs.append({'part': pid, 'kind': 'instrument', 'path': os.path.abspath(path)})
    return instrument_buses


def _mix_instruments(instrument_buses: dict, info: dict, vocal_ref: float, cfg: dict,
                     bus: np.ndarray, send: np.ndarray) -> None:
    for pid, wave in instrument_buses.items():
        level = _active_level(wave)
        target_db = (20 * log10(vocal_ref) - cfg['piano_below']
                     if vocal_ref else cfg['voice_rms'] - 3.0)
        gain = _calibration_gain(level, target_db) / len(instrument_buses) ** 0.5
        gain *= _fader(info['instruments'][pid].get('fader_db', 0))
        bus[:len(wave)] += wave * gain
        send[:len(wave)] += wave * gain * cfg['rev_piano']
    instrument_buses.clear()


def _load_pianos(info: dict, stems: str, cfg: dict, inputs: list) -> list:
    import soundfile as sf
    piano_buses = []
    piano_rows = info.get('piano_rows') or ([{'stem': 'piano.wav'}] if info.get('piano') else [])
    for row in piano_rows:
        pp = os.path.join(stems, row['stem'])
        if not os.path.isfile(pp):
            continue
        inputs.append({'kind': 'piano', 'path': os.path.abspath(pp)})
        pno, sr = sf.read(pp, dtype='float32', always_2d=True)
        if sr != SR:
            idx = np.linspace(0, len(pno) - 1, int(len(pno) * SR / sr))
            pno = np.stack([np.interp(idx, np.arange(len(pno)), pno[:, c])
                            for c in range(pno.shape[1])], 1)
        if pno.shape[1] == 1:
            pno = np.repeat(pno, 2, axis=1)
        pno = np.stack([P._sos(pno[:, c], cfg['piano_hp'], 'hp') for c in range(2)], 1)
        pno = np.stack([P.peak_eq(pno[:, c], 240, -1.2, 0.9) for c in range(2)], 1)
        pno = P.shelf(pno, 9000, -1.0, high=True)
        pno = P.compress(pno, cfg['piano_comp'][0], cfg['piano_comp'][1])
        pno = P.soft_gate(pno, cfg.get('gate_piano', -50.0))
        w = cfg['piano_width']
        pno = np.stack([pno[:, 0] * (1 - (w - 1) / 2), pno[:, 1] * (1 + (w - 1) / 2)], 1)
        piano_buses.append((pno, _fader(row.get('fader_db', 0))))
    return piano_buses


def _mix_pianos(piano_buses: list, vocal_ref: float, cfg: dict, bus: np.ndarray,
                send: np.ndarray, *, streaming: bool = False, n: int | None = None) -> None:
    if not piano_buses:
        return
    reference = np.zeros((max(len(wave) for wave, _ in piano_buses), 2), dtype=np.float32)
    for wave, _ in piano_buses:
        reference[:len(wave)] += wave
    p_rms = _active_level(reference)
    target_db = 20 * log10(vocal_ref) - cfg['piano_below'] if vocal_ref else None
    g = _calibration_gain(p_rms, target_db) if target_db is not None else 1.0
    g *= 10 ** (cfg['piano_gain'] / 20)
    print(f'  钢琴配平增益 {20 * log10(g):+.1f} dB', flush=streaming)
    offset = int(SR * 0.012)
    for wave, fader in piano_buses:
        if streaming:
            end = offset + len(wave)
            if end > n:
                raise ValueError('钢琴轨道超出混音时间线')
            block = SR * 10
            for start in range(0, len(wave), block):
                stop = min(len(wave), start + block)
                seg = wave[start:stop]
                bus[offset + start:offset + stop] += seg * (g * fader)
                send[offset + start:offset + stop] += seg * (g * fader * cfg['rev_piano'])
        else:
            y = wave * (g * fader)
            end = offset + len(y)
            bus[offset:end] += y
            send[offset:end] += y * cfg['rev_piano']
            del y, wave
    piano_buses.clear()
    del reference


def _master_bus(bus: np.ndarray, cfg: dict) -> np.ndarray:
    bus = P.compress(bus, cfg['master_comp'][0], cfg['master_comp'][1],
                     attack=0.022, release=0.28, makeup_db=1.0)
    bus = P.shelf(bus, 10500, 1.2, high=True)
    bus = P.peak_eq(bus, 380, -0.9, q=0.7)
    bus = P._sos(bus, 26, 'hp')
    pk = float(np.abs(bus).max()) + 1e-9
    bus *= np.float32(1.05 / pk)
    np.tanh(bus, out=bus)
    bus *= np.float32(0.94 / np.tanh(1.05))
    mono = np.abs(bus.mean(axis=1))
    idx = np.where(mono > 10 ** (-58 / 20))[0]
    if len(idx):
        end = min(len(bus), idx[-1] + int(SR * 2.5))
        bus = bus[:end]
    fade = min(len(bus), int(SR * 1.8))
    if fade > 0:
        bus[-fade:] *= np.linspace(1.0, 0.0, fade)[:, None] ** 0.6
    return bus


def _finish_mix(outdir: str, bus: np.ndarray, cfg: dict, inputs: list, speech: dict,
                *, streamed: bool = False) -> str:
    raw = os.path.join(outdir, 'mix.wav')
    lead = write_mix(raw, bus, cfg)
    if speech:
        ledger = Path(outdir) / 'mix-inputs.json'
        ledger.write_text(json.dumps(inputs, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if streamed:
        print(f'  长谱流式混音  时长 {(len(bus) + lead)/SR:.1f}s  峰值 {float(np.abs(bus).max()):.2f}', flush=True)
    else:
        print(f'  时长 {(len(bus) + lead)/SR:.1f}s  峰值 {float(np.abs(bus).max()):.2f}')
    return raw


def mix(outdir: str, cfg: dict = None, *, speech: dict | None = None) -> str:
    with open(os.path.join(outdir, 'info.json'), encoding='utf-8') as handle:
        info = json.load(handle)
    speech = speech or {}
    expected_speech = info.get('spoken') or {}
    if (speech.keys() != expected_speech.keys()
            or any(Path(data['path']).name != expected_speech[pid] for pid, data in speech.items())):
        raise ValueError('混音缺少与工程绑定的已验收说白分轨')
    cfg = {**DEFAULTS, **(cfg or {})}
    choir = sum(bool(part.get('voices')) for part in info['parts'].values()) > 1
    if choir:
        cfg.update(cfg.get('choir') or {})
    stage = {**STAGE, **({k: tuple(v) for k, v in (cfg.get('stage') or {}).items()})}
    stems = os.path.join(outdir, 'stems')
    ir = make_ir(cfg['ir_seconds'], cfg['ir_predelay'])
    limit = int(os.environ.get('MUSESHEET_MIX_LONGFORM_BYTES', '3000000000'))
    forced = os.environ.get('MUSESHEET_MIX_LONGFORM', '') not in ('', '0')
    if forced or limit <= 0 or _needs_streaming(info, stems, limit):
        return _mix_longform(outdir, info, cfg, speech, stems, ir, choir, stage)

    part_buses: Dict[str, np.ndarray] = {}
    voice_levels = {}
    vocal_power = {}
    inputs = []
    for pid, meta in info['parts'].items():
        role = meta.get('role', '')
        p_pan, depth = stage.get(role, (0.0, 0.25))
        bus, count = _voice_bus(meta, stems, pid, p_pan, cfg, inputs)
        if bus is None:
            continue
        y = _voice_chain(bus, role, depth, cfg)
        power = _frame_power(y)
        before = _level(power)
        makeup = _calibration_gain(before, cfg['voice_rms'] - 3.0) if choir else 1.0
        vocal_power[pid] = power * makeup ** 2
        y = (y * makeup).astype(np.float32)
        part_buses[pid] = y
        voice_levels[pid] = (count, before, makeup)

    envelopes = ensemble.envelopes(info['parts'], vocal_power, cfg)
    rhythmic_inputs = [(pid, os.path.join(stems, stem), None) for pid, stem in (info.get('rhythmic') or {}).items()]
    speech_inputs = [(pid, data['path'], data) for pid, data in speech.items()]
    for pid, path, reviewed in rhythmic_inputs + speech_inputs:
        role = info['parts'][pid].get('role', '')
        part_pan, _ = stage.get(role, (0.0, 0.25))
        rhythmic, rate = P.load_wav(path)
        inputs.append(_extra_row(pid, path, reviewed))
        rhythm_bus = P.pan(P.resample(rhythmic, rate), part_pan)
        pitched_bus = part_buses.get(pid)
        if pitched_bus is None:
            part_buses[pid] = rhythm_bus
        else:
            if len(pitched_bus) < len(rhythm_bus):
                pitched_bus = np.pad(pitched_bus, ((0, len(rhythm_bus) - len(pitched_bus)), (0, 0)))
            pitched_bus[:len(rhythm_bus)] += rhythm_bus
            part_buses[pid] = pitched_bus

    instrument_buses = _load_instruments(info, stems, inputs)
    piano_buses = _load_pianos(info, stems, cfg, inputs)
    lengths = [len(b) for b in (*part_buses.values(), *instrument_buses.values())]
    lengths.extend(len(wave) for wave, _ in piano_buses)
    if not lengths:
        raise SystemExit('没有可用音频分轨')
    n = max(lengths)
    n += int(SR * (cfg['ir_seconds'] + 0.6))

    bus = np.zeros((n, 2), dtype=np.float32)
    send = np.zeros((n, 2), dtype=np.float32)
    sec_gain = {**SECTION_GAIN,
                **{k: float(v) for k, v in (cfg.get('section_gain') or {}).items()}}
    dry_levels = []
    vocal_dry = np.zeros(n, dtype=np.float32)
    for pid, y in part_buses.items():
        role = info['parts'][pid].get('role', '')
        depth = stage.get(role, (0, 0.25))[1]
        base_gain = _fader(sec_gain.get(role, 0.0))
        gain = base_gain * _fader(info['parts'][pid].get('fader_db', 0))
        vocal_dry[:len(y)] += y.mean(axis=1) * base_gain
        if pid in envelopes:
            ensemble.apply(y, envelopes[pid], SR)
        bus[:len(y)] += y * gain
        send[:len(y)] += y * gain * (cfg['rev_vocal'] * (0.85 + 0.3 * depth))
        stems_count, before, makeup = voice_levels.get(pid, (None, 0.0, 1.0))
        if stems_count is not None and before > 0:
            dry_levels.append(before * makeup * base_gain)
            dry_level = before * makeup * gain
            print(f'  {pid} {role:<9} {stems_count} 声  '
                  f'活跃电平 {20 * log10(before):.1f} → {20 * log10(dry_level):.1f} dB')

    vocal_ref = _active_level(vocal_dry) if part_buses else 0.0
    if dry_levels:
        vocal_ref = min(vocal_ref, max(dry_levels) * 10 ** (3 / 20))
    part_buses.clear()
    del vocal_dry
    _mix_instruments(instrument_buses, info, vocal_ref, cfg, bus, send)
    _mix_pianos(piano_buses, vocal_ref, cfg, bus, send)

    wet = convolve(send, ir)
    del send, ir
    wet = P._sos(wet, 180, 'hp')
    bus += wet[:n]
    del wet
    bus = _master_bus(bus, cfg)
    return _finish_mix(outdir, bus, cfg, inputs, speech)


def _mix_longform(outdir: str, info: dict, cfg: dict, speech: dict, stems: str,
                  ir: np.ndarray, choir: bool, stage: dict) -> str:
    envelopes = ensemble.envelopes(info['parts'], _approx_powers(info, stems, cfg, choir), cfg)
    n = _timeline_length(info, stems, speech, cfg)
    bus = np.zeros((n, 2), dtype=np.float32)
    send = np.zeros((n, 2), dtype=np.float32)
    vocal_dry = np.zeros(n, dtype=np.float32)
    sec_gain = {**SECTION_GAIN,
                **{k: float(v) for k, v in (cfg.get('section_gain') or {}).items()}}
    dry_levels = []
    inputs_pitched = []
    inputs_extra = []
    extra_jobs = []
    for pid, stem in (info.get('rhythmic') or {}).items():
        extra_jobs.append((pid, os.path.join(stems, stem), None))
    for pid, data in speech.items():
        extra_jobs.append((pid, data['path'], data))
    extras = {}
    for pid, path, reviewed in extra_jobs:
        inputs_extra.append(_extra_row(pid, path, reviewed))
        extras.setdefault(pid, []).append(path)

    def extra_buses(pid):
        role = info['parts'][pid].get('role', '')
        part_pan, _ = stage.get(role, (0.0, 0.25))
        result = None
        for path in extras.get(pid, ()):
            wave, rate = P.load_wav(path)
            rhythm_bus = P.pan(P.resample(wave, rate), part_pan)
            if result is None:
                result = rhythm_bus
            else:
                if len(result) < len(rhythm_bus):
                    result = np.pad(result, ((0, len(rhythm_bus) - len(result)), (0, 0)))
                result[:len(rhythm_bus)] += rhythm_bus
        return result

    voice_levels = {}

    def add_bus(pid, y):
        nonlocal vocal_dry, send
        role = info['parts'][pid].get('role', '')
        depth = stage.get(role, (0, 0.25))[1]
        base_gain = _fader(sec_gain.get(role, 0.0))
        gain = base_gain * _fader(info['parts'][pid].get('fader_db', 0))
        end = len(y)
        if end > n:
            raise ValueError(f'长谱混音轨道超出时间线：{pid}')
        block = SR * 10
        for start in range(0, end, block):
            stop = min(end, start + block)
            vocal_dry[start:stop] = vocal_dry[start:stop] + y[start:stop].mean(axis=1) * base_gain
        if pid in envelopes:
            ensemble.apply(y, envelopes[pid], SR)
        rev_gain = gain * (cfg['rev_vocal'] * (0.85 + 0.3 * depth))
        for start in range(0, end, block):
            stop = min(end, start + block)
            seg = y[start:stop]
            bus[start:stop] += seg * gain
            send[start:stop] = send[start:stop] + seg * rev_gain
        count, before, makeup = voice_levels.get(pid, (None, 0.0, 1.0))
        if count is not None and before > 0:
            dry_levels.append(before * makeup * base_gain)
            print(f'  {pid} {role:<9} {count} 声  '
                  f'活跃电平 {20 * log10(before):.1f} → {20 * log10(before * makeup * gain):.1f} dB', flush=True)

    handled_extras = set()
    for pid, meta in info['parts'].items():
        role = meta.get('role', '')
        p_pan, depth = stage.get(role, (0.0, 0.25))
        y, count = _voice_bus(meta, stems, pid, p_pan, cfg, inputs_pitched)
        if y is None:
            continue
        y = _voice_chain(y, role, depth, cfg)
        before = _level(_frame_power(y))
        makeup = _calibration_gain(before, cfg['voice_rms'] - 3.0) if choir else 1.0
        y = (y * makeup).astype(np.float32)
        voice_levels[pid] = (count, before, makeup)
        if pid in extras:
            handled_extras.add(pid)
            rhythm_bus = extra_buses(pid)
            if rhythm_bus is not None:
                if len(y) < len(rhythm_bus):
                    y = np.pad(y, ((0, len(rhythm_bus) - len(y)), (0, 0)))
                y[:len(rhythm_bus)] += rhythm_bus
        add_bus(pid, y)

    for pid in extras:
        if pid in handled_extras:
            continue
        rhythm_bus = extra_buses(pid)
        if rhythm_bus is not None:
            add_bus(pid, rhythm_bus)

    has_parts = bool(voice_levels) or bool(extras)
    vocal_ref = _active_level(vocal_dry) if has_parts else 0.0
    if dry_levels:
        vocal_ref = min(vocal_ref, max(dry_levels) * 10 ** (3 / 20))
    del vocal_dry
    inputs = inputs_pitched + inputs_extra
    instrument_buses = _load_instruments(info, stems, inputs)
    _mix_instruments(instrument_buses, info, vocal_ref, cfg, bus, send)
    piano_buses = _load_pianos(info, stems, cfg, inputs)
    _mix_pianos(piano_buses, vocal_ref, cfg, bus, send, streaming=True, n=n)
    _add_reverb(bus, send, ir)
    del send, ir
    bus = _master_bus(bus, cfg)
    return _finish_mix(outdir, bus, cfg, inputs, speech, streamed=True)


