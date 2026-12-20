from __future__ import annotations

import bisect
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

STEP = {'C': 0, 'D': 2, 'E': 4, 'F': 5, 'G': 7, 'A': 9, 'B': 11}

DYN_VEL = {'pppp': 20, 'ppp': 30, 'pp': 42, 'p': 55, 'mp': 68, 'mf': 82,
           'f': 96, 'ff': 110, 'fff': 120, 'ffff': 127,
           'sf': 104, 'sfz': 112, 'fp': 92, 'fz': 112, 'sffz': 120}
DYN_VAL = {'pppp': -240, 'ppp': -190, 'pp': -140, 'p': -100, 'mp': -60,
           'mf': 0, 'f': 35, 'ff': 70, 'fff': 100, 'ffff': 120,
           'sf': 70, 'sfz': 80, 'fp': 30, 'fz': 80, 'sffz': 95}
_DYNAMIC_WORDS = {'pianissimo': 'pp', 'piano': 'p', 'mezzo piano': 'mp',
                  'mezzo forte': 'mf', 'forte': 'f', 'fortissimo': 'ff',
                  'forzando': 'fz', 'sforzando': 'sfz'}


@dataclass
class Note:
    on: float
    dur: float
    midi: Optional[int]
    staff: int = 1
    voice: int = 1
    measure: int = 0
    lyric: str = ''
    syllabic: str = 'single'
    arts: List[str] = field(default_factory=list)
    slur_start: Optional[str] = None
    slur_stop: Optional[str] = None
    tie_start: bool = False
    tie_stop: bool = False
    dyn: Optional[str] = None
    dyn_val: float = 0.0
    dyn_end: float = 0.0
    dyn_points: List[Tuple[float, float]] = field(default_factory=list)
    grace: bool = False
    fermata: bool = False
    accent: float = 0.0
    arpeggio: str = ''
    arpeggio_number: str = ''
    trill: bool = False
    tremolo: int = 0
    alternate_lyrics: Dict[int, Tuple[str, str]] = field(default_factory=dict)
    tremolo_type: str = 'single'
    tremolo_beams: int = 0
    unpitched: bool = False
    rhythmic_lyric: str = ''
    glissandi: tuple[tuple[str, str, str], ...] = ()
    staff_program: int | str | None = None
    delivery: str = ''
    language: str = ''
    humming: bool = False
    solo: bool | None = None

    @property
    def rest(self) -> bool:
        return self.midi is None


@dataclass
class Part:
    pid: str
    name: str
    notes: List[Note]
    staves: int = 1
    pedal: bool = True
    dynamics: List[DynamicMark] = field(default_factory=list)
    program: int | str | None = None
    program_explicit: bool = False
    source_pid: str | None = None
    export_gain_db: float = 0.0
    wordless: bool = False
    selected_piano_gains: Dict[int, float] = field(default_factory=dict)
    lyric_language: str | None = None

    def voiced(self, staff: Optional[int] = None) -> List[Note]:
        ns = [n for n in self.notes if not n.rest]
        if staff is not None:
            ns = [n for n in ns if n.staff == staff]
        return ns


@dataclass
class Score:
    parts: Dict[str, Part]
    tempos: List[Tuple[float, float]]
    time_sigs: List[Tuple[int, int, int]]
    end: float
    bars: List[float] = field(default_factory=list)
    bar_len: List[float] = field(default_factory=list)
    order: List[int] = field(default_factory=list)
    play_bars: List[float] = field(default_factory=list)

    def q2s(self, q: float) -> float:
        if q <= 0:
            return 0.0
        s = 0.0
        prev_q, prev_bpm = 0.0, self.tempos[0][1]
        for qq, bpm in self.tempos:
            if qq <= q:
                s += (qq - prev_q) * 60.0 / prev_bpm
                prev_q, prev_bpm = qq, bpm
            else:
                break
        return s + (q - prev_q) * 60.0 / prev_bpm

    def bpm_at(self, q: float) -> float:
        bpm = self.tempos[0][1]
        for qq, b in self.tempos:
            if qq <= q + 1e-9:
                bpm = b
            else:
                break
        return bpm

    def gliss_problems(self, vocal_ids):
        return gliss_problems(self, vocal_ids)


def _midi(p) -> int:
    a = p.find('alter')
    alter = int(round(float(a.text))) if a is not None else 0
    return (int(p.findtext('octave')) + 1) * 12 + STEP[p.findtext('step')] + alter


def note_delivery(element, lyric=None, handclaps=()) -> str:
    if any(element.find(tag) is not None for tag in ('rest', 'cue', 'grace')):
        return ''
    mode = element.findtext("play/other-play[@type='musesheet-delivery']", '').strip().casefold()
    if mode in {'spoken', 'sung', 'clap'}:
        return mode
    if any(instrument.get('id') in handclaps for instrument in element.findall('instrument')):
        return 'clap'
    if lyric is None:
        lyric = next((text for node in element.findall('lyric') if (text := _lyric_text(node))), '')
    head = element.findtext('notehead', '').strip().casefold()
    if lyric and (element.find('unpitched') is not None or head in {'x', 'cross', 'circle-x'}):
        return 'spoken'
    return ''


def handclap_instruments(descriptor) -> set[str]:
    if descriptor is None:
        return set()
    return {item.get('id') for item in descriptor.findall('midi-instrument')
            if item.get('id') and item.findtext('midi-unpitched') == '40'}


@dataclass(frozen=True)
class DynamicMark:
    at: float
    sign: str
    staff: Optional[int] = None
    voice: Optional[int] = None
    end: Optional[float] = None


def _dyn_of(el) -> Optional[str]:
    d = el.find('.//dynamics')
    candidates = []
    if d is not None:
        candidates.extend(child.text if child.tag == 'other-dynamics' else child.tag for child in d)
    candidates.extend(w.text for w in el.findall('direction-type/words'))
    for text in candidates:
        normalized = ' '.join((text or '').lower().strip().replace('-', ' ').split())
        value = _DYNAMIC_WORDS.get(normalized, normalized)
        if value in DYN_VAL:
            return value
    return None


def _lyric_text(lyric) -> str:
    if lyric is None:
        return ''
    return ''.join(('\u00a0' if el.tag == 'elision' else (el.text or '').strip())
                   for el in lyric if el.tag in ('text', 'elision'))


def _metronome_bpm(mark) -> Optional[float]:
    per_minute = re.search(r'\d+(?:\.\d+)?', mark.findtext('per-minute') or '')
    if not per_minute:
        return None
    quarters = {'maxima': 32, 'long': 16, 'breve': 8, 'whole': 4,
                'half': 2, 'quarter': 1, 'eighth': 0.5}

    def beat(unit, dot_tag):
        name = unit.findtext('beat-unit') or 'quarter'
        denominator = re.fullmatch(r'(\d+)(?:th|nd|rd|st)', name)
        size = 4 / int(denominator[1]) if denominator else quarters.get(name, 0)
        return size * (2 - 0.5 ** len(unit.findall(dot_tag)))

    total = beat(mark, 'beat-unit-dot') + sum(
        beat(tied, 'beat-unit-dot') for tied in mark.findall('beat-unit-tied'))
    return float(per_minute[0]) * total if total else None


def _sound_time(at: float, div: float, sound, direction=None) -> float:
    offset = sound.find('offset') if sound is not None else None
    if offset is None and direction is not None:
        offset = direction.find("offset[@sound='yes']")
    return at + float(offset.text or 0) / div if offset is not None else at


def _time_signature(mark) -> Optional[Tuple[int, int]]:
    groups = [(sum(map(int, beats.text.split('+'))), int(unit.text))
              for beats, unit in zip(mark.findall('beats'), mark.findall('beat-type'))]
    if not groups:
        return None
    denominator = math.lcm(*(unit for _, unit in groups))
    return sum(beats * denominator // unit for beats, unit in groups), denominator


def _bar_flags(measures) -> List[dict]:
    flags = []
    for m in measures:
        f = {'forward': False, 'backward': False, 'ending': [], 'navigation': {}}
        for bl in m.findall('barline'):
            if bl.find('repeat') is not None:
                d = bl.find('repeat').get('direction')
                if d == 'forward':
                    f['forward'] = True
                elif d == 'backward':
                    f['backward'] = True
            e = bl.find('ending')
            if e is not None:
                f['ending'].append((e.get('number') or '1', e.get('type') or 'start'))
        f['ending'] = sorted(set(f['ending']))
        for direction in m.findall('direction'):
            for sound in direction.findall('sound'):
                navigation = {key: sound.get(key) for key in ('dacapo', 'dalsegno', 'segno', 'coda', 'tocoda', 'fine')
                              if sound.get(key) not in (None, '', 'no')}
                if navigation:
                    f['navigation'].update(navigation)
                    words = ' '.join(word.text or '' for word in direction.findall('direction-type/words')).casefold()
                    if 'al fine' in words:
                        f['navigation']['return'] = 'fine'
                    elif 'al coda' in words:
                        f['navigation']['return'] = 'coda'
        flags.append(f)
    return flags


def _ending_map(flags: List[dict]) -> List[Optional[str]]:
    m: List[Optional[str]] = [None] * len(flags)
    cur: Optional[str] = None
    for i, f in enumerate(flags):
        for num, typ in f['ending']:
            if typ == 'start':
                cur = num
        if cur is not None:
            m[i] = cur
        for num, typ in f['ending']:
            if typ in ('stop', 'discontinue') and cur == num:
                cur = None
    return m


def _navigation_plan(flags):
    markers = [bar.get('navigation') or {} for bar in flags]
    jumps = [index for index, bar in enumerate(markers) if 'dacapo' in bar or 'dalsegno' in bar]
    if not jumps:
        return None, []
    at = jumps[0]
    if len(jumps) != 1:
        return None, [(index, '一首曲谱仅支持一处 D.C. 或 D.S. 跳转') for index in jumps]
    jump = markers[at]
    segnos = [index for index in range(at) if markers[index].get('segno') == jump.get('dalsegno')]
    if 'dalsegno' in jump and len(segnos) != 1:
        return None, [(at, 'D.S. 之前应有唯一的对应 Segno')]
    start = segnos[0] if 'dalsegno' in jump else 0
    finish, coda = at, None
    if jump.get('return') == 'fine':
        stops = [index for index in range(start, at + 1) if 'fine' in markers[index]]
        if len(stops) != 1:
            return None, [(at, 'al Fine 需要一个位于返回段落内的 Fine')]
        finish = stops[0]
    elif jump.get('return') == 'coda':
        departures = [index for index in range(start, at + 1) if 'tocoda' in markers[index]]
        targets = [index for index in range(at + 1, len(markers))
                   if len(departures) == 1 and markers[index].get('coda') == markers[departures[0]]['tocoda']]
        if len(targets) != 1:
            return None, [(at, 'al Coda 需要返回段内的 To Coda 和跳转记号之后的对应 Coda')]
        finish, coda = departures[0], targets[0]
    return (at, start, finish, coda), []


def _unfold(flags: List[dict], log=None) -> List[int]:
    n = len(flags)
    em = _ending_map(flags)
    order: List[int] = []
    fwd: List[int] = []
    taken: Dict[int, int] = {}
    skip_first_ending = False
    i = 0
    guard = 0
    while i < n and guard < n * 8:
        guard += 1
        if skip_first_ending and em[i] == '1':
            j = i
            while j < n and em[j] != '2':
                j += 1
            if j < n:
                skip_first_ending = False
                i = j
                continue
            skip_first_ending = False
        order.append(i)
        if flags[i]['forward']:
            fwd.append(i)
        if flags[i]['backward']:
            start = fwd[-1] if fwd else 0
            if taken.get(start, 0) == 0:
                taken[start] = 1
                skip_first_ending = True
                i = start
                continue
            else:
                skip_first_ending = False
                if fwd:
                    fwd.pop()
        i += 1
    plan, problems = _navigation_plan(flags)
    if problems:
        raise ValueError('；'.join(f'第 {bar + 1} 小节：{reason}' for bar, reason in problems))
    if plan:
        jump, start, finish, coda = plan
        if jump in order:
            at = len(order) - 1 - order[::-1].index(jump)
            returned = [index for index in range(start, finish + 1) if em[index] != '1']
            order = [*order[:at + 1], *returned]
            if coda is not None:
                order.extend(range(coda, n))
    if log is not None and len(order) != n:
        log(f'反复展开：{n} 小节 -> {len(order)} 小节')
    return order


def load(path: str, unfold: bool = True, log=None) -> Score:
    from .instruments import assigned_patch, part_patch, staff_patches
    from .musicxml_timing import clef_at, clef_octave, clef_schedule, inherit_clefs, timed_elements

    root = ET.parse(path).getroot()
    names, staves, descriptions = {}, {}, {}
    for sp in root.findall('./part-list/score-part'):
        pid = sp.get('id')
        descriptions[pid] = sp
        names[pid] = (sp.findtext('part-name') or '').strip()
        sd = sp.find('.//staff-details/staves')
        staves[pid] = int(sd.text) if sd is not None else 1

    tempos: List[Tuple[float, float]] = []
    tsigs: List[Tuple[int, int, int]] = []
    parts: Dict[str, Part] = {}
    all_words: List[Tuple[float, str]] = []
    bars: List[float] = []
    bar_len: List[float] = []
    flags_ref: List[dict] = []

    for pidx, part in enumerate(root.findall('part')):
        pid = part.get('id')
        descriptor = descriptions.get(pid)
        staff_programs = staff_patches(descriptor) if descriptor is not None else {}
        handclaps = handclap_instruments(descriptor)
        div = 1.0
        t = 0.0
        notes: List[Note] = []
        measures = part.findall('measure')
        if pidx == 0:
            flags_ref = _bar_flags(measures)

        dyn_events: List[DynamicMark] = []
        wedge_open = {}
        words_marks: List[Tuple[float, str]] = []
        solo_marks = []

        clefs = {}

        for bar, m in enumerate(measures):
            timing = list(timed_elements(m, div))
            changes = clef_schedule(timing)
            note_positions = {element: at for element, at, _ in timing if element.tag == 'note'}

            ts = m.find('./attributes/time')
            if ts is not None and pidx == 0:
                signature = _time_signature(ts)
                if signature:
                    tsigs.append((bar, *signature))

            cur = 0.0
            last_on = 0.0
            maxcur = 0.0
            for el in m:
                tag = el.tag
                if tag == 'attributes':
                    divisions = el.findtext('divisions')
                    if divisions is not None:
                        div = float(divisions)
                elif tag == 'direction':
                    s = el.find('sound')
                    q = _sound_time(t + cur, div, s, el)
                    if s is not None and s.get('tempo'):
                        tempos.append((q, float(s.get('tempo'))))
                    else:
                        for mark in el.findall('./direction-type/metronome'):
                            bpm = _metronome_bpm(mark)
                            if bpm:
                                tempos.append((q, bpm))
                                break
                    for wd in el.findall('./direction-type/words'):
                        txt = (wd.text or '').strip()
                        if txt:
                            words_marks.append((q, txt))
                            mark = re.match(r'^(solo(?:ist)?\b|独唱|领唱|獨唱|領唱|tutti\b|合唱|齐唱|齊唱)', txt, re.I)
                            if mark:
                                solo_marks.append((q, el.findtext('staff'), el.findtext('voice'),
                                                   mark[0].lower().startswith(('solo', '独', '领', '獨', '領'))))
                    d = _dyn_of(el)
                    staff_text, voice_text = el.findtext('staff'), el.findtext('voice')
                    staff = int(staff_text) if staff_text is not None else None
                    voice = int(voice_text) if voice_text is not None else None
                    if d:
                        dyn_events.append(DynamicMark(q, d, staff, voice))
                    wedge_offset = el.find('offset')
                    wedge_q = q
                    if wedge_offset is not None and wedge_offset.get('sound') is None:
                        wedge_q = t + cur + float(wedge_offset.text or 0) / div
                    for w in (el.findall('./direction-type/wedge') +
                              el.findall('wedge')):
                        ty = w.get('type')
                        number = w.get('number')
                        wk = (staff, voice, number or '1')
                        if ty in ('crescendo', 'diminuendo'):
                            wedge_open[wk] = DynamicMark(wedge_q, ty, staff, voice)
                        elif ty == 'stop':
                            op = wedge_open.pop(wk, None)
                            if op is None:
                                candidates = [key for key in wedge_open
                                              if (staff is None or key[0] in (None, staff))
                                              and (voice is None or key[1] in (None, voice))
                                              and (number is None or key[2] == number)]
                                if len(candidates) == 1:
                                    op = wedge_open.pop(candidates[0])
                            if op is not None and wedge_q > op.at:
                                dyn_events.append(DynamicMark(op.at, op.sign, op.staff, op.voice, wedge_q))
                elif tag == 'sound':
                    if el.get('tempo'):
                        tempos.append((_sound_time(t + cur, div, el), float(el.get('tempo'))))
                elif tag == 'note':
                    du = el.findtext('duration')
                    dur = float(du) / div if du else 0.0
                    grace = el.find('grace') is not None
                    if grace:
                        dur = 0.0
                    chord = el.find('chord') is not None
                    if chord:
                        on = last_on
                    else:
                        on = cur
                        last_on = cur
                        cur += dur
                        maxcur = max(maxcur, cur)
                    p = el.find('pitch')
                    lyrs = el.findall('lyric')
                    lyr = next((l for l in lyrs
                                if (l.get('number') or '1') == '1'), None)
                    if lyr is None and lyrs:
                        lyr = lyrs[0]
                    txt = _lyric_text(lyr)
                    syl = (lyr.findtext('syllabic') or 'single') if lyr is not None else 'single'
                    delivery = note_delivery(el, txt, handclaps)
                    rhythmic = delivery in ('spoken', 'clap')
                    lang_attr = '{http://www.w3.org/XML/1998/namespace}lang'
                    language = (lyr.get(lang_attr) or next((word.get(lang_attr) for word in lyr.findall('text')
                                                            if word.get(lang_attr)), '')) if lyr is not None else ''
                    alternate_lyrics = {}
                    for lyric in lyrs:
                        number = lyric.get('number') or '1'
                        if number.isdecimal() and int(number) > 1:
                            alternate_lyrics.setdefault(int(number), (
                                _lyric_text(lyric),
                                lyric.findtext('syllabic') or 'single',
                            ))
                    sl = [(s.get('type'), s.get('number') or '1')
                          for s in el.findall('./notations/slur')]
                    ties = [x.get('type') for x in el.findall('tie')] or \
                           [x.get('type') for x in el.findall('./notations/tied')]
                    arts = [c.tag for c in el.findall('./notations/articulations/*')]
                    acc = 0.0
                    if 'accent' in arts or 'strong-accent' in arts:
                        acc = 1.0
                    elif 'martellato' in arts:
                        acc = 0.7
                    arp = el.find('./notations/arpeggiate')
                    arp_dir = (arp.get('direction') or 'up') if arp is not None else ''
                    arp_number = ''
                    if arp is not None:
                        arp_number = arp.get('number') or ('1' if arp.get('unbroken') == 'yes' else '')
                    orn = el.find('./notations/ornaments')
                    trill = orn is not None and (
                        orn.find('trill-mark') is not None
                        or el.find('./notations/wavy-line') is not None)
                    trem = orn.find('tremolo') if orn is not None else None
                    trem_type = trem.get('type', 'single') if trem is not None else 'single'
                    trem_n = 0
                    if trem is not None and trem.text:
                        try:
                            trem_n = int(trem.text.strip())
                        except ValueError:
                            trem_n = 1 if trem_type == 'single' else 0
                    staff = int(el.findtext('staff') or 1)
                    clef = clef_at(clefs, changes, staff, note_positions[el])
                    voice = int(el.findtext('voice') or 1)
                    d = _dyn_of(el)
                    if d:
                        dyn_events.append(DynamicMark(t + on, d, staff, voice))
                    notes.append(Note(
                        on=t + on, dur=dur,
                        midi=_midi(p) + 12 * clef_octave(clef) if p is not None and not rhythmic else None,
                        staff=staff, voice=voice,
                        measure=bar + 1,
                        lyric=txt, syllabic=syl, arts=arts, alternate_lyrics=alternate_lyrics,
                        slur_start=next((n for ty, n in sl if ty == 'start'), None),
                        slur_stop=next((n for ty, n in sl if ty == 'stop'), None),
                        tie_start='start' in ties, tie_stop='stop' in ties,
                        grace=grace,
                        fermata=el.find('./notations/fermata') is not None,
                        accent=acc,
                        arpeggio=arp_dir, arpeggio_number=arp_number, trill=trill, tremolo=trem_n,
                        tremolo_type=trem_type,
                        tremolo_beams=len(el.findall('beam')) if trem_type in ('start', 'stop') else 0,
                        unpitched=rhythmic or (el.find('unpitched') is not None and el.find('cue') is None),
                        staff_program=staff_programs.get(staff),
                        delivery=delivery, language=language,
                        glissandi=tuple((mark.tag, mark.get('number') or '1', mark.get('type') or '')
                                       for mark in el.findall('./notations/*')
                                       if mark.tag in ('glissando', 'slide')),
                    ))
                elif tag == 'backup':
                    cur -= float(el.findtext('duration') or 0) / div
                elif tag == 'forward':
                    cur += float(el.findtext('duration') or 0) / div
                    maxcur = max(maxcur, cur)
            inherit_clefs(clefs, changes)
            if pidx == 0:
                bars.append(t)
                bar_len.append(maxcur)
            t += maxcur

        program = part_patch(descriptor, lyrics=any(note.lyric.strip() for note in notes)) if descriptor is not None else None
        part_staves = staves.get(pid, 1)
        if staff_programs:
            part_staves = max(part_staves, max(staff_programs), max((note.staff for note in notes), default=1))
        from . import language as lyric_language

        dominant_language = lyric_language.annotate_notes(notes) if notes else ''
        part_obj = Part(pid=pid, name=names.get(pid, pid), notes=notes,
                        staves=part_staves, dynamics=dyn_events, program=program,
                        program_explicit=descriptor is not None and assigned_patch(descriptor) is not None,
                        lyric_language=dominant_language or None)
        if solo_marks:
            for q, staff, voice, solo in sorted(solo_marks, key=lambda event: event[0]):
                for note in notes:
                    if (note.on >= q - 1e-6 and (not staff or note.staff == int(staff))
                            and (not voice or note.voice == int(voice))):
                        note.solo = solo
        _apply_dyn(part_obj, dyn_events)
        parts[pid] = part_obj
        all_words.extend(words_marks)

    order = _unfold(flags_ref, log) if unfold else list(range(len(bars)))
    play_bars: List[float] = []
    tt = 0.0
    for b in order:
        play_bars.append(tt)
        tt += bar_len[b]
    total = tt

    if unfold and order != list(range(len(bars))):
        for p in parts.values():
            p.notes = _remap(p.notes, bars, bar_len, order, play_bars)

    tl_raw: List[Tuple[float, float]] = []
    for q, bpm in sorted(tempos):
        b = min(len(bars) - 1, max(0, bisect.bisect_right(bars, q + 1e-6) - 1))
        base = bars[b]
        for k, ob in enumerate(order):
            if ob == b:
                tl_raw.append((play_bars[k] + (q - base), bpm))
    tl_raw.sort()
    seen, tl = set(), []
    for q, bpm in tl_raw:
        k = round(q, 3)
        if k in seen:
            continue
        seen.add(k)
        tl.append((q, bpm))
    if not tl:
        tl = [(0.0, 90.0)]
    if tl[0][0] > 1e-6:
        tl.insert(0, (0.0, tl[0][1]))

    ferm = _fermata_tempo(parts, tl, bars, bar_len)
    if ferm:
        tl = _merge_tempo(tl, ferm)
        total = max(total, max(q for q, _ in tl))

    if all_words:
        w_raw: List[Tuple[float, str]] = []
        seen_w = set()
        for q, txt in all_words:
            b = min(len(bars) - 1, max(0, bisect.bisect_right(bars, q + 1e-6) - 1))
            base = bars[b]
            for k, ob in enumerate(order):
                if ob == b:
                    qq = play_bars[k] + (q - base)
                    key = (round(qq, 3), txt)
                    if key not in seen_w:
                        seen_w.add(key)
                        w_raw.append((qq, txt))
                    break
        wt = _words_tempo(w_raw, tl)
        if wt:
            tl = _merge_tempo(tl, wt)
            total = max(total, max(q for q, _ in tl))

    seen_ts, ts_clean = set(), []
    for bar, num, den in tsigs:
        for k, ob in enumerate(order):
            if ob == bar and k not in seen_ts:
                seen_ts.add(k)
                ts_clean.append((k, num, den))
    ts_clean.sort()
    if not ts_clean or ts_clean[0][0] != 0:
        ts_clean.insert(0, (0, 4, 4))

    return Score(parts=parts, tempos=tl, time_sigs=ts_clean, end=total,
                 bars=bars, bar_len=bar_len, order=order, play_bars=play_bars)


def _remap(notes: List[Note], bars, bar_len, order, play_bars) -> List[Note]:
    nbar = len(bars)
    occ: Dict[int, List[int]] = {}
    for k, b in enumerate(order):
        occ.setdefault(b, []).append(k)
    out: List[Note] = []
    for n in notes:
        b = max(0, min(nbar - 1, n.measure - 1))
        for visit, k in enumerate(occ.get(b, []), start=1):
            m = Note(**{**n.__dict__})
            m.on = play_bars[k] + (n.on - bars[b])
            if visit in n.alternate_lyrics:
                m.lyric, m.syllabic = n.alternate_lyrics[visit]
            out.append(m)
    out.sort(key=lambda x: (x.on, x.midi if x.midi is not None else -1))
    return out


def _apply_dyn(part: Part, events) -> None:
    if not events:
        return
    lanes = {}
    for n in part.notes:
        lanes.setdefault((n.staff, n.voice), []).append(n)
    for (staff, voice), notes in lanes.items():
        marks = sorted((m for m in events if m.staff in (staff, None) and m.voice in (voice, None)),
                       key=lambda m: (m.at, m.end is not None))
        explicit = {round(m.at, 7): DYN_VAL[m.sign] for m in marks if m.end is None}
        starts = []
        transitions = []

        def level_at(q):
            i = bisect.bisect_right(starts, q) - 1
            if i < 0:
                return 0.0, None
            lo, hi, end, sign = transitions[i]
            if q >= end:
                return hi, sign
            fraction = (q - starts[i]) / (end - starts[i])
            return lo + (hi - lo) * fraction, sign

        for mark in marks:
            if mark.end is None:
                level = DYN_VAL[mark.sign]
                transition = (level, level, mark.at, mark.sign)
            else:
                base, prior = level_at(mark.at)
                direction = 1 if mark.sign == 'crescendo' else -1
                goal = explicit.get(round(mark.end, 7))
                if goal is None or (goal - base) * direction < 0:
                    goal = min(120, max(-240, base + direction * 55))
                transition = (base, goal, mark.end, prior)
            starts.append(mark.at)
            transitions.append(transition)
        anchors = sorted(set(starts).union(m.end for m in marks if m.end is not None))
        for n in notes:
            n.dyn_val, n.dyn = level_at(n.on + 1e-8)
            n.dyn_end, _ = level_at(max(n.on, n.on + n.dur - 1e-8))
            lo = bisect.bisect_right(anchors, n.on + 1e-8)
            hi = bisect.bisect_left(anchors, n.on + n.dur - 1e-8)
            for q in anchors[lo:hi]:
                if round(q, 7) in explicit and q - n.on > 1 / 480:
                    n.dyn_points.append((q - n.on - 1 / 480, level_at(q - 1e-8)[0]))
                n.dyn_points.append((q - n.on, level_at(q + 1e-8)[0]))


def _words_tempo(marks: List[Tuple[float, str]],
                 tl: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    def tempo_kind(txt):
        low = txt.lower().replace('.', '').replace('-', '')
        words = low.split()
        if ''.join(words).startswith(('atempo', 'tempoprimo', 'tempoi', 'tempo1')):
            return 'restore'
        if any(word.startswith(('rit', 'rall', 'slent', 'caland', 'allarg', 'smorz', 'morendo'))
               and (index == 0 or words[index - 1] not in ('no', 'non', 'senza'))
               for index, word in enumerate(words)):
            return 'slow'
        if any(word.startswith(('accel', 'string')) for word in words):
            return 'fast'
        return None

    priority = {None: 0, 'fast': 1, 'slow': 2, 'restore': 3}
    plan = {}
    for q, text in marks:
        kind = tempo_kind(text)
        if priority[kind] > priority[plan.get(q)]:
            plan[q] = kind
    explicit_times = [q for q, _ in tl]
    explicit = {round(q, 3) for q in explicit_times}
    anchors = sorted(set(explicit_times) | plan.keys())
    out = {}

    def ramp(start, length, current, target, steps):
        for i in range(1, steps + 1):
            u = i / steps
            out[start + length * u] = current + (target - current) * u

    for q, kind in sorted(plan.items()):
        anchor_index = bisect.bisect_right(anchors, q + 1e-6)
        next_q = anchors[anchor_index] if anchor_index < len(anchors) else None
        fixed_q, base = tl[max(0, bisect.bisect_right(explicit_times, q + 1e-9) - 1)]
        earlier_q = next(reversed(out), None)
        current = out[earlier_q] if earlier_q is not None and fixed_q < earlier_q <= q else base
        if kind == 'restore':
            out[q] = base
            continue
        span = min(4.0, next_q - q) if next_q is not None else 4.0
        if kind == 'slow':
            slow = current * .62
            ramp(q, span, current, slow, 8)
            recovery = q + span + 8.0
            if next_q is None or next_q > recovery + 3.0:
                ramp(recovery, 3.0, slow, base, 6)
        elif current < base and next_q is not None and plan.get(next_q) == 'restore' and next_q - q <= 8.0:
            ramp(q, next_q - q, current, base, 8)
        else:
            ramp(q, span, current, current * 1.25, 8)
    return [(q, bpm) for q, bpm in sorted(out.items()) if round(q, 3) not in explicit]


def _fermata_tempo(parts, tempos, bars, bar_len):
    out = []
    seen = set()
    explicit = {round(q, 4) for q, _ in tempos}
    for p in parts.values():
        for n in p.notes:
            if n.fermata and n.dur > 0:
                key = round(n.on, 3)
                if key in seen:
                    continue
                seen.add(key)
                bpm = tempos[0][1]
                for qq, v in tempos:
                    if qq <= n.on + 1e-9:
                        bpm = v
                k = 0.62
                out.append((n.on, bpm * k))
                end = n.on + n.dur
                if round(end, 4) not in explicit:
                    out.append((end, bpm))
    return out


def _merge_tempo(tl, extra):
    allx = {}
    for q, v in tl:
        allx[round(q, 4)] = v
    for q, v in extra:
        allx[round(q, 4)] = v
    return sorted(allx.items())


if __name__ == '__main__':
    import sys
    sc = load(sys.argv[1], log=print)
    print('速度:', [(round(q, 2), round(b, 1)) for q, b in sc.tempos])
    print('拍号:', sc.time_sigs)
    print('小节:', len(sc.bars), '播放:', len(sc.order), '总长(四分):', round(sc.end, 1),
          '=', round(sc.q2s(sc.end) / 60, 2), '分')
    for pid, p in sc.parts.items():
        v = p.voiced()
        print(f'{pid} {p.name:<8} 音 {len(v):5d} 谱表 {p.staves}')


def gliss_key(note: Note) -> tuple[int, int, float, int | None]:
    return note.staff, note.voice, note.on, note.midi


def gliss_spans(notes: list[Note], *, allow_tied: bool = False) -> dict[tuple[int, int, float, int | None], Note]:
    pending: dict[tuple[int, int, str, str], Note] = {}
    slides: dict[tuple[int, int, float, int | None], Note] = {}
    marked = (n for n in sorted(notes, key=lambda n: n.on) if n.glissandi)
    for note in marked:
        where = f'm{note.measure} 谱表 {note.staff} v{note.voice}'
        if note.grace or note.midi is None or (not allow_tied and (note.tie_start or note.tie_stop)):
            raise ValueError(f'{where} 滑音端点需要可独立核对的带音高主音。')
        for kind, number, phase in sorted(note.glissandi, key=lambda mark: mark[2] != 'stop'):
            label = note.staff, note.voice, kind, number
            if phase == 'start' and label not in pending:
                pending[label] = note
            elif phase == 'stop' and label in pending:
                begin = pending.pop(label)
                if (begin.midi == note.midi or note.on <= begin.on
                        or abs(begin.on + begin.dur - note.on) > 1e-6
                        or gliss_key(begin) in slides):
                    raise ValueError(f'{where} 滑音端点的音高、时值或分轨还需核对。')
                slides[gliss_key(begin)] = note
            else:
                raise ValueError(f'{where} 滑音端点 {kind} {number} {phase} 无法配对。')
    if pending:
        begin = next(iter(pending.values()))
        raise ValueError(f'm{begin.measure} 谱表 {begin.staff} v{begin.voice} 滑音缺终点。')
    return slides


def gliss_problems(score: Score, vocal_ids: list[str]) -> list[str]:
    errors = []
    for pid in vocal_ids:
        try:
            gliss_spans(score.parts[pid].notes)
        except ValueError as exc:
            errors.append(f'{pid} {exc}')
    return errors
