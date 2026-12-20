from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

from . import ustx
from .score import gliss_key, gliss_spans
from .score import Part, Score

MIN_DURATION_S = 0.12
PITCH_TOLERANCE_CENTS = 65


@dataclass(frozen=True)
class PitchTarget:
    start: float
    end: float
    midi: int
    measure: int
    lyric: str
    syllable: str = ''
    continuation: bool = False
    end_midi: int | None = None


def score_targets(part: Part, score: Score, staff: int) -> list[PitchTarget]:
    clock = replace(score, tempos=[(ustx._t(q) / ustx.RES, bpm) for q, bpm in score.tempos])
    notes = ustx.merge_ties(part.voiced(staff))
    slides = gliss_spans([n for n in part.notes if n.staff == staff])
    voiced = [n for n in notes if not n.grace]
    timed = ustx.synthesis_groups(voiced, clock, slides, part.wordless)
    durations, _ = ustx.vocal_timing(timed, ustx._grace_pairs(notes), slides, clock)
    shortened = {}
    for head, group in timed:
        start = ustx._t(head.on)
        duration = ustx._sung_duration(group)
        if durations[start] < duration:
            shortened[start + duration] = start + durations[start]
    targets = []
    for head, group in ustx._merge_melisma(voiced):
        end = ustx._t(head.on) + ustx._sung_duration(group)
        end = shortened.get(end, end)
        for i, note in enumerate(group):
            begin = ustx._t(note.on)
            stop = ustx._t(group[i + 1].on) if i + 1 < len(group) else end
            target = slides.get(gliss_key(note))
            targets.append(PitchTarget(clock.q2s(begin / ustx.RES), clock.q2s(stop / ustx.RES),
                                       note.midi, note.measure, note.lyric, head.lyric, i > 0,
                                       target.midi if target is not None else None))
    return targets


def _subharmonic_support(samples: np.ndarray, sr: int, hz: float) -> float:
    n_fft = 1 << (len(samples) * 4 - 1).bit_length()
    spectrum = np.abs(np.fft.rfft(samples * np.hanning(len(samples)), n_fft))
    peaks = 1 + np.flatnonzero((spectrum[1:-1] > spectrum[:-2]) &
                               (spectrum[1:-1] >= spectrum[2:]))
    if not len(peaks):
        return 0.0
    frequencies = peaks * (sr / n_fft)
    odd = np.arange(1, 8, 2) * hz
    close = np.abs(frequencies[:, None] - odd) <= np.maximum(3.0, odd * 0.008)
    support = np.where(close, spectrum[peaks, None], 0).max(axis=0) / spectrum[peaks].max()
    return float(max(support[0], support[1], min(support[2], support[3])))


@lru_cache(maxsize=16)
def _periodicity_weights(size: int, sr: int) -> np.ndarray:
    frequencies = np.fft.rfftfreq(size, 1 / sr)
    return 1 / np.sqrt(1 + (frequencies / 900) ** 4)


def estimate_f0(samples: np.ndarray, sr: int) -> float | None:
    max_lag = min(len(samples) // 2, int(sr / 42))
    min_lag = max(2, int(sr / 2400))
    if max_lag <= min_lag:
        return None
    samples = samples - samples.mean()
    if np.mean(samples ** 2) < 1e-8:
        return None
    n_fft = 1 << (2 * len(samples) - 1).bit_length()
    spectrum = np.fft.rfft(samples, n_fft)
    periodic = np.fft.irfft(spectrum * _periodicity_weights(n_fft, sr), n_fft)[:len(samples)]
    if np.mean(periodic ** 2) < 1e-8:
        return None
    spectrum = np.fft.rfft(periodic, n_fft)
    correlation = np.fft.irfft(np.abs(spectrum) ** 2, n_fft)[:max_lag + 1]
    energy = np.concatenate(([0], np.cumsum(periodic ** 2)))
    lags = np.arange(max_lag + 1)
    norm = energy[len(samples) - lags] + energy[-1] - energy[lags]
    difference = np.maximum(norm - 2 * correlation, 0)
    cmnd = np.ones(max_lag + 1)
    cmnd[1:] = difference[1:] * lags[1:] / np.maximum(np.cumsum(difference[1:]), 1e-12)
    valleys = np.flatnonzero((cmnd[1:-1] < cmnd[:-2]) & (cmnd[1:-1] <= cmnd[2:])) + 1
    good = valleys[(valleys >= min_lag) & (cmnd[valleys] < 0.17)]
    if not len(good):
        return None

    def frequency(lag: int) -> float:
        a, b, c = cmnd[lag - 1:lag + 2]
        offset = 0.5 * (a - c) / max(a + c - 2 * b, 1e-12)
        return sr / (lag + offset)

    period = good[0]
    base = frequency(period)
    doubled = good[(good > period * 1.95) & (good < period * 2.05)]
    if len(doubled):
        slow = frequency(doubled[0])
        if _subharmonic_support(samples, sr, slow) >= 0.07:
            return slow
    return base


def measure_stem(path: Path, targets: list[PitchTarget]) -> dict:
    samples = []
    unchecked_glissandi = []
    with sf.SoundFile(path) as audio:
        sr = audio.samplerate
        for n in targets:
            duration = n.end - n.start
            if duration < MIN_DURATION_S:
                if n.end_midi is not None:
                    unchecked_glissandi.append((round(n.start, 3), n.midi))
                continue
            rms = []
            errors = []
            width = min(0.16 if n.midi < 48 and n.end_midi is None else 0.078, duration / 2)
            centers = np.linspace(max(width / 2, duration * 0.35),
                                  min(duration - width / 2, duration * 0.78), 5)
            for center in centers:
                start = round((n.start + center - width / 2) * sr)
                if start < 0 or start + round(width * sr) > len(audio):
                    continue
                audio.seek(start)
                frame = audio.read(round(width * sr), dtype='float32', always_2d=True).mean(axis=1)
                rms.append(float(np.sqrt(np.mean(frame ** 2))))
                hz = estimate_f0(frame, sr)
                if hz is not None:
                    midi = n.midi
                    if n.end_midi is not None:
                        midi += (n.end_midi - n.midi) * center / duration
                    errors.append(1200 * np.log2(hz / 440) + 100 * (69 - midi))
            pitch_error = None
            if max(rms, default=0.0) < 0.001:
                status = 'silent'
            elif len(errors) >= 3:
                median = float(np.median(errors))
                agreed = sum(abs(error - median) <= PITCH_TOLERANCE_CENTS for error in errors)
                if agreed >= 3:
                    pitch_error = round(median, 1)
                    octave = round(median / 1200)
                    if abs(median) <= PITCH_TOLERANCE_CENTS:
                        status = 'match'
                    elif octave and abs(median - 1200 * octave) <= PITCH_TOLERANCE_CENTS:
                        status = 'octave'
                    else:
                        status = 'off_pitch'
                else:
                    status = 'unstable'
            else:
                status = 'unvoiced'
            row = dict(measure=n.measure, lyric=n.lyric, syllable=n.syllable,
                       continuation=n.continuation, start_s=round(n.start, 3),
                       end_s=round(n.end, 3), midi=n.midi, cents=pitch_error,
                       voiced_windows=len(errors), status=status)
            if n.end_midi is not None:
                row['end_midi'] = n.end_midi
            samples.append(row)
    measured = [abs(n['cents']) for n in samples if n['cents'] is not None]
    return dict(targets=len(targets), checked=len(samples), short=len(targets) - len(samples),
                counts=dict(Counter(n['status'] for n in samples)),
                median_absolute_cents=float(np.median(measured)) if measured else None,
                notes=samples, unchecked_glissandi=unchecked_glissandi)


def verify_audio(outdir: str, score_path: str, cfg_path: str | None = None) -> dict:
    from .performance import _cfg, load_performance, render_parts

    root = Path(outdir)
    info = json.loads((root / 'info.json').read_text(encoding='utf-8'))
    cfg = _cfg(cfg_path)
    score = load_performance(score_path, cfg)
    voices, _, _ = render_parts(score, cfg)
    report = {}
    for pid in voices:
        part = score.parts[pid]
        for staff in range(1, part.staves + 1):
            prefix = f'{pid}_v' if part.staves == 1 else f'{pid}_s{staff}_v'
            targets = score_targets(part, score, staff)
            configured = info['parts'].get(pid, {}).get('voices', [])
            stems = [v['stem'] for v in configured if v['stem'].startswith(prefix)]
            if targets and not stems:
                report[f'{prefix}0.wav'] = {'error': '渲染清单缺少此声部的 WAV'}
            for stem in stems:
                try:
                    report[stem] = measure_stem(root / 'stems' / stem, targets)
                except (OSError, RuntimeError) as exc:
                    report[stem] = {'error': str(exc)}
    return report


def save_report(outdir: str, score_path: str, cfg_path: str | None = None) -> dict:
    tracks = verify_audio(outdir, score_path, cfg_path)
    path = Path(outdir) / 'vocal_qa.json'
    path.write_text(json.dumps(tracks, ensure_ascii=False, indent=2), encoding='utf-8')
    counts: Counter = Counter()
    short = 0
    errors = []
    cents = []
    layers = {}
    glissandi = set()
    for name, track in tracks.items():
        if 'error' in track:
            errors.append(f'{name}: {track["error"]}')
            continue
        short += track['short']
        counts.update(track['counts'])
        lane = Path(name).stem.rsplit('_v', 1)[0]
        for start, midi in track['unchecked_glissandi']:
            key = (lane, start, midi)
            glissandi.add(key)
            layers.setdefault(key, Counter())
        for note in track['notes']:
            if note['cents'] is not None:
                cents.append(abs(note['cents']))
            key = (lane, note['start_s'], note['midi'])
            layers.setdefault(key, Counter())[note['status']] += 1
            if 'end_midi' in note:
                glissandi.add(key)
    recovered = sum(states['silent'] for states in layers.values() if states['match'])
    missing = sum(bool(states['silent']) for states in layers.values() if not states['match'])
    summary = dict(tracks=len(tracks), counts=dict(counts), short=short,
                   silent_with_matching_layer=recovered, silent_targets_without_matching_layer=missing,
                   glissandi_unverified=[key for key in sorted(glissandi) if not layers[key]['match']],
                   median_absolute_cents=float(np.median(cents)) if cents else None,
                   errors=errors, report_path=str(path))
    print(f'分轨基频 {summary["tracks"]} 条，命中 {counts["match"]}，八度偏差 {counts["octave"]}，'
          f'其他音高偏差 {counts["off_pitch"]}，无可靠周期 {counts["unvoiced"] + counts["unstable"]}，'
          f'静音 {counts["silent"]}，过短未测 {short}')
    for error in errors:
        print(f'✗ {error}')
    print(f'基频逐音报告 {path}')
    return summary
