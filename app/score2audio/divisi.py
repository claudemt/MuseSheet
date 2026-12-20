from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import replace
import re

from .score import Note, Part, Score
from .ustx import _t


def _source_notes(score: Score, part: Part):
    occurrences = Counter()
    for note in part.notes:
        if note.rest and not note.unpitched:
            continue
        played = bisect_right(score.play_bars, note.on + 1e-8) - 1
        if played > 0 and score.order[played] != note.measure - 1:
            if abs(score.play_bars[played] - note.on) < 1e-8:
                played -= 1
        if played < 0 or score.order[played] != note.measure - 1:
            raise ValueError(f'{part.pid} m{note.measure} 的演唱音符离开其原小节，无法对应分谱')
        coordinate = (note.measure, _t(note.on - score.play_bars[played]),
                      note.staff, note.voice, note.midi)
        visit = (played, *coordinate)
        occurrences[visit] += 1
        yield (*coordinate, occurrences[visit]), note


def _check_ties(part: Part, assigned: list[tuple[str, Note]]) -> None:
    ends, starts = defaultdict(Counter), defaultdict(Counter)
    for lane, note in assigned:
        key = (note.staff, note.voice, note.midi)
        if note.tie_start:
            starts[(*key, _t(note.on + note.dur))][lane] += 1
        if note.tie_stop:
            ends[(*key, _t(note.on))][lane] += 1
    for key in starts.keys() & ends.keys():
        start, stop = starts[key], ends[key]
        if start.total() == stop.total() and start != stop:
            _, _, midi, tick = key
            raise ValueError(f'{part.pid} MIDI {midi} 的延音线在播放 tick {tick} 被分到不同演唱轨')


def _split(score: Score, part: Part, settings: dict) -> dict[str, Part]:
    lanes = settings.get('lanes', {})
    if not lanes:
        raise ValueError(f'{part.pid} 的演唱轨配置为空')
    defaults = {}
    for lane, spec in lanes.items():
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9-]*', lane) or not spec.get('name'):
            raise ValueError(f'{part.pid} 的演唱轨需有合法 ID 和声部名：{lane!r}')
        for raw_voice in spec.get('voices', []):
            voice = tuple(raw_voice)
            if len(voice) != 2 or voice in defaults:
                raise ValueError(f'{part.pid} 原谱表声部 {voice} 的默认演唱轨不唯一')
            defaults[voice] = lane

    overrides = {}
    for row in settings.get('notes', []):
        if len(row) not in (7, 8, 9) or row[6] not in lanes:
            raise ValueError(f'{part.pid} 的逐音分谱目标未定义：{row!r}')
        key = tuple(row[:6])
        numbers = (*key[:4], key[-1])
        if (not all(type(value) is int for value in numbers)
                or (key[4] is not None and type(key[4]) is not int) or key in overrides):
            raise ValueError(f'{part.pid} 的逐音分谱坐标无效或重复：{key!r}')
        overrides[key] = row[6:]

    notes = {lane: [] for lane in lanes}
    assigned = []
    used = set()
    unpitched_unison = {}
    for row in settings.get('unpitched_unison', []):
        if len(row) != 7 or row[6] not in lanes or row[4] is not None:
            raise ValueError(f'{part.pid} 的共同说白坐标或目标演唱轨无效：{row!r}')
        key = tuple(row[:6])
        if not all(type(value) is int for value in (*key[:4], key[-1])):
            raise ValueError(f'{part.pid} 的共同说白坐标无效：{key!r}')
        targets = unpitched_unison.setdefault(key, set())
        if row[6] in targets:
            raise ValueError(f'{part.pid} 的共同说白演唱轨重复：{row!r}')
        targets.add(row[6])
    copied = []
    used_unison = set()
    for key, note in _source_notes(score, part):
        target = overrides.get(key)
        if target:
            lane, *lyric_settings = target
            used.add(key)
        else:
            lane = defaults.get((note.staff, note.voice))
            lyric_settings = []
        if lane is None:
            raise ValueError(f'{part.pid} 有未分配的演唱音符：{key!r}')
        lyric = note.lyric
        syllabic = note.syllabic
        if lyric_settings:
            if note.unpitched:
                raise ValueError(f'{part.pid} {key!r} 的无定音发声应先用 rhythmic_voice 配置确认')
            reviewed = lyric_settings[0]
            if not isinstance(reviewed, str) or (lyric and lyric != reviewed):
                raise ValueError(f'{part.pid} {key!r} 的分谱歌词与原词不符')
            lyric = reviewed
            if len(lyric_settings) == 2:
                syllabic = lyric_settings[1]
                if syllabic not in ('single', 'begin', 'middle', 'end'):
                    raise ValueError(f'{part.pid} {key!r} 的分谱词位无效：{syllabic!r}')
        if note.unpitched:
            normalized = replace(note, staff=1, voice=1)
        else:
            normalized = replace(note, staff=1, voice=1, lyric=lyric, syllabic=syllabic)
            assigned.append((lane, note))
        notes[lane].append(normalized)
        if key in unpitched_unison:
            targets = unpitched_unison[key]
            if not note.unpitched or note.grace or not note.lyric or note.dur <= 0 or lane in targets:
                raise ValueError(f'{part.pid} 的共同说白无法复制：{key!r}')
            copied.extend((target, normalized) for target in sorted(targets))
            used_unison.add(key)

    if stale := overrides.keys() - used:
        raise ValueError(f'{part.pid} 的逐音分谱坐标对应不到乐谱：{sorted(stale)[:4]}')
    if stale := unpitched_unison.keys() - used_unison:
        raise ValueError(f'{part.pid} 的共同说白坐标对应不到乐谱：{sorted(stale)[:4]}')
    for lane, note in copied:
        if any((old.unpitched or not old.rest) and not old.grace
               and old.on < note.on + note.dur - 1e-8 and note.on < old.on + old.dur - 1e-8
               for old in notes[lane]):
            raise ValueError(f'{part.pid} m{note.measure} 的共同说白与 {lane} 已有发声重叠')
        notes[lane].append(note)
    for lane in {lane for lane, _ in copied}:
        notes[lane].sort(key=lambda note: note.on)
    _check_ties(part, assigned)
    for lane, line in notes.items():
        if not any(not note.rest and not note.grace for note in line):
            raise ValueError(f'{part.pid} 的演唱轨 {lane} 没有可唱音符')
    return {lane: replace(part, pid=lane, name=lanes[lane]['name'], notes=line, staves=1)
            for lane, line in notes.items()}


def apply_divisi(score: Score, settings: dict) -> Score:
    if not settings:
        return score
    if missing := settings.keys() - score.parts.keys():
        raise ValueError(f'分谱声部不在权威谱：{sorted(missing)}')
    parts = {}
    for pid, part in score.parts.items():
        replacement = _split(score, part, settings[pid]) if pid in settings else {pid: part}
        conflicts = replacement.keys() & (parts.keys() | (score.parts.keys() - {pid}))
        if conflicts:
            raise ValueError(f'分谱 ID 与其它已有声部重复：{sorted(conflicts)}')
        parts.update(replacement)
    return replace(score, parts=parts)


def apply_detected_languages(score: Score, log=None) -> Score:
    from . import language as lyric_language
    from .ustx import LANGUAGE_PHONEMIZERS

    parts = dict(score.parts)
    for pid, part in list(score.parts.items()):
        if part.source_pid:
            continue
        if not any(lyric_language.clean_lyric(n.lyric) and not n.humming for n in part.notes):
            continue
        if any(not lyric_language.normalize_language(n.language) for n in part.notes
               if lyric_language.clean_lyric(n.lyric)):
            lyric_language.annotate_notes(part.notes)
        dominant = lyric_language.normalize_language(part.lyric_language)
        if not dominant:
            counts = Counter(lyric_language.normalize_language(n.language)
                             for n in part.notes
                             if lyric_language.clean_lyric(n.lyric) and not n.humming
                             and lyric_language.normalize_language(n.language))
            dominant = counts.most_common(1)[0][0] if counts else ''
        if not dominant:
            continue
        present: list[str] = []
        for note in part.notes:
            if not lyric_language.clean_lyric(note.lyric) or note.humming:
                continue
            code = lyric_language.normalize_language(note.language)
            if code and code not in present:
                present.append(code)
        present.sort(key=lambda code: code != dominant)
        if len(present) <= 1:
            if part.lyric_language != dominant:
                parts[pid] = replace(part, lyric_language=dominant)
            continue
        for code in present:
            if code not in LANGUAGE_PHONEMIZERS:
                raise ValueError(f'{pid} 的唱词语言 {code} 没有对应的音素器')
        lanes = defaultdict(list)
        assigned = []
        for _, note in _source_notes(score, part):
            code = lyric_language.normalize_language(note.language) or dominant
            lane = pid if code == dominant else f'{pid}_{code}'
            lanes[lane].append(note)
            if not note.rest:
                assigned.append((lane, note))
        _check_ties(part, assigned)
        replacement = {}
        for lane, notes in lanes.items():
            if lane != pid and not any(not n.rest and not n.grace for n in notes):
                continue
            if lane != pid and lane in parts:
                raise ValueError(f'{pid} 的自动语言分轨 {lane} 与已有声部重名')
            code = dominant if lane == pid else lane.rsplit('_', 1)[-1]
            replacement[lane] = replace(
                part, pid=lane, notes=notes, lyric_language=code,
                source_pid=part.source_pid or pid)
        parts.update(replacement)
        parts.pop(pid, None) if pid not in replacement else None
        if log:
            ordered = sorted(replacement.items(), key=lambda item: item[0] != pid)
            log(f'自动语言分轨 {pid} -> ' + ', '.join(f'{k}({v.lyric_language})'
                                                   for k, v in ordered))
    return replace(score, parts=parts)


def _part_pronunciations(part: Part, pronunciations) -> dict:
    if not isinstance(pronunciations, dict) or not pronunciations:
        return {}
    fields = ('pronunciations', 'english_pronunciations', 'mandarin_pronunciations')
    if not any(key in pronunciations for key in fields):
        return pronunciations
    merged: dict = {}
    for field in fields:
        table = pronunciations.get(field) or {}
        if not isinstance(table, dict):
            continue
        entry = table.get(part.pid) or table.get(part.source_pid)
        if isinstance(entry, dict):
            merged.update(entry)
    return merged


def apply_note_language_lanes(score: Score, log=None, *, pronunciations=None) -> Score:
    from . import language as lyric_language
    from . import syllable_phonemizer
    from .ustx import LANGUAGE_PHONEMIZERS

    parts = dict(score.parts)
    by_source: dict[str, list] = defaultdict(list)
    for part in score.parts.values():
        by_source[part.source_pid or part.pid].append(part)
    for pid, part in list(score.parts.items()):
        source = part.source_pid or pid
        if any(sib.pid != pid and sib.lyric_language
               and sib.lyric_language != part.lyric_language
               for sib in by_source.get(source, [])):
            continue

        def code_of(note: Note) -> str:
            code = lyric_language.normalize_language(note.language)
            if not code:
                code = lyric_language.normalize_language(part.lyric_language)
            return code

        voiced = [n for n in part.notes if lyric_language.clean_lyric(n.lyric) and not n.humming]
        if not voiced:
            continue
        counts = Counter(code_of(n) or '' for n in voiced)
        dominant = lyric_language.normalize_language(part.lyric_language)
        if not dominant:
            dominant = counts.most_common(1)[0][0] if counts else ''
        present = sorted({code for code in counts if code})
        if len(present) <= 1:
            continue

        for code in present:
            if code not in LANGUAGE_PHONEMIZERS and log:
                log(f'{pid} 的唱词语言 {code} 没有内置音素器，解析阶段将回退')

        syllable_report = syllable_phonemizer.plan_part_syllable_languages(
            part, pronunciations=_part_pronunciations(part, pronunciations))
        registered_ids: set[int] = set()
        mixed_words: list[str] = []
        for plan in syllable_report.plans:
            if not plan.mixed:
                continue
            strategies = {seg.strategy for seg in plan.segments}
            word_langs = '/'.join(seg.language for seg in plan.segments)
            mixed_words.append(f'{plan.word}({word_langs})')
            if 'registered-whole' in strategies:
                for seg in plan.segments:
                    registered_ids.update(id(n) for n in seg.notes)
        if mixed_words and log:
            log(f'{pid} 词内逐音节语言切换 {len(mixed_words)} 词 -> '
                + ', '.join(mixed_words[:8]) + (' …' if len(mixed_words) > 8 else ''))

        lanes: dict[str, list[Note]] = defaultdict(list)
        assigned = []
        for note in part.notes:
            code = code_of(note)
            if code not in present:
                code = dominant
            lane = pid if id(note) in registered_ids or code == dominant else f'{pid}_{code}'
            if lane != pid and lane in parts:
                raise ValueError(f'{pid} 的语言分轨 {lane} 与已有声部重名')
            lanes[lane].append(note)
            if not note.rest:
                assigned.append((lane, note))
        _check_ties(part, assigned)

        replacement = {}
        for lane, notes in lanes.items():
            if lane != pid and not any(not n.rest and not n.grace for n in notes):
                continue
            code = dominant if lane == pid else lane.rsplit('_', 1)[-1]
            replacement[lane] = replace(
                part, pid=lane, notes=notes, lyric_language=code,
                source_pid=part.source_pid or pid)
        parts.update(replacement)
        if pid not in replacement:
            parts.pop(pid, None)
        if log:
            ordered = sorted(replacement.items(), key=lambda item: item[0] != pid)
            log(f'语言分轨 {pid} -> ' + ', '.join(f'{k}({v.lyric_language})'
                                                 for k, v in ordered))
    return replace(score, parts=parts)


def apply_vocal_languages(score: Score, settings: dict) -> Score:
    from .ustx import LANGUAGE_PHONEMIZERS

    parts = dict(score.parts)
    for pid, spec in settings.items():
        part = parts.pop(pid)
        default = spec['default']
        sections = sorted((tuple(start), tuple(stop), language) for start, stop, language in spec['ranges'])
        if default not in LANGUAGE_PHONEMIZERS or any(
            len(start) != 2 or len(stop) != 2 or start >= stop or language not in LANGUAGE_PHONEMIZERS
            or (index and sections[index - 1][1] > start)
            for index, (start, stop, language) in enumerate(sections)
        ):
            raise ValueError(f'{pid} 的唱词语言范围无效或互相重叠')
        lanes = defaultdict(list)
        assigned = []
        for key, note in _source_notes(score, part):
            at = key[:2]
            language = next((lang for start, stop, lang in sections if start <= at < stop), default)
            lanes[language].append(note)
            assigned.append((language, note))
        _check_ties(part, assigned)
        for language, notes in lanes.items():
            lane = pid if language == default else f'{pid}_{language}'
            if lane in parts:
                raise ValueError(f'{pid} 的唱词语言轨 {lane} 重名')
            parts[lane] = replace(part, pid=lane, notes=notes, lyric_language=language,
                                  source_pid=part.source_pid or pid)
    return replace(score, parts=parts)


def apply_vocal_unison(score: Score, settings: dict) -> Score:
    parts = dict(score.parts)
    for target, config in settings.items():
        if not isinstance(config, dict):
            raise ValueError(f'{target} 的齐唱配置应指定源声部和小节范围。')
        source = config.get('source')
        measures = config.get('measures')
        if not isinstance(measures, (list, tuple)) or len(measures) != 2:
            raise ValueError(f'{target} 的齐唱范围需要首尾小节号。')
        start, stop = measures
        if (not isinstance(source, str) or source == target
                or source not in score.parts or target not in score.parts
                or parts[target].staves != 1 or parts[source].staves != 1
                or type(start) is not int or type(stop) is not int
                or not 1 <= start <= stop <= len(score.bars)):
            raise ValueError(f'{target} 的齐唱声部或原谱小节范围无效。')
        recipient, lead = score.parts[target], score.parts[source]
        copied = [n for n in lead.voiced() if start <= n.measure <= stop]
        if not copied:
            raise ValueError(f'{target} 的齐唱范围没有 {source} 的原谱实音。')
        visits = [i for i, bar in enumerate(score.order) if start <= bar + 1 <= stop]
        if not visits or visits != list(range(visits[0], visits[-1] + 1)):
            raise ValueError(f'{target} 的齐唱范围在反复中分段，需逐段核对入唱。')
        first_bar, last_bar = visits[0], visits[-1]
        low = score.play_bars[first_bar]
        high = score.play_bars[last_bar] + score.bar_len[score.order[last_bar]]
        if any((n.unpitched or not n.rest) and n.on < high - 1e-8
               and n.on + n.dur > low + 1e-8 for n in recipient.notes):
            raise ValueError(f'{target} 在齐唱范围已有发声。')
        attacks = sorted((n for n in copied if not n.grace), key=lambda n: n.on)
        if not attacks or attacks[0].tie_stop or not attacks[0].lyric or attacks[-1].tie_start:
            raise ValueError(f'{target} 的齐唱边界需要完整音节和延音线。')
        staff_program = next((n.staff_program for n in recipient.notes if n.staff == 1), None)
        notes = [*recipient.notes, *(replace(n, staff=1, voice=1, staff_program=staff_program) for n in copied)]
        parts[target] = replace(recipient, notes=sorted(notes, key=lambda n: n.on))
    return replace(score, parts=parts)
