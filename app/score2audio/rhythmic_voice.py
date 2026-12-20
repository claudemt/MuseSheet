from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from scipy.signal import butter, iirpeak, lfilter, sosfilt

from .score import Score


SR = 44100
RENDER_VERSION = 6
SUPPORTED = {'哈'}


@dataclass(frozen=True)
class Attack:
    measure: int
    staff: int
    voice: int
    lyric: str
    on: float
    end: float
    sample: int
    stop: int
    strength: int
    delivery: str = 'rhythmic'
    language: str = ''
    gender: str = ''
    syllabic: str = 'single'


def assign(score: Score, settings: dict) -> None:
    for pid, spec in settings.items():
        part = score.parts[pid]
        measures = set(spec['measures'])
        lyric = spec['syllable']
        if lyric not in SUPPORTED or not measures:
            raise ValueError(f'{pid} 的无定音人声配置缺小节或音色 {lyric!r}')
        matched = set()
        notes = []
        for note in part.notes:
            if note.unpitched and note.measure in measures:
                if note.grace or note.dur <= 0 or note.lyric not in ('', lyric):
                    raise ValueError(f'{pid} m{note.measure} 的无定音记谱与 {lyric!r} 配置不符')
                note = replace(note, rhythmic_lyric=lyric)
                matched.add(note.measure)
            notes.append(note)
        if matched != measures:
            raise ValueError(f'{pid} 没有找到配置的无定音小节 {sorted(measures - matched)}')
        part.notes = notes


def missing(score: Score, vocal_ids=None) -> list[str]:
    missing_parts = []
    for pid in score.parts if vocal_ids is None else vocal_ids:
        part = score.parts[pid]
        measures = sorted({note.measure for note in part.notes if note.unpitched and not note.rhythmic_lyric
                           and note.delivery not in ('spoken', 'clap') and not note.lyric.strip()})
        if measures:
            missing_parts.append(f'{pid} 有未分派发声方式的无定音音符，小节 {measures}')
    return missing_parts


def percussion(part) -> bool:
    return any(note.delivery == 'clap' for note in part.notes) and not any(
        not note.rest or note.delivery == 'spoken' for note in part.notes)


def _language(note, part, inferred):
    lang = note.language or part.lyric_language or inferred
    return lang.casefold().replace('_', '-').split('-')[0]


def attacks(score: Score, pid: str, *, include_unassigned: bool = False, include_spoken: bool = True,
            gender: str = 'Female') -> list[Attack]:
    part = score.parts[pid]
    seen = set()
    result = []
    for note in sorted(part.notes, key=lambda n: n.on):
        if not note.unpitched or note.dur <= 0 or note.grace:
            continue
        lyric = note.rhythmic_lyric or note.lyric.strip()
        kind = 'rhythmic' if note.rhythmic_lyric else note.delivery or ('spoken' if lyric else '')
        if (kind == 'spoken' and not include_spoken) or (not kind and not include_unassigned):
            continue
        inferred = 'zh' if re.search(r'[\u3400-\u9fff]', lyric) else 'en'
        end = note.on + note.dur
        start_sample = round(score.q2s(note.on) * SR)
        end_sample = round(score.q2s(end) * SR)
        strength = round(np.clip(88 + .22 * note.dyn_val + 12 * note.accent, 20, 125))
        if end_sample <= start_sample:
            continue
        slot = Attack(note.measure, note.staff, note.voice, lyric, note.on, end, start_sample, end_sample, strength,
                      kind or 'rhythmic', _language(note, part, inferred) if kind == 'spoken' else '',
                      gender if kind == 'spoken' else '', note.syllabic)
        if slot in seen:
            continue
        seen.add(slot)
        result.append(slot)
    return sorted(result, key=lambda event: (event.sample, event.staff, event.voice))


def _ha(length: int, strength: int, seed: int) -> np.ndarray:
    noise = np.random.default_rng(seed).standard_normal(length)
    time = np.arange(length) / SR
    duration = length / SR
    transition = min(.052, .22 * duration)
    breath = sosfilt(butter(2, (650, 3800), fs=SR, btype='bandpass', output='sos'), noise)
    vowel = np.zeros(length)
    for hz, bandwidth, weight in ((760, 160, 1.0), (1210, 230, .67), (2520, 440, .25)):
        b, a = iirpeak(hz, hz / bandwidth, fs=SR)
        vowel += weight * lfilter(b, a, noise)
    mouth_open = np.clip((time - transition * .47) / (transition * .65), 0, 1)
    attack = np.minimum(1, time / min(.009, duration / 3))
    release = np.minimum(1, (duration - time) / min(.055, duration / 3))
    envelope = attack * release * np.exp(-1.8 * time / duration)
    audio = envelope * (.64 * (1 - mouth_open) * breath + mouth_open * vowel)
    return audio * (.180 * strength / 88) / max(float(np.max(np.abs(audio))), 1e-7)


def _clap(length: int, strength: int, seed: int) -> np.ndarray:
    length = min(length, round(.16 * SR))
    time = np.arange(length) / SR
    envelope = np.zeros(length)
    for at, level in ((0, 1), (.009, .75), (.019, .55)):
        tail = time - at
        envelope += level * np.exp(-np.maximum(0, tail) / .020) * np.clip(tail * 1500, 0, 1)
    noise = np.random.default_rng(seed).standard_normal(length)
    wave = envelope * sosfilt(butter(2, (1050, 4600), fs=SR, btype='bandpass', output='sos'), noise)
    return wave * (.15 * strength / 88) / max(float(np.max(np.abs(wave))), 1e-7)


def project_data(events: list[Attack]) -> str:
    return json.dumps({'version': RENDER_VERSION, 'sample_rate': SR,
                       'attacks': [asdict(event) for event in events]}, ensure_ascii=False, indent=2)


def write(events: list[Attack], path: str) -> bool:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    audio = np.zeros(max(event.stop for event in events), dtype=np.float32)
    with TemporaryDirectory(dir=target.parent, prefix='rhythmic-') as temp:
        scratch = Path(temp)
        speech_events = [event for event in events if event.delivery == 'spoken']
        if speech_events:
            from . import dialogue

            speech = iter(dialogue.synthesize(speech_events, scratch))
        for i, event in enumerate(events):
            length = event.stop - event.sample
            if event.delivery == 'spoken':
                wave, rate = next(speech)
                segment = dialogue.fit(wave, rate, SR, length) * (event.strength / 88)
            else:
                generator = _clap if event.delivery == 'clap' else _ha
                segment = generator(length, event.strength, 1729 + i)
            audio[event.sample:event.sample + len(segment)] += segment
        pending = scratch / target.name
        sf.write(pending, audio, SR, subtype='PCM_16')
        os.replace(pending, target)
    return True


def check(events: list[Attack], path: Path) -> tuple[list[dict], int]:
    if not path.is_file():
        return [], len(events)
    try:
        wave, sr = sf.read(path, dtype='float32')
    except (OSError, RuntimeError):
        return [], len(events)
    if sr != SR or wave.ndim != 1 or len(wave) != max(event.stop for event in events):
        return [], len(events)
    failures = 0
    windows = []
    last_end = 0
    for event in events:
        stray_audio = bool(np.any(np.abs(wave[last_end:event.sample]) > .0015))
        last_end = max(last_end, event.stop)
        wave_slice = wave[event.sample:event.stop]
        active = np.flatnonzero(np.abs(wave_slice) > .0015)
        offset = int(active[0]) if len(active) else None
        rms = float(np.sqrt(np.mean(wave_slice ** 2)))
        onset_limit = .045 if event.delivery == 'spoken' else .018
        failures += int(stray_audio or offset is None or offset > onset_limit * SR or rms < .0025)
        windows.append({**asdict(event), 'onset_delay_ms': round(offset * 1000 / SR, 2)
                        if offset is not None else None, 'rms': round(rms, 5), 'stray_audio': stray_audio})
    return windows, failures
