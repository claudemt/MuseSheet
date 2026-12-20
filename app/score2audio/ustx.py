from __future__ import annotations

import json
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .english import PHONEMIZER as PHONEMIZER_EN, render_hints, render_words
from .score import Note, Part, Score, gliss_key, gliss_spans
from . import language as lyric_language

RES = 480

PHONEMIZER_ZH = 'OpenUtau.Core.DiffSinger.DiffSingerChinesePhonemizer'
PHONEMIZER_JA = 'OpenUtau.Core.DiffSinger.DiffSingerJapanesePhonemizer'
LANGUAGE_PHONEMIZERS = {
    'zh': PHONEMIZER_ZH,
    'ja': PHONEMIZER_JA,
    'en': PHONEMIZER_EN,
    'es': 'OpenUtau.Core.DiffSinger.DiffSingerSpanishPhonemizer',
    'fr': 'OpenUtau.Core.DiffSinger.DiffSingerFrenchMillfeuillePhonemizer',
    'de': 'OpenUtau.Core.DiffSinger.DiDiffSingerGermanMarzipanPhonemizerr',
    'la': 'DiffSingerLatin.DiffSingerLatinPhonemizer',
    'it': 'OpenUtau.Core.DiffSinger.DiffSingerItalianPhonemizer',
    'ko': 'OpenUtau.Core.DiffSinger.DiffSingerKoreanPhonemizer',
    'pt': 'OpenUtau.Core.DiffSinger.DiffSingerPortuguesePhonemizer',
    'ru': 'OpenUtau.Core.DiffSinger.DiffSingerRussianPhonemizer',
    'yue': 'OpenUtau.Core.DiffSinger.DiffSingerJyutpingPhonemizer',
    'zh-yue': 'OpenUtau.Core.DiffSinger.DiffSingerJyutpingPhonemizer',
}
WORD_PHONEMIZERS = {
    LANGUAGE_PHONEMIZERS['en'],
    LANGUAGE_PHONEMIZERS['es'],
    LANGUAGE_PHONEMIZERS['fr'],
    LANGUAGE_PHONEMIZERS['de'],
    LANGUAGE_PHONEMIZERS['la'],
    LANGUAGE_PHONEMIZERS['it'],
    LANGUAGE_PHONEMIZERS['pt'],
    LANGUAGE_PHONEMIZERS['ru'],
    'OpenUtau.Core.DiffSinger.DiffSingerGermanPhonemizer',
}

BUILTIN_PHONEMIZERS: frozenset[str] = frozenset({
    PHONEMIZER_ZH,
    PHONEMIZER_JA,
    PHONEMIZER_EN,
    'OpenUtau.Core.DiffSinger.DiffSingerSpanishPhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerFrenchMillfeuillePhonemizer',
    'OpenUtau.Core.DiffSinger.DiDiffSingerGermanMarzipanPhonemizerr',
    'OpenUtau.Core.DiffSinger.DiffSingerGermanPhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerItalianPhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerKoreanPhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerPortuguesePhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerRussianPhonemizer',
    'OpenUtau.Core.DiffSinger.DiffSingerJyutpingPhonemizer',
})

DE_FALLBACK_PHONEMIZER = 'OpenUtau.Core.DiffSinger.DiffSingerGermanPhonemizer'

EXTERNAL_PHONEMIZERS: Dict[str, str] = {
    'la': 'DiffSingerLatin.DiffSingerLatinPhonemizer',
}

_PLUGIN_ASSET_DIRS = (
    'openutau',
    'runtime/Plugins',
    'openutau/Plugins',
)


def _asset_root() -> Path:
    return Path(__file__).resolve().parents[2] / 'runtime' / 'assets'


def _plugin_assemblies(root: Optional[Path] = None) -> List[Path]:
    base = Path(root) if root is not None else _asset_root()
    if not base.exists():
        return []
    assemblies: List[Path] = []
    for rel in _PLUGIN_ASSET_DIRS:
        directory = base / rel
        if directory.is_dir():
            assemblies.extend(directory.rglob('*.dll'))
    return assemblies


def phonemizer_available(name: str, root: Optional[str | Path] = None) -> bool:
    if not name:
        return False
    if name in BUILTIN_PHONEMIZERS:
        return True
    type_name = name.rsplit('.', 1)[-1]
    for assembly in _plugin_assemblies(Path(root) if root is not None else None):
        try:
            blob = assembly.read_bytes()
        except OSError:
            continue
        if type_name.encode('utf-16-le') in blob or type_name.encode('latin-1') in blob:
            return True
    return False


@dataclass
class VoiceCfg:
    singer: str
    track_name: str = ''
    color: str = 'Blue'
    phonemizer: str = PHONEMIZER_ZH
    voice_color: Optional[int] = None
    color_names: List[str] = field(default_factory=list)
    color_by_dyn: Optional[Tuple[float, int, int]] = None
    volume: float = 0.0
    detune: float = 0.0
    dyn_offset: float = 0.0
    gender: float = 0.0
    breathiness: float = 0.0
    bre_follow: float = 0.0
    tension: float = 0.0
    vibrato_scale: float = 1.0
    vibrato_period: float = 168.0
    vibrato_min_beats: float = 3.0
    vibrato_length: int = 72
    vibrato_in: int = 35
    vibrato_out: int = 25
    vibrato_depth_base: float = 11.0
    vibrato_depth_slope: float = 0.22
    vibrato_max_depth: Optional[int] = None
    breath_limit: Optional[Tuple[float, float]] = None
    release_gap_scale: float = 1.0
    accent_scale: float = 1.0
    attack_boost: float = 0.0
    stress_scale: float = 0.0
    release_scale: float = 1.0
    legato_lift: float = 1.0
    phrase_shape: bool = True
    hum: bool = False
    english_hints: Optional[dict[str, tuple[str, ...]]] = None
    english_pronunciations: Optional[dict[str, tuple[str, ...]]] = None
    mandarin_pronunciations: Optional[dict[str, tuple[str, ...]]] = None
    syllable_pronunciations: Optional[dict[str, tuple[str, ...]]] = None
    word_pronunciations: Optional[dict[str, tuple[str, ...]]] = None


def _t(q: float) -> int:
    return int(round(q * RES))


def merge_ties(notes: List[Note]) -> List[Note]:
    pitched = sorted((n for n in notes if not n.rest), key=lambda n: (n.on, n.midi))
    chord_sizes = Counter((n.staff, n.voice, _t(n.on)) for n in pitched if not n.grace)
    out: List[Note] = []
    tails: Dict[Tuple[int, int, int], Tuple[Note, Note]] = {}
    for n in pitched:
        if n.grace:
            out.append(n)
            continue
        key = (n.staff, n.voice, n.midi)
        previous, attack = tails.get(key, (None, None))
        as_tie = False
        if previous is not None and _t(n.on) == _t(previous.on + previous.dur):
            apparent_tie = (
                bool(n.slur_stop and previous.slur_start == n.slur_stop)
                and chord_sizes[(n.staff, n.voice, _t(previous.on))] == 1
                and chord_sizes[(n.staff, n.voice, _t(n.on))] == 1
                and (not n.lyric or n.lyric in ('-', '＋', '+'))
            )
            as_tie = (previous.tie_start and n.tie_stop) or apparent_tie
        if as_tie:
            shift = n.on - attack.on
            boundary = [(shift, n.dyn_val)] if attack.dyn_points or previous.dyn_end != n.dyn_val else []
            attack.dyn_points = (attack.dyn_points + boundary
                                 + [(shift + q, v) for q, v in n.dyn_points])
            attack.dur = n.on + n.dur - attack.on
            attack.dyn_end = n.dyn_end
            attack.tie_start = n.tie_start
            attack.slur_start = attack.slur_start or n.slur_start
            attack.slur_stop = attack.slur_stop or n.slur_stop
            attack.arts = list(dict.fromkeys(attack.arts + n.arts))
        else:
            attack = replace(n)
            out.append(attack)
        tails[key] = (n, attack)
    return out


def _merge_melisma(notes: List[Note]) -> List[Tuple[Note, List[Note]]]:
    notes = sorted(notes, key=lambda n: n.on)
    groups: List[Tuple[Note, List[Note]]] = []
    for n in notes:
        if groups:
            head, kids = groups[-1]
            last = kids[-1]
            contiguous = (_t(n.on) == _t(last.on + last.dur)
                          and n.staff == last.staff and n.voice == last.voice)
            continuation = (not n.lyric) or n.lyric in ('-', '＋', '+')
            if n.lyric in ('ー', 'ーっ') and any('ぁ' <= c <= 'ヺ' for c in head.lyric):
                continuation = True
            if contiguous and continuation:
                kids.append(n)
                head.slur_stop = head.slur_stop or n.slur_stop
                head.dyn_end = n.dyn_end
                continue
        groups.append((Note(**{**n.__dict__}), [n]))
    return groups


def _grace_pairs(notes: List[Note]) -> Dict[int, List[Note]]:
    gr: Dict[int, List[Note]] = {}
    pending: List[Note] = []
    for n in sorted(notes, key=lambda x: (x.on, 0 if x.grace else 1)):
        if n.grace:
            pending.append(n)
            continue
        if pending:
            gr.setdefault(_t(n.on), []).extend(pending)
            pending = []
    return gr


class Curve:

    def __init__(self, lo: float = -240, hi: float = 120):
        self.xs: List[int] = []
        self.ys: List[float] = []
        self.lo, self.hi = lo, hi

    def add(self, x: int, y: float):
        x = max(0, int(x))
        y = max(self.lo, min(self.hi, float(y)))
        if self.xs and x <= self.xs[-1]:
            if x == self.xs[-1]:
                self.ys[-1] = y
            return
        self.xs.append(x)
        self.ys.append(y)

    def flat(self, x0: int, x1: int, y: float):
        self.add(x0, y)
        self.add(x1, y)

    def __bool__(self) -> bool:
        return len(self.xs) >= 2

    def lines(self, abbr: str, indent: str = '  ') -> List[str]:
        if not self:
            return []
        ys = [int(round(v)) for v in self.ys]
        return [f'{indent}- abbr: {abbr}',
                f'{indent}  xs: [' + ', '.join(str(int(v)) for v in self.xs) + ']',
                f'{indent}  ys: [' + ', '.join(str(v) for v in ys) + ']']


def _note_block(pos: int, dur: int, tone: int, lyric: str, pitch: List[str],
                vib: str) -> List[str]:
    return [
        f'  - position: {pos}',
        f'    duration: {dur}',
        f'    tone: {tone}',
        '    lyric: ' + json.dumps(lyric, ensure_ascii=False),
        '    pitch:',
        '      data:',
        *pitch,
        '    vibrato: ' + vib,
    ]


def _pitch_pts(points: List[Tuple[int, int]], sc: Score, pos: int) -> List[str]:
    start = sc.q2s(pos / RES)
    out = []
    for tick, semitones in points:
        ms = 1000 * (sc.q2s((pos + tick) / RES) - start)
        out.append(f'      - {{x: {ms:.6f}, y: {semitones * 10}, shape: l}}')
    out.append('      snap_first: false')
    return out


def _vibrato(dur: int, midi: int, scale: float, period: float = 168.0,
             moving: bool = False, *, min_beats: float = 3.0, length: int = 72,
             vin: int = 35, vout: int = 25, depth_base: float = 11.0,
             depth_slope: float = 0.22, max_depth: Optional[int] = None) -> str:
    if dur < RES * max(0.0, min_beats) or moving or scale <= 0.01:
        return ('{length: 0, period: 168, depth: 0, in: 10, out: 10, shift: 0, drift: 0, vol_link: 0}')
    ln = min(max(0, int(length)), max(1, dur // 2))
    depth = int(round((depth_base + max(0, midi - 60) * depth_slope) * scale))
    if max_depth is not None:
        depth = min(depth, int(round(max_depth)))
    depth = max(0, depth)
    return (f'{{length: {ln}, period: {int(round(period))}, depth: {depth}, '
            f'in: {int(round(vin))}, out: {int(round(vout))}, '
            f'shift: 0, drift: 0, vol_link: 0}}')


def _dot(dur: int, arts: List[str]) -> int:
    if 'staccatissimo' in arts:
        return min(dur, max(int(dur * 0.30), 55))
    if 'staccato' in arts:
        return min(dur, max(int(dur * 0.52), 70))
    if 'marcato' in arts:
        return min(dur, max(int(dur * 0.80), 80))
    if 'tenuto' in arts:
        return max(1, int(dur * 0.99))
    return dur


def _sung_duration(kids: List[Note]) -> int:
    first, last = kids[0], kids[-1]
    last_pos = _t(last.on)
    last_dur = max(1, _t(last.on + last.dur) - last_pos)
    return last_pos - _t(first.on) + _dot(last_dur, last.arts)


def grace_timing(groups: list[tuple[Note, list[Note]]], graces: dict, slides: dict):
    durations = {}
    ornament_notes = {}
    previous_end = earliest_grace = 0
    previous_pos = None
    for head, kids in groups:
        pos = _t(head.on)
        upcoming = graces.get(pos, [])
        if upcoming:
            space = max(0, pos - earliest_grace)
            grace_length = min(55, space // len(upcoming))
            start = pos - len(upcoming) * grace_length
            if grace_length and previous_pos is not None and start < previous_end:
                durations[previous_pos] = start - previous_pos
            if grace_length:
                ornament_notes[pos] = [(start + i * grace_length, grace_length, note)
                                       for i, note in enumerate(upcoming)]
        durations[pos] = _sung_duration(kids)
        previous_end = pos + durations[pos]
        last = kids[-1]
        tail = previous_end - _t(last.on)
        earliest_grace = previous_end if gliss_key(last) in slides else previous_end - tail // 3
        previous_pos = pos
    return durations, ornament_notes


def _word_continues(head: Note, following: Note) -> bool:
    return (head.syllabic in ('begin', 'middle') or following.syllabic in ('middle', 'end')
            or following.lyric in ('-', '+', '＋'))


_BREATH_MARKS = {'breath-mark', 'caesura'}


def _ensemble_releases(score: Score) -> dict[int, int]:
    tails = {}
    for part in score.parts.values():
        marked = [n for n in part.notes if not n.rest and not n.grace
                  and not _BREATH_MARKS.isdisjoint(n.arts)]
        if not marked:
            continue
        attacks = {(n.staff, n.voice, _t(n.on)) for n in part.notes
                   if not n.rest and not n.grace and not n.tie_stop}
        for n in marked:
            end = _t(n.on + n.dur)
            lane = (part.pid, n.staff, n.voice)
            tails.setdefault(end, {})[lane] = (end - _t(n.on), (n.staff, n.voice, end) in attacks)
    return {end: min(length for length, _ in voices.values())
            for end, voices in tails.items()
            if len(voices) > 1 and any(active for _, active in voices.values())}


def vocal_timing(groups, graces, slides, score: Score, *, release_gap_scale: float = 1.0):
    durations, ornaments = grace_timing(groups, graces, slides)
    tempos = [_t(q) for q, _ in score.tempos]
    releases = _ensemble_releases(score)
    slurs = set()
    for i, (head, kids) in enumerate(groups):
        for note in kids:
            if note.slur_stop:
                slurs.discard(note.slur_stop)
            if note.slur_start and note.slur_start != note.slur_stop:
                slurs.add(note.slur_start)
        last = kids[-1]
        following = groups[i + 1][0] if i + 1 < len(groups) else None
        explicit = not _BREATH_MARKS.isdisjoint(last.arts)
        terminal = head.lyric.rstrip(' ”’"）)').endswith(tuple('。！？；.!?;…'))
        if not (explicit or terminal) or slurs:
            continue
        start, stop = _t(head.on), _t(last.on + last.dur)
        shared_tail = releases.get(stop) if explicit else None
        if following is not None and _t(following.on) == stop:
            if ((last.staff, last.voice) != (following.staff, following.voice)
                    or _word_continues(head, following)):
                continue
        elif shared_tail is None:
            continue
        if (stop in graces or gliss_key(last) in slides
                or not {'staccato', 'staccatissimo', 'marcato'}.isdisjoint(last.arts)):
            continue
        rate = score.tempos[max(0, bisect_right(tempos, stop - 1) - 1)][1] * RES / 60
        tail = shared_tail if shared_tail is not None else stop - _t(last.on)
        if tail < rate * (0.30 if explicit else 0.46):
            continue
        seconds = 0.22 if 'caesura' in last.arts else 0.17 if explicit else 0.135
        requested = round(rate * seconds * max(0.0, release_gap_scale))
        if requested <= 0:
            continue
        gap = min(requested, tail // 3)
        durations[start] = min(durations[start], stop - start - gap)
    return durations, ornaments


def pitch_breakpoints(kids: list[Note], dur: int, slides: dict) -> list[tuple[int, int]]:
    pos, tone = _t(kids[0].on), kids[0].midi
    points = [(0, 0)]
    for note in kids:
        x = _t(note.on) - pos
        y = note.midi - tone
        last_x, last_y = points[-1]
        if x > last_x and y != last_y:
            if x - 1 > last_x:
                points.append((x - 1, last_y))
            points.append((x, y))
        target = slides.get(gliss_key(note))
        if target is not None:
            end = _t(target.on) - pos
            if end > dur:
                raise ValueError(f'm{note.measure} 滑音的终点超出当前音节。')
            if x > points[-1][0]:
                points.append((x, y))
            points.append((end, target.midi - tone))
    if dur > points[-1][0]:
        points.append((dur, points[-1][1]))
    return points


def sung_groups(notes: list[Note]) -> list[tuple[Note, list[Note]]]:
    groups = []
    for head, children in _merge_melisma(notes):
        syllables = head.lyric.split('\u00a0')
        start = _t(head.on)
        ticks = _t(children[0].on + children[0].dur) - start
        if (len(syllables) < 2 or ticks < len(syllables)
                or not all(len(syl) == 1 and '\u4e00' <= syl <= '\u9fff' for syl in syllables)):
            groups.append((head, children))
            continue
        for i, syllable in enumerate(syllables):
            end = i == len(syllables) - 1
            lo = start + round(ticks * i / len(syllables))
            hi = start + round(ticks * (i + 1) / len(syllables))
            attack = replace(head, lyric=syllable, syllabic='single',
                             on=lo / RES, dur=(hi - lo) / RES,
                             arts=children[0].arts if end else [],
                             accent=head.accent if i == 0 else 0,
                             slur_start=head.slur_start if i == 0 else None,
                             slur_stop=head.slur_stop if end else None)
            groups.append((attack, [attack] + (children[1:] if end else [])))
    return groups


def open_vowel(text: str) -> bool:
    return text.strip(' .,!?;:…，。！？；：、()（）').casefold() in {'啊', 'ah', 'aah', 'あ'}


def synthesis_groups(notes, clock, slides, wordless=False):
    result = []
    for head, kids in sung_groups(notes):
        span = clock.q2s(kids[-1].on + kids[-1].dur) - clock.q2s(head.on)
        if (len(kids) < 2 or (len(kids) == 2 and span < 1.5)
                or not (wordless or open_vowel(head.lyric))
                or any(gliss_key(k) in slides for k in kids)):
            result.append((head, kids))
            continue
        for k in kids:
            text = head.lyric if k is kids[-1] else head.lyric.strip(' .,!?;:…，。！？；：、')
            attack = replace(k, lyric=text, syllabic='single')
            result.append((attack, [attack]))
    return result


def _render_lyrics(groups: list[tuple[Note, list[Note]]], phonemizer: str,
                   hints: Optional[dict[str, tuple[str, ...]]] = None,
                   pronunciations: Optional[dict[str, tuple[str, ...]]] = None,
                   mandarin: Optional[dict[str, tuple[str, ...]]] = None, *,
                   wordless: bool = False,
                   syllable_pronunciations: Optional[dict[str, tuple[str, ...]]] = None,
                   languages: Optional[list[str]] = None,
                   diagnostics: Optional[list[str]] = None,
                   word_pronunciations: Optional[dict[str, tuple[str, ...]]] = None) -> list[str]:
    vowel = {PHONEMIZER_EN: 'ah', PHONEMIZER_JA: 'あ'}.get(phonemizer, 'a')
    if wordless:
        return [vowel] * len(groups)
    if phonemizer in WORD_PHONEMIZERS:
        explicit = syllable_pronunciations or {}
        keys = [head.lyric.strip('.,!?;:…').casefold() for head, _ in groups]
        keys = [f'{head.measure}:{key}' if f'{head.measure}:{key}' in explicit else key
                for (head, _), key in zip(groups, keys, strict=True)]
        syllables = [(head.lyric, 'single' if key in explicit else head.syllabic,
                      _t(head.on), _t(head.on) + _sung_duration(kids))
                     for (head, kids), key in zip(groups, keys, strict=True)]
        english = phonemizer == PHONEMIZER_EN
        word_diagnostics: list[str] = []
        rendered = render_words(syllables, english=english, diagnostics=word_diagnostics)
        if diagnostics is not None:
            diagnostics.extend(word_diagnostics)
        words = []
        for part, (head, _) in zip(rendered, groups, strict=True):
            if not part and lyric_language.clean_lyric(head.lyric):
                if diagnostics is not None:
                    diagnostics.append(f'm{head.measure} 歌词 {head.lyric!r} 未生成可唱词，使用占位元音')
                part = vowel
            words.append(part or vowel)
        merged = {}
        strict_hints = False
        if english and hints is not None:
            merged.update(hints)
            strict_hints = True
        if english and pronunciations:
            merged.update(pronunciations)
        if word_pronunciations:
            merged.update(word_pronunciations)
        if merged:
            language = (lyric_language.normalize_language(languages[0]) if languages else 'en')
            words = render_hints(words, merged, strict=strict_hints, language=language or 'en')
        return [f"{text}[{' '.join(explicit[key])}]" if key in explicit else text
                for text, key in zip(words, keys, strict=True)]
    lane_languages = [lyric_language.normalize_language(x) for x in (languages or [])]
    lyrics = [head.lyric or vowel for head, _ in groups]
    if phonemizer == PHONEMIZER_JA:
        return [lyric_language.japanese_lyric(text) or text for text in lyrics]
    if phonemizer == PHONEMIZER_ZH:
        clean = []
        for index, text in enumerate(lyrics):
            base = text.strip('.,!?;:…，。！？；：、') or vowel
            mapped = lyric_language.humming_lyric(base, phonemizer)
            if (not mapped or mapped == base) and lane_languages[index:index + 1] == ['ja']:
                mapped = lyric_language.japanese_lyric(base)
            clean.append(mapped)
        lyrics = clean
    if phonemizer == PHONEMIZER_ZH and mandarin:
        return [f"{text}[{' '.join(mandarin[text])}]" if text in mandarin else text
                for text in lyrics]
    return lyrics


def _shape_phrase_dynamics(dyn: Curve, score: Score, groups: list[tuple[Note, list[Note]]],
                           lyrics: list[str], durations: dict[int, int], *,
                           release_scale: float = 1.0, legato_lift: float = 1.0) -> Curve:
    separators = '。！？；.!?;…'
    detached = {'staccato', 'staccatissimo', 'marcato'}
    tempos = [_t(q) for q, _ in score.tempos]
    offsets = {}
    release_scale = max(0.0, float(release_scale))
    legato_lift = max(0.0, float(legato_lift))

    def ticks(seconds, position):
        bpm = score.tempos[max(0, bisect_right(tempos, position) - 1)][1]
        return max(1, round(seconds * bpm * RES / 60))

    for index, (head, children) in enumerate(groups):
        tail = children[-1]
        start = _t(head.on)
        length = durations[start]
        end = start + length
        following = groups[index + 1][0] if index + 1 < len(groups) else None
        next_pos = _t(following.on) if following is not None else None
        same_voice = following is not None and (following.staff, following.voice) == (tail.staff, tail.voice)
        final_text = tail.lyric if tail.lyric not in ('', '-', '+', '＋') else head.lyric
        marked = (tail.fermata or tail.lyric.endswith('っ') or not _BREATH_MARKS.isdisjoint(tail.arts)
                  or final_text.rstrip('”’"\'）)').endswith(tuple(separators)))
        is_detached = not detached.isdisjoint(tail.arts)
        gap = next_pos - end if next_pos is not None else None

        if (marked or gap is None or gap >= ticks(0.065, end)) and not is_detached:
            if length < ticks(0.19, end):
                continue
            lead = min(length // 3, ticks(0.16, end))
            offsets[end - lead] = 0
            if gap is None or gap >= ticks(0.055, end):
                offsets[end - lead // 2] = -7 * release_scale
                offsets[end] = -24 * release_scale
                return_to_level = ticks(0.035, end)
                if gap is not None:
                    return_to_level = min(return_to_level, gap // 2)
                offsets[end + return_to_level] = 0
            else:
                offsets[end - min(lead // 2, ticks(0.027, end))] = -13 * release_scale
                offsets[end] = 0
        elif (gap == 0 and same_voice and not marked and not is_detached and not following.accent
              and detached.isdisjoint(following.arts)):
            legato = head.slur_start or following.slur_stop or lyrics[index + 1].startswith('+')
            before = min(length // 4, ticks(0.035, end))
            after = min(_t(following.dur) // 4, ticks(0.035, end))
            if before >= 5 and after >= 5:
                offsets[end - before] = 0
                offsets[end] = (6 if legato else 3) * legato_lift
                offsets[end + after] = 0

    if not offsets:
        return dyn

    def interpolate(xs, ys, position):
        index = bisect_right(xs, position) - 1
        if index < 0:
            return ys[0]
        if index == len(xs) - 1:
            return ys[-1]
        return ys[index] + (ys[index + 1] - ys[index]) * (position - xs[index]) / (xs[index + 1] - xs[index])

    positions = sorted(offsets)
    values = [offsets[pos] for pos in positions]
    shaped = Curve(dyn.lo, dyn.hi)
    for pos in sorted(set(dyn.xs).union(positions)):
        shaped.add(pos, interpolate(dyn.xs, dyn.ys, pos) + interpolate(positions, values, pos))
    return shaped


def _stressed_keys(part: Part, staff: Optional[int] = None) -> set[tuple[int, int, int]]:
    from . import phonology

    out: set[tuple[int, int, int]] = set()
    for entries in lyric_language.reconstruct_words(part.notes).values():
        for word, notes in entries:
            if not word or lyric_language.is_nonlexical(word) or not notes:
                continue
            code = lyric_language.normalize_language(
                getattr(notes[0], 'language', '') or getattr(part, 'lyric_language', ''))
            if code in ('zh', 'ja', 'ko', 'yue') or code not in phonology.LANGUAGE_PROFILES:
                continue
            sylls = phonology.syllables(word, code)
            if not sylls:
                continue
            stress = phonology.stress_index(word, code, len(sylls))
            ordered = sorted(notes, key=lambda n: (n.on, n.midi if n.midi is not None else 0))
            if len(ordered) == 1:
                target = ordered[0]
            else:
                if len(sylls) <= 1:
                    idx = 0
                elif len(ordered) == len(sylls):
                    idx = stress
                else:
                    idx = min(len(ordered) - 1,
                              round(stress * (len(ordered) - 1) / max(1, len(sylls) - 1)))
                target = ordered[idx]
            if staff is not None and target.staff != staff:
                continue
            if target.midi is not None:
                out.add((target.staff, _t(target.on), target.midi))
    return out


def build(part: Part, sc: Score, cfg: VoiceCfg, staff: Optional[int] = None,
          name: str = '', log=None, diagnostics: Optional[list[str]] = None) -> str:
    sc = replace(sc, tempos=[(_t(q) / RES, bpm) for q, bpm in sc.tempos])
    raw = merge_ties(part.voiced(staff))
    slides = gliss_spans([n for n in part.notes if staff is None or n.staff == staff])
    graces = _grace_pairs(raw)
    groups = synthesis_groups([n for n in raw if not n.grace], sc, slides, part.wordless)
    if not groups:
        raise ValueError(f'{part.pid} 没有可唱音符')
    durations, ornaments = vocal_timing(groups, graces, slides, sc,
                                        release_gap_scale=cfg.release_gap_scale)
    stressed = _stressed_keys(part, staff) if cfg.stress_scale > 0 else set()
    breath_limit = cfg.breath_limit

    def breath_value(value: float) -> float:
        if breath_limit:
            return max(breath_limit[0], min(breath_limit[1], value))
        return value

    end_tick = max(_t(n.on + n.dur) for n in raw) + RES * 2
    dur_tick = end_tick + RES

    lines = [
        f'name: {name or part.name}',
        "comment: ''",
        'output_dir: Vocal',
        'cache_dir: UCache',
        'ustx_version: 0.9',
        'exp_selectors: [dyn, pitd, clr, eng, vel, vol, atk, dec, gen, bre, ten, voi]',
        'exp_primary: 0',
        'exp_secondary: 1',
        'key: 0',
        'time_signatures:',
    ]
    for bar, num, den in sc.time_sigs:
        lines.append(f'- {{bar_position: {bar}, beat_per_bar: {num}, beat_unit: {den}}}')
    lines += [
        'tempos:',
    ]
    for q, bpm in sc.tempos:
        lines.append(f'- {{position: {_t(q)}, bpm: {float(bpm)}}}')

    lines += [
        'tracks:',
        f'- singer: {cfg.singer}',
        f'  phonemizer: {cfg.phonemizer}',
        '  renderer: DIFFSINGER',
        f'  track_name: {cfg.track_name or name or part.name}',
        f'  track_color: {cfg.color}',
        '  mute: false',
        '  solo: false',
        f'  volume: {cfg.volume}',
        '  voice_color_names: [' + ', '.join(
            f'"{n}"' for n in cfg.color_names) + ']',
        'voice_parts:',
        f'- name: {name or part.name}',
        '  track_no: 0',
        '  position: 0',
        f'  duration: {dur_tick}',
        '  notes:',
    ]

    dyn = Curve()
    clr = Curve(0, 20)
    bre = Curve(-100, 100)
    prev_end_tick: Optional[int] = None
    slur_open = False
    n_breath = 0

    lyrics = _render_lyrics(groups, cfg.phonemizer, cfg.english_hints,
                            cfg.english_pronunciations, cfg.mandarin_pronunciations,
                            wordless=part.wordless, syllable_pronunciations=cfg.syllable_pronunciations,
                            languages=[lyric_language.normalize_language(head.language) for head, _ in groups],
                            diagnostics=diagnostics, word_pronunciations=cfg.word_pronunciations)
    for index, ((head, kids), sung_lyric) in enumerate(zip(groups, lyrics)):
        pos = _t(head.on)
        dur = durations[pos]
        tone = head.midi
        grace_notes = ornaments.get(pos, [])

        if (cfg.hum and prev_end_tick is not None and not slur_open
                and not _word_continues(groups[index - 1][0], head)):
            breath_end = grace_notes[0][0] if grace_notes else pos
            previous = groups[index - 1][1][-1]
            gap = breath_end - _t(previous.on + previous.dur)
            bpm = next((b for q, b in reversed(sc.tempos) if _t(q) < breath_end), sc.tempos[0][1])
            rate = bpm * RES / 60
            if gap >= round(0.32 * rate):
                ap_dur = min(round(gap * 0.55), round(0.22 * rate))
                ap_pos = breath_end - ap_dur
                if ap_pos > prev_end_tick:
                    lines += _note_block(ap_pos, ap_dur, tone, 'AP',
                                         _pitch_pts([(0, 0), (ap_dur, 0)], sc, ap_pos),
                                         '{length: 0, period: 168, depth: 0, in: 10, out: 10, shift: 0, drift: 0, vol_link: 0}')
                    n_breath += 1

        for gp, gd, g in grace_notes:
            grace_lyric = g.lyric or (sung_lyric if cfg.phonemizer == PHONEMIZER_ZH else head.lyric)
            lines += _note_block(gp, gd, g.midi or tone, grace_lyric,
                                 _pitch_pts([(0, 0), (gd, 0)], sc, gp),
                                 '{length: 0, period: 168, depth: 0, in: 10, out: 10, shift: 0, drift: 0, vol_link: 0}')

        pts = pitch_breakpoints(kids, dur, slides)
        lines += _note_block(pos, dur, tone, sung_lyric,
                             _pitch_pts(pts, sc, pos),
                             _vibrato(dur, tone, cfg.vibrato_scale,
                                      cfg.vibrato_period,
                                      moving=len(kids) > 1 or len(pts) > 2 or pts[-1][1] != 0,
                                      min_beats=cfg.vibrato_min_beats,
                                      length=cfg.vibrato_length,
                                      vin=cfg.vibrato_in, vout=cfg.vibrato_out,
                                      depth_base=cfg.vibrato_depth_base,
                                      depth_slope=cfg.vibrato_depth_slope,
                                      max_depth=cfg.vibrato_max_depth))

        base = head.dyn_val + cfg.dyn_offset
        end = head.dyn_end + cfg.dyn_offset
        sweep = (abs(end - base) >= 3 or any(k.dyn_points for k in kids)
                 or any(abs(k.dyn_val - head.dyn_val) >= 3 for k in kids[1:]))
        if cfg.color_by_dyn:
            thr, lo_c, hi_c = cfg.color_by_dyn
            clr.add(pos, lo_c if base < thr else hi_c)
        if cfg.bre_follow:
            bre.add(pos, breath_value(-cfg.bre_follow * base + cfg.breathiness))
        stressed_here = (head.staff, _t(head.on), head.midi) in stressed
        if head.accent > 0:
            dyn.add(pos - 8, base)
            dyn.add(pos + 6, base + 26 * head.accent * cfg.accent_scale + cfg.attack_boost)
            dyn.add(pos + 70, base + 6 * head.accent * cfg.accent_scale)
        elif stressed_here:
            dyn.add(pos - 8, base)
            dyn.add(pos + 6, base + cfg.stress_scale + cfg.attack_boost)
            dyn.add(pos + 70, base + cfg.stress_scale * 0.25)
        elif cfg.attack_boost:
            dyn.add(pos - 8, base)
            dyn.add(pos + 6, base + cfg.attack_boost)
            dyn.add(pos + 48, base)
        else:
            dyn.add(pos, base)
        if sweep:
            for i, child in enumerate(kids):
                if i:
                    dyn.add(_t(child.on), child.dyn_val + cfg.dyn_offset)
                for q, level in child.dyn_points:
                    point = _t(child.on + q)
                    if point < pos + dur:
                        dyn.add(point, level + cfg.dyn_offset)
            dyn.add(pos + dur, end)
            if cfg.bre_follow:
                bre.add(pos + dur, breath_value(-cfg.bre_follow * end + cfg.breathiness))
        elif dur >= 4 * RES:
            dyn.add(pos + int(dur * 0.42), base + 7)
            dyn.add(pos + dur - 30, base + 2)

        prev_end_tick = pos + dur
        if head.slur_start:
            slur_open = True
        if head.slur_stop:
            slur_open = False

    if log and n_breath:
        log(f'  换气 {n_breath} 处')

    dyn.add(dur_tick, dyn.ys[-1] if dyn.ys else 0)
    if cfg.phrase_shape:
        dyn = _shape_phrase_dynamics(dyn, sc, groups, lyrics, durations,
                                     release_scale=cfg.release_scale,
                                     legato_lift=cfg.legato_lift)
    curves: List[str] = []
    curves += dyn.lines('dyn')

    if abs(cfg.detune) > 0.01:
        c = Curve(-1200, 1200)
        c.flat(0, dur_tick, cfg.detune)
        curves += c.lines('pitd')
    if abs(cfg.gender) > 0.01:
        c = Curve(-100, 100)
        c.flat(0, dur_tick, cfg.gender)
        curves += c.lines('gen')
    if abs(cfg.breathiness) > 0.01 and not cfg.bre_follow:
        c = Curve(-100, 100)
        c.flat(0, dur_tick, breath_value(cfg.breathiness))
        curves += c.lines('bre')
    elif cfg.bre_follow:
        if len(bre.xs) == 1:
            bre.add(dur_tick, bre.ys[0])
        elif not bre.xs:
            bre.flat(0, dur_tick, breath_value(cfg.breathiness))
        else:
            bre.add(dur_tick, bre.ys[-1])
        curves += bre.lines('bre')
    if abs(cfg.tension) > 0.01:
        c = Curve(-100, 100)
        c.flat(0, dur_tick, cfg.tension)
        curves += c.lines('ten')
    if cfg.voice_color is not None:
        c = Curve(0, 20)
        c.flat(0, dur_tick, cfg.voice_color)
        curves += c.lines('clr')
    elif cfg.color_by_dyn:
        if not clr.xs:
            clr.flat(0, dur_tick, cfg.color_by_dyn[2])
        if len(clr.xs) == 1:
            clr.add(dur_tick, clr.ys[0])
        else:
            clr.add(dur_tick, clr.ys[-1])
        curves += clr.lines('clr')

    if curves:
        lines.append('  curves:')
        lines += curves

    return '\n'.join(lines) + '\n'
