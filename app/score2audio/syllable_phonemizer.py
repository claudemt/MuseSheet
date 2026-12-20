from __future__ import annotations

import dataclasses
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import language as lyric_language


LanguageResolver = Callable[[str], Optional[str]]
WordLevelChecker = Callable[[str], bool]


@dataclasses.dataclass
class Syllable:

    note: Any
    lyric: str
    language: str
    syllabic: str
    on: float
    dur: float
    measure: int
    grace: bool
    tie_start: bool
    tie_stop: bool
    humming: bool
    attached: List[Any] = dataclasses.field(default_factory=list)
    flags: List[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'note_id': id(self.note),
            'lyric': self.lyric,
            'language': self.language,
            'syllabic': self.syllabic,
            'on': self.on,
            'dur': self.dur,
            'measure': self.measure,
            'grace': self.grace,
            'humming': self.humming,
            'flags': list(self.flags),
            'attached_ids': [id(n) for n in self.attached],
        }


@dataclasses.dataclass
class Segment:

    language: str
    phonemizer: str
    notes: List[Any]
    syllables: List[str]
    strategy: str
    word_level: bool
    diagnostics: List[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'language': self.language,
            'phonemizer': self.phonemizer,
            'note_ids': [id(n) for n in self.notes],
            'syllables': list(self.syllables),
            'strategy': self.strategy,
            'word_level': self.word_level,
            'diagnostics': list(self.diagnostics),
        }


@dataclasses.dataclass
class WordPlan:

    word: str
    lane: Tuple[int, int]
    syllables: List[Syllable]
    segments: List[Segment]
    mixed: bool
    diagnostics: List[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'word': self.word,
            'lane': list(self.lane),
            'syllables': [s.to_dict() for s in self.syllables],
            'segments': [s.to_dict() for s in self.segments],
            'mixed': self.mixed,
            'diagnostics': list(self.diagnostics),
        }


@dataclasses.dataclass
class Segmentation:

    word: str
    syllables: List[Syllable]
    segments: List[Segment]
    mixed: bool
    diagnostics: List[str] = dataclasses.field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'word': self.word,
            'syllables': [s.to_dict() for s in self.syllables],
            'segments': [s.to_dict() for s in self.segments],
            'mixed': self.mixed,
            'diagnostics': list(self.diagnostics),
        }


@dataclasses.dataclass
class PartReport:

    pid: str
    plans: List[WordPlan]
    diagnostics: List[str]
    summary: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            'pid': self.pid,
            'plans': [p.to_dict() for p in self.plans],
            'diagnostics': list(self.diagnostics),
            'summary': dict(self.summary),
        }


def _resolve_default(code: str) -> Optional[str]:
    if not code:
        return None
    from .ustx import LANGUAGE_PHONEMIZERS

    return LANGUAGE_PHONEMIZERS.get(code)


def _is_word_level_default(phonemizer: str) -> bool:
    if not phonemizer:
        return False
    from .ustx import WORD_PHONEMIZERS

    return phonemizer in WORD_PHONEMIZERS


def _clean(text: Any) -> str:
    return lyric_language.clean_lyric(text) if text is not None else ''


def _lookup_pronunciation(pronunciations: Optional[Dict[str, Any]],
                          word: str, language: str) -> Optional[Any]:
    if not pronunciations:
        return None
    low = word.casefold()
    if low in pronunciations:
        return pronunciations[low]
    for group_key, group in pronunciations.items():
        if not isinstance(group, dict):
            continue
        if language and lyric_language.normalize_language(str(group_key)) != language:
            continue
        if low in group:
            return group[low]
    return None


def _build_syllables(notes: Sequence[Any], default_language: str
                     ) -> Tuple[List[Syllable], List[str]]:
    syllables: List[Syllable] = []
    diagnostics: List[str] = []
    pending_graces: List[Any] = []
    prev: Optional[Syllable] = None

    for note in notes:
        lyric = _clean(getattr(note, 'lyric', ''))
        if getattr(note, 'rest', False):
            continue
        if not lyric:
            if prev is not None:
                prev.attached.append(note)
            continue
        if getattr(note, 'grace', False):
            pending_graces.append(note)
            continue

        raw_code = lyric_language.normalize_language(getattr(note, 'language', ''))
        code = raw_code or lyric_language.normalize_language(default_language)
        flags: List[str] = []
        if not raw_code:
            flags.append('unresolved-language')
        attached = list(pending_graces)
        if attached:
            flags.append('grace-attached')

        if getattr(note, 'tie_stop', False) and prev is not None:
            prev.attached.append(note)
            continue

        syllable = Syllable(
            note=note,
            lyric=lyric,
            language=code,
            syllabic=getattr(note, 'syllabic', 'single') or 'single',
            on=float(getattr(note, 'on', 0.0) or 0.0),
            dur=float(getattr(note, 'dur', 0.0) or 0.0),
            measure=int(getattr(note, 'measure', 0) or 0),
            grace=bool(getattr(note, 'grace', False)),
            tie_start=bool(getattr(note, 'tie_start', False)),
            tie_stop=bool(getattr(note, 'tie_stop', False)),
            humming=bool(getattr(note, 'humming', False)),
            attached=attached,
            flags=flags,
        )
        pending_graces = []
        syllables.append(syllable)
        prev = syllable

    if pending_graces:
        diagnostics.append('grace-note-without-attack: 前置 grace 音没有后续主音，已忽略')
    return syllables, diagnostics


def split_word_by_language(
    notes: Sequence[Any],
    *,
    word_text: str = '',
    default_language: str = '',
    language_resolver: Optional[LanguageResolver] = None,
    pronunciations: Optional[Dict[str, Any]] = None,
    is_word_level: Optional[WordLevelChecker] = None,
) -> Segmentation:
    resolver: LanguageResolver = language_resolver or _resolve_default
    word_level_fn: WordLevelChecker = is_word_level or _is_word_level_default

    notes = list(notes)
    composed = ''.join(_clean(getattr(n, 'lyric', '')) for n in notes)
    word = _clean(word_text) or composed
    syllables, diagnostics = _build_syllables(notes, default_language)

    if not syllables:
        diagnostics.append('empty-word: 无有效歌词音节')
        return Segmentation(word=word, syllables=[], segments=[],
                            mixed=False, diagnostics=diagnostics)

    present_languages = {s.language for s in syllables}
    mixed = len(present_languages) > 1

    registered = _lookup_pronunciation(pronunciations, word, syllables[0].language)
    if registered is not None:
        phonemizer = resolver(syllables[0].language) or ''
        seg = Segment(
            language=syllables[0].language,
            phonemizer=phonemizer,
            notes=[n for s in syllables for n in ([s.note] + s.attached)],
            syllables=[s.lyric for s in syllables],
            strategy='registered-whole',
            word_level=True,
            diagnostics=[
                'registered-whole: 整词发音已登记，保留整词渲染；若词内跨语言，'
                '非主语言音节按主语言音素器规则发音，可能与目标语言咬字有偏差',
            ],
        )
        if mixed:
            diagnostics.append('mixed-language-word')
        return Segmentation(word=word, syllables=syllables, segments=[seg],
                            mixed=mixed, diagnostics=diagnostics)

    runs: List[Tuple[str, List[Syllable]]] = []
    for syl in syllables:
        if runs and runs[-1][0] == syl.language:
            runs[-1][1].append(syl)
        else:
            runs.append((syl.language, [syl]))

    segments: List[Segment] = []
    for lang, run in runs:
        phonemizer = resolver(lang) or ''
        wl = word_level_fn(phonemizer)
        seg_diag: List[str] = []
        if not phonemizer:
            seg_diag.append('no-phonemizer: 语言无内置音素器映射，解析阶段将告警回退')
        if wl and mixed:
            seg_diag.append(
                'cross-lingual-fallback: 词级音素器不能跨语言共享整词发音，'
                '本段按音节段回退渲染，不做整词 G2P')
        strategy = 'word-level' if wl and not mixed else (
            'syllable-level' if not wl else 'cross-lingual-fallback')
        segments.append(Segment(
            language=lang,
            phonemizer=phonemizer,
            notes=[n for s in run for n in ([s.note] + s.attached)],
            syllables=[s.lyric for s in run],
            strategy=strategy,
            word_level=wl,
            diagnostics=seg_diag,
        ))

    if mixed:
        diagnostics.append('mixed-language-word')
    if len(present_languages) >= 3:
        diagnostics.append('multi-language-word: 词内出现三种及以上语言，逐段回退渲染')

    return Segmentation(word=word, syllables=syllables, segments=segments,
                        mixed=mixed, diagnostics=diagnostics)


def plan_part_syllable_languages(
    part: Any,
    *,
    language_resolver: Optional[LanguageResolver] = None,
    pronunciations: Optional[Dict[str, Any]] = None,
    is_word_level: Optional[WordLevelChecker] = None,
) -> PartReport:
    notes = list(getattr(part, 'notes', []) or [])
    grouped = lyric_language.reconstruct_words(notes)
    default_language = lyric_language.normalize_language(getattr(part, 'lyric_language', ''))

    plans: List[WordPlan] = []
    diagnostics: List[str] = []
    for lane, entries in grouped.items():
        for word, word_notes in entries:
            seg = split_word_by_language(
                word_notes,
                word_text=word,
                default_language=default_language,
                language_resolver=language_resolver,
                pronunciations=pronunciations,
                is_word_level=is_word_level,
            )
            plans.append(WordPlan(
                word=word,
                lane=lane,
                syllables=seg.syllables,
                segments=seg.segments,
                mixed=seg.mixed,
                diagnostics=seg.diagnostics,
            ))
            diagnostics.extend(seg.diagnostics)

    summary = {
        'words': len(plans),
        'mixed_words': sum(1 for p in plans if p.mixed),
        'segments': sum(len(p.segments) for p in plans),
        'languages': sorted({s.language for p in plans for s in p.segments if s.language}),
        'registered': sum(1 for p in plans for s in p.segments
                           if s.strategy == 'registered-whole'),
        'unresolved': sum(1 for p in plans for s in p.syllables
                           if 'unresolved-language' in s.flags),
        'cross_lingual_fallback': sum(
            1 for p in plans for s in p.segments
            if s.strategy == 'cross-lingual-fallback'),
    }
    return PartReport(pid=getattr(part, 'pid', '') or '', plans=plans,
                      diagnostics=diagnostics, summary=summary)


def segment_map(report: PartReport) -> Dict[int, Dict[str, Any]]:
    out: Dict[int, Dict[str, Any]] = {}
    for plan in report.plans:
        for index, seg in enumerate(plan.segments):
            info = {
                'word': plan.word,
                'lane': list(plan.lane),
                'segment': index,
                'language': seg.language,
                'phonemizer': seg.phonemizer,
                'strategy': seg.strategy,
                'word_level': seg.word_level,
            }
            for note in seg.notes:
                out[id(note)] = dict(info)
    return out
