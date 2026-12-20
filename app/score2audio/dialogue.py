import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Lock

import numpy as np
from scipy.signal import resample_poly
import soundfile as sf


SPEECH = Path(__file__).resolve().parents[2] / 'runtime' / 'assets' / 'runtime' / 'speech'
PIPER_VOICES = {
    ('en', 'Male'): 'en_US-joe-medium', ('en', 'Female'): 'en_US-ljspeech-medium',
    ('fr', 'Male'): 'fr_FR-mls-medium', ('fr', 'Female'): 'fr_FR-siwis-medium',
}
TARGET_RATE = 44100
MIN_LENGTH_SCALE = .45
PEAK_SCALE = 1.6
_PIPER_LOCK = Lock()
_SENTENCE_END = re.compile(r'[.!?][”"\')\]]?\s*$')
_VOWELS = set('aeiouɑæəɛɜɪɔʊʌɐɒyøœɘɵɤɨʉɯɞɶɏɚɝᵻɩɷʏ')
_STRESS = {'ˈ', 'ˌ'}
_MARKS = {'ː', 'ˑ', '̃', '͡', '͜'}
_PUNCT = set(',.!?;:“”"\'()[]—–-…')
_STOPS = set('pbtkdɡgfvθðʃʒh')
_GLIDES = set('wjɹrl')


@lru_cache(maxsize=4)
def _voice(path):
    package_dir = str(SPEECH / 'packages')
    if package_dir not in sys.path:
        sys.path.insert(0, package_dir)
    from piper import PiperVoice

    return PiperVoice.load(path, include_alignments=True)


def _syllabic(event):
    return getattr(event, 'syllabic', 'single')


def _joins(previous, event):
    return _syllabic(event) in ('middle', 'end') or _syllabic(previous) in ('begin', 'middle')


def _phrases(events):
    indexed = sorted(enumerate(events), key=lambda item: (item[1].sample, item[0]))
    lanes = {}
    for index, event in indexed:
        key = (event.staff, event.voice, event.language, event.gender)
        lanes.setdefault(key, []).append((index, event))
    phrases = []
    for items in lanes.values():
        current = []
        for index, event in items:
            if current:
                previous = current[-1][1]
                if event.sample != previous.stop or _SENTENCE_END.search(previous.lyric):
                    phrases.append(current)
                    current = []
            current.append((index, event))
        if current:
            phrases.append(current)
    return phrases


def _phrase_layout(group):
    text = []
    words = []
    for position, (_, event) in enumerate(group):
        joined = position > 0 and _joins(group[position - 1][1], event)
        if position and not joined:
            text.append(' ')
        text.append(event.lyric)
        if position == 0 or not joined:
            words.append([position])
        else:
            words[-1].append(position)
    return ''.join(text), words


def _synth_tokens(voice, text, length_scale):
    from piper import SynthesisConfig

    chunks = list(voice.synthesize(text, SynthesisConfig(length_scale=length_scale),
                                   include_alignments=True))
    if not chunks:
        raise ValueError('说白合成返回空音频。')
    audio = []
    tokens = []
    base = 0
    rate = chunks[0].sample_rate
    for chunk in chunks:
        if chunk.sample_rate != rate:
            return None
        alignments = chunk.phoneme_alignments
        if not alignments or len(alignments) != len(chunk.phonemes) + 2:
            return None
        data = np.asarray(chunk.audio_float_array, dtype=np.float32)
        if audio and tokens and tokens[-1][0].strip() and chunk.phonemes and chunk.phonemes[0].strip():
            tokens.append([' ', 0, base])
        offset = base + int(alignments[0].num_samples)
        for alignment in alignments[1:-1]:
            samples = int(alignment.num_samples)
            tokens.append([alignment.phoneme, samples, offset])
            offset += samples
        audio.append(data)
        base += len(data)
    return np.concatenate(audio), tokens, rate


def _token_words(tokens):
    words = []
    current = []
    for token in tokens:
        if token[0].strip():
            current.append(token)
        elif current:
            words.append(current)
            current = []
    if current:
        words.append(current)
    return words


def _is_vowel(token):
    return any(char in _VOWELS for char in token)


def _is_mark(token):
    return token in _STRESS or (bool(token) and all(char in _MARKS for char in token))


def _is_consonant(token):
    return (bool(token) and not _is_vowel(token) and not _is_mark(token)
            and not all(char in _PUNCT for char in token))


def _syllable_bounds(tokens, count):
    nuclei = []
    index = 0
    while index < len(tokens):
        if _is_vowel(tokens[index][0]):
            start = end = index
            index += 1
            while index < len(tokens) and (_is_vowel(tokens[index][0])
                                           or tokens[index][0] in _MARKS):
                end = index
                index += 1
            nuclei.append((start, end))
        else:
            index += 1
    if len(nuclei) != count:
        return None
    starts = [0]
    for (_, previous_end), (next_start, _) in zip(nuclei, nuclei[1:]):
        consonants = [position for position in range(previous_end + 1, next_start)
                      if _is_consonant(tokens[position][0])]
        if not consonants:
            boundary = next((position for position in range(previous_end + 1, next_start)
                             if tokens[position][0] in _STRESS), next_start)
        else:
            boundary = consonants[-1]
            if (len(consonants) >= 2 and tokens[consonants[-2]][0] in _STOPS
                    and tokens[consonants[-1]][0] in _GLIDES):
                boundary = consonants[-2]
        starts.append(boundary)
    return starts + [len(tokens)]


def _slices(tokens, words, group):
    token_words = _token_words(tokens)
    if len(token_words) != len(words):
        return None
    ranges = [None] * len(group)
    for word_tokens, positions in zip(token_words, words):
        if not word_tokens:
            return None
        events = [group[position][1] for position in positions]
        start = word_tokens[0][2]
        stop = word_tokens[-1][2] + word_tokens[-1][1]
        if len(events) == 1:
            segments = [(start, stop)]
        else:
            bounds = _syllable_bounds(word_tokens, len(events))
            if bounds is not None:
                segments = [
                    (word_tokens[left][2],
                     word_tokens[right][2] if right < len(word_tokens) else stop)
                    for left, right in zip(bounds, bounds[1:])
                ]
            else:
                slots = [max(0, event.stop - event.sample) for event in events]
                total = sum(slots)
                if not total:
                    return None
                segments = []
                cursor = start
                elapsed = 0
                for value in slots[:-1]:
                    elapsed += value
                    boundary = start + round((stop - start) * elapsed / total)
                    segments.append((cursor, boundary))
                    cursor = boundary
                segments.append((cursor, stop))
        for position, segment in zip(positions, segments):
            if segment[1] <= segment[0]:
                return None
            ranges[position] = segment
    if any(segment is None for segment in ranges):
        return None
    return ranges


def _active_span(tokens, rate):
    spoken = [token for token in tokens if token[0].strip()]
    if not spoken:
        return 0.0
    return (spoken[-1][2] + spoken[-1][1] - spoken[0][2]) / rate


def _next_length_scale(scale, tokens, ranges, group, rate, target):
    natural = _active_span(tokens, rate)
    if natural <= 0 or target <= 0:
        return scale, natural
    bound = scale
    if natural > target:
        bound = min(bound, scale * target / natural)
    ratios = []
    for (_, event), (start, stop) in zip(group, ranges):
        slot = (event.stop - event.sample) / TARGET_RATE
        if slot > 0:
            ratios.append(((stop - start) / rate) / slot)
    peak = max(ratios, default=1.0)
    if peak > PEAK_SCALE:
        bound = min(bound, scale * PEAK_SCALE / peak)
    return max(MIN_LENGTH_SCALE, min(scale, bound)), natural


def _piper_slices(group, path):
    text, words = _phrase_layout(group)
    if not text.strip():
        return None
    voice = _voice(path)
    first, last = group[0][1], group[-1][1]
    target = (last.stop - first.sample) / TARGET_RATE
    scale = 1.0
    result = None
    ranges = None
    for _ in range(3):
        with _PIPER_LOCK:
            result = _synth_tokens(voice, text, scale)
        if result is None:
            return None
        audio, tokens, rate = result
        ranges = _slices(tokens, words, group)
        if ranges is None:
            return None
        next_scale, _ = _next_length_scale(scale, tokens, ranges, group, rate, target)
        if next_scale >= scale - .03 or scale <= MIN_LENGTH_SCALE + .01:
            break
        if next_scale < MIN_LENGTH_SCALE:
            next_scale = MIN_LENGTH_SCALE
        if next_scale >= scale - .03:
            break
        scale = next_scale
    audio, tokens, rate = result
    slices = []
    for start, stop in ranges:
        start = max(0, min(start, len(audio)))
        stop = max(start, min(stop, len(audio)))
        if stop <= start:
            return None
        slices.append((audio[start:stop].copy(), rate))
    return slices


def _piper_isolated(event, path):
    voice = _voice(path)
    with _PIPER_LOCK:
        chunks = list(voice.synthesize(event.lyric))
    if not chunks:
        raise ValueError(f'说白合成返回空音频，小节 {event.measure}')
    return (np.concatenate([chunk.audio_float_array for chunk in chunks]), chunks[0].sample_rate)


def synthesize(events, scratch: Path):
    output = {}
    native = []
    cache = {}
    for group in _phrases(events):
        language = group[0][1].language
        gender = group[0][1].gender
        model = PIPER_VOICES.get((language, gender))
        path = SPEECH / 'voices' / f'{model}.onnx'
        available = (model and path.is_file() and path.with_suffix('.onnx.json').is_file()
                     and (SPEECH / 'packages').is_dir())
        if not available:
            native.extend(group)
            continue
        key = (language, gender,
               tuple((event.lyric, _syllabic(event)) for _, event in group),
               tuple(event.stop - event.sample for _, event in group))
        if key not in cache:
            try:
                slices = _piper_slices(group, path)
            except ValueError:
                slices = None
            if not slices:
                slices = []
                for _, event in group:
                    try:
                        slices.append(_piper_isolated(event, path))
                    except ValueError:
                        raise
            cache[key] = slices
        slices = cache[key]
        if len(slices) != len(group):
            slices = []
            for _, event in group:
                slices.append(_piper_isolated(event, path))
        for (index, _), item in zip(group, slices):
            output[index] = item
    if native:
        shell = shutil.which('powershell.exe') if os.name == 'nt' else None
        if not shell:
            raise ValueError('缺少对应语言的本地说话音色。')
        plan = scratch / 'speech.json'
        rows = [dict(text=event.lyric, language=event.language, gender=event.gender,
                     path=str(scratch / f'{index}.wav')) for index, event in native]
        plan.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
        result = subprocess.run([shell, '-NoProfile', '-NonInteractive', '-File',
                                 str(Path(__file__).with_name('speak.ps1')), str(plan)],
                                capture_output=True, encoding='utf-8', errors='replace',
                                creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise ValueError(f'Windows 说话合成失败。{result.stderr.strip()}')
        for index, _ in native:
            wave, rate = sf.read(scratch / f'{index}.wav', dtype='float32', always_2d=True)
            output[index] = (wave.mean(axis=1), rate)
    missing = [index for index in range(len(events)) if index not in output]
    if missing:
        event = events[missing[0]]
        raise ValueError(f'说白合成返回空音频，小节 {event.measure}')
    return [output[index] for index in range(len(events))]


def _stretch_rubberband(wave, source_rate: int, target_rate: int, frames: int):
    from .render import FFMPEG

    ratio = (len(wave) / source_rate) / (frames / target_rate)
    guard = round(source_rate * max(.05, ratio * .05))
    output_guard = round(guard / ratio * target_rate / source_rate)
    padded = np.pad(wave, (guard, guard)).astype('<f4', copy=False)
    filters = (f'rubberband=tempo={ratio:.9g}:transients=crisp:window=short,'
               f'aresample={target_rate}')
    result = subprocess.run([os.environ.get('SCORE2AUDIO_FFMPEG', FFMPEG), '-v', 'error',
                             '-f', 'f32le', '-ar', str(source_rate), '-ac', '1', '-i', 'pipe:0',
                             '-af', filters, '-f', 'f32le', 'pipe:1'],
                            input=padded.tobytes(), capture_output=True)
    if result.returncode:
        return None
    output = np.frombuffer(result.stdout, dtype='<f4')
    if len(output) < output_guard + frames:
        return None
    return output[output_guard:output_guard + frames].copy()


def fit(wave, source_rate: int, target_rate: int, frames: int):
    from .render import FFMPEG

    wave = np.asarray(wave, dtype=np.float32)
    peak = float(np.max(np.abs(wave), initial=0.0))
    if not math.isfinite(peak) or peak < .001:
        raise ValueError('说白音频为空。')
    active = np.flatnonzero(np.abs(wave) > max(.001, peak * .012))
    guard = round(source_rate * .008)
    wave = wave[max(0, active[0] - guard):active[-1] + guard + 1]
    if len(wave) / source_rate > frames / target_rate:
        fitted = _stretch_rubberband(wave, source_rate, target_rate, frames)
        if fitted is not None:
            wave = fitted
        else:
            divisor = math.gcd(source_rate, target_rate)
            if source_rate != target_rate:
                wave = resample_poly(wave, target_rate // divisor, source_rate // divisor)
            factors = []
            ratio = len(wave) / frames
            while ratio > 2:
                factors.append(2)
                ratio /= 2
            factors.append(ratio)
            filters = ','.join(f'atempo={factor:.9g}' for factor in factors)
            buffer = np.pad(wave, (0, round(.045 * target_rate))).astype('<f4', copy=False)
            result = subprocess.run([os.environ.get('SCORE2AUDIO_FFMPEG', FFMPEG), '-v', 'error',
                                     '-f', 'f32le', '-ar', str(target_rate), '-ac', '1', '-i', 'pipe:0',
                                     '-af', filters, '-f', 'f32le', 'pipe:1'], input=buffer.tobytes(),
                                    capture_output=True)
            if result.returncode:
                raise ValueError(result.stderr.decode(errors='replace'))
            wave = np.frombuffer(result.stdout, dtype='<f4')[:frames].copy()
    else:
        divisor = math.gcd(source_rate, target_rate)
        if source_rate != target_rate:
            wave = resample_poly(wave, target_rate // divisor, source_rate // divisor)
    if not len(wave):
        raise ValueError('说白时值过短。')
    edge = min(len(wave) // 2, round(target_rate * .003))
    if edge:
        fade = np.linspace(0, 1, edge, dtype=np.float32)
        wave[:edge] *= fade
        wave[-edge:] *= fade[::-1]
    peak = float(np.max(np.abs(wave)))
    return wave * (.25 / max(peak, .01))
