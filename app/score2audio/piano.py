from __future__ import annotations

import struct
from pathlib import Path
from collections import defaultdict
from typing import Dict, Iterator, List, Tuple

from .score import DYN_VAL, DYN_VEL, Note, Part, Score

RES = 480
PPQ = RES

ARP_STEP = 16
ARP_VEL_FADE = 1
GRACE_LEAD = 46
GRACE_DUR = 38
GRACE_VEL = 0.62
TRILL_STEP = 72
TRILL_GAP = 5
PEDAL_LIFT = 5


def _vlq(n: int) -> bytes:
    if n < 0:
        n = 0
    out = bytearray([n & 0x7F])
    n >>= 7
    while n:
        out.insert(0, (n & 0x7F) | 0x80)
        n >>= 7
    return bytes(out)


def _track(events: List[Tuple[int, int, bytes]]) -> bytes:
    events.sort(key=lambda e: (e[0], e[1]))
    body = bytearray()
    last = 0
    for tick, _rank, msg in events:
        body += _vlq(tick - last) + msg
        last = tick
    body += _vlq(0) + b'\xff\x2f\x00'
    return b'MTrk' + struct.pack('>I', len(body)) + bytes(body)


def _velocity(n: Note, level: float | None = None) -> int:
    mark = n.dyn or 'mf'
    base = DYN_VEL.get(mark, 82)
    delta = ((n.dyn_val if level is None else level) - DYN_VAL.get(mark, 0.0)) * 0.35
    return max(20, min(127, int(round(base + delta))))


def _velocity_at(note: Note, offset: float) -> int:
    previous_at, previous_level = 0.0, note.dyn_val
    for at, level in (*note.dyn_points, (note.dur, note.dyn_end)):
        if offset < at:
            fraction = max(0.0, (offset - previous_at) / (at - previous_at))
            return _velocity(note, previous_level + fraction * (level - previous_level))
        previous_at, previous_level = at, level
    return _velocity(note, previous_level)


def _arp(n: Note) -> str:
    return (getattr(n, 'arpeggio', '') or '').lower()


def _is_grace(n: Note) -> bool:
    return bool(getattr(n, 'grace', False))


def _is_trill(n: Note) -> bool:
    return bool(getattr(n, 'trill', False))


def _trem(n: Note) -> int:
    return int(getattr(n, 'tremolo', 0) or 0)


def _single_tremolo(n: Note) -> int:
    return _trem(n) if n.tremolo_type == 'single' else 0


def ornaments_report(sc: Score, part: Part) -> Dict[str, int]:
    ns = [n for n in part.voiced() if n.midi]
    return {
        'arpeggio': sum(1 for n in ns if _arp(n)),
        'grace': sum(1 for n in ns if _is_grace(n)),
        'trill': sum(1 for n in ns if _is_trill(n)),
        'tremolo': sum(1 for n in ns if _trem(n)),
        'notes': len(ns),
    }


def _ornament_events(n: Note, on: int, off: int, vel: int, gain_scale: float,
                     channel: int) -> List[Tuple[int, int, bytes]]:
    strokes = _single_tremolo(n)
    step = TRILL_STEP
    if strokes:
        step = max(36, 240 // (2 ** min(strokes, 3)))
    upper = n.midi if strokes else n.midi + 2
    out: List[Tuple[int, int, bytes]] = []
    t, i = on, 0
    while t + step <= off:
        m = n.midi if i % 2 == 0 else upper
        change = _velocity_at(n, (t - on) / PPQ) - _velocity(n)
        strike = vel + round(change * gain_scale)
        v = max(12, min(127, strike) - (i % 2) * 3)
        out.append((t, 2, bytes([0x90 | channel, m, v])))
        out.append((t + step - TRILL_GAP, 1, bytes([0x80 | channel, m, 0])))
        t += step
        i += 1
    if not out:
        out = [(on, 2, bytes([0x90 | channel, n.midi, vel])),
               (off, 1, bytes([0x80 | channel, n.midi, 0]))]
    return out


def _tremolo_endpoint(group: List[Note], kind: str) -> int:
    marked = [n for n in group if _trem(n) or n.tremolo_type != 'single']
    if not marked or any(n.tremolo_type != kind or not 1 <= _trem(n) <= 8
                         for n in marked):
        return 0
    if any(_arp(n) or _is_trill(n) or 'staccato' in n.arts or 'staccatissimo' in n.arts
           for n in group):
        return 0
    subdivisions = {2 ** (_trem(n) + n.tremolo_beams) for n in marked}
    if len(subdivisions) != 1:
        return 0
    return subdivisions.pop()


def _paired_tremolos(notes: List[Note]) -> Iterator[Tuple[int, int, int, List[Note], List[Note]]]:
    if not any(n.tremolo_type == 'start' for n in notes):
        return
    voices = defaultdict(lambda: defaultdict(list))
    for n in notes:
        if not _is_grace(n):
            voices[n.voice][round(n.on * PPQ)].append(n)

    for attacks in voices.values():
        order = sorted(attacks)
        for on, middle in zip(order, order[1:]):
            first, second = attacks[on], attacks[middle]
            subdivisions = _tremolo_endpoint(first, 'start')
            if not subdivisions or subdivisions > PPQ:
                continue
            if subdivisions != _tremolo_endpoint(second, 'stop'):
                continue
            if second[0].measure not in (first[0].measure, first[0].measure + 1):
                continue
            end = middle + (middle - on)
            if ({round((n.on + n.dur) * PPQ) for n in first} == {middle}
                    and {round((n.on + n.dur) * PPQ) for n in second} == {end}):
                yield on, end, subdivisions, first, second


def _paired_tremolo_events(notes: List[Note], gain_scale: float, channel: int
                          ) -> Tuple[List[Tuple[int, int, bytes]], set[int]]:
    events: List[Tuple[int, int, bytes]] = []
    played = set()
    for on, end, subdivisions, first, second in _paired_tremolos(notes):
        played.update(id(n) for n in first + second)
        middle = round(second[0].on * PPQ)
        tick, i = on, 0
        while tick < end:
            next_tick = min(end, on + round((i + 1) * PPQ / subdivisions))
            release = next_tick - min(TRILL_GAP, next_tick - tick - 1)
            dynamic_note = first[0] if tick < middle else second[0]
            offset = tick / PPQ - dynamic_note.on
            velocity = max(12, min(127, round(_velocity_at(dynamic_note, offset) * gain_scale)))
            for note in (first, second)[i % 2]:
                events.append((tick, 2, bytes([0x90 | channel, note.midi, velocity])))
                events.append((release, 1, bytes([0x80 | channel, note.midi, 0])))
            tick = next_tick
            i += 1
    return events, played


def _arpeggio_ranks(notes: List[Note]) -> Dict[int, int]:
    numbered = defaultdict(list)
    unnumbered = defaultdict(list)
    for note in notes:
        if _is_grace(note):
            continue
        onset = round(note.on * PPQ)
        number = getattr(note, 'arpeggio_number', '')
        if number:
            numbered[onset, number].append(note)
        else:
            unnumbered[onset, note.staff, note.voice].append(note)

    ranks = {}
    for group in (*numbered.values(), *unnumbered.values()):
        direction = next((_arp(n) for n in group if _arp(n)), '')
        if direction:
            ordered = sorted(group, key=lambda n: n.midi, reverse=direction == 'down')
            ranks.update((id(note), i) for i, note in enumerate(ordered))
    return ranks


def _pedal_breaks(notes: List[Note]) -> set[int]:
    ends = set()
    sounding_until = None
    for note in sorted(notes, key=lambda n: n.on):
        if _is_grace(note):
            continue
        start = round(note.on * PPQ)
        if sounding_until is not None and start - sounding_until >= PPQ // 2:
            ends.add(sounding_until)
        sounding_until = max(sounding_until or 0, round((note.on + note.dur) * PPQ))
    return ends


def build_part_events(sc: Score, part: Part, gain_scale: float = 1.0,
                      channel: int = 0) -> List[List[Tuple[int, int, bytes]]]:
    from . import ustx
    notes = ustx.merge_ties([n for n in part.voiced() if n.midi])
    arp_ranks = _arpeggio_ranks(notes)
    pedal_breaks = _pedal_breaks(notes) if part.pedal else set()
    staves = sorted({n.staff for n in notes}) or [1]
    out: List[List[Tuple[int, int, bytes]]] = []

    for st in staves:
        st_notes = [n for n in notes if n.staff == st]
        ev, tremolo_notes = _paired_tremolo_events(st_notes, gain_scale, channel)
        groups: Dict[int, List[Note]] = defaultdict(list)
        for n in st_notes:
            groups[int(round(n.on * PPQ))].append(n)

        for on0, grp in sorted(groups.items()):
            graces = [n for n in grp if _is_grace(n)]
            mains = [n for n in grp if not _is_grace(n)]

            for g in graces:
                v = max(12, min(127, int(round(_velocity(g) * gain_scale * GRACE_VEL))))
                on = max(0, on0 - GRACE_LEAD)
                ev.append((on, 2, bytes([0x90 | channel, g.midi, v])))
                ev.append((on + GRACE_DUR, 1, bytes([0x80 | channel, g.midi, 0])))

            for n in sorted(mains, key=lambda n: n.midi):
                if id(n) in tremolo_notes:
                    continue
                k = arp_ranks.get(id(n), 0)
                on = on0 + k * ARP_STEP
                v = max(12, min(127, int(round(
                    (_velocity(n) - k * ARP_VEL_FADE) * gain_scale))))
                dur = n.dur
                if 'staccato' in n.arts:
                    dur *= 0.55
                elif 'staccatissimo' in n.arts:
                    dur *= 0.35
                off = on + max(int(round(dur * PPQ)), 30)
                if _is_trill(n) or _single_tremolo(n):
                    ev += _ornament_events(n, on, off, v, gain_scale, channel)
                else:
                    ev.append((on, 2, bytes([0x90 | channel, n.midi, v])))
                    ev.append((off, 1, bytes([0x80 | channel, n.midi, 0])))

        if not part.pedal:
            out.append(ev)
            continue

        onsets: Dict[int, List[Note]] = defaultdict(list)
        for n in st_notes:
            if not _is_grace(n):
                onsets[int(round(n.on * PPQ))].append(n)
        order = sorted(onsets)
        pedal_on = False
        last_pc = None
        chord_end = 0
        for k, tk in enumerate(order):
            lowest = min(x.midi for x in onsets[tk])
            pc = lowest % 12
            nxt = order[k + 1] if k + 1 < len(order) else None
            end_of_chord = max(int(round((x.on + x.dur) * PPQ)) for x in onsets[tk])
            need_change = (pc != last_pc) or (not pedal_on) or (tk >= chord_end + PPQ // 2)
            if need_change:
                if pedal_on:
                    release = chord_end if chord_end in pedal_breaks else tk
                    ev.append((max(release - PEDAL_LIFT, 0), 3, bytes([0xB0 | channel, 64, 0])))
                ev.append((tk, 3, bytes([0xB0 | channel, 64, 127])))
                pedal_on = True
                last_pc = pc
            chord_end = max(chord_end, end_of_chord)
            if nxt is None:
                ev.append((max(chord_end - 20, 0), 3, bytes([0xB0 | channel, 64, 0])))
        out.append(ev)
    return out


def _meter_events(sc: Score) -> Iterator[Tuple[int, int, bytes]]:
    for played_bar, num, den in sc.time_sigs:
        if not 0 <= played_bar < len(sc.play_bars):
            continue
        tick = int(round(sc.play_bars[played_bar] * PPQ))
        exponent = den.bit_length() - 1 if den > 0 and (den & (den - 1)) == 0 else 2
        yield tick, 0, b'\xff\x58\x04' + bytes([num, exponent, 24, 8])


def midi_data(sc: Score, part: Part, gain_scale: float = 1.0, *, staff: int | None = None) -> bytes:
    meta: List[Tuple[int, int, bytes]] = []
    for q, bpm in sc.tempos:
        us = int(round(60_000_000 / bpm))
        meta.append((int(round(q * PPQ)), 0, b'\xff\x51\x03' + us.to_bytes(3, 'big')))
    meta.extend(_meter_events(sc))
    meta.append((0, 0, b'\xff\x03\x05piano'))
    lanes = build_part_events(sc, part, gain_scale)
    if staff is not None:
        staves = sorted({note.staff for note in part.voiced() if note.midi})
        lanes = [lanes[staves.index(staff)]]
    tracks = [_track(meta)] + [_track(ev) for ev in lanes]

    header = b'MThd' + struct.pack('>IHHH', 6, 1, len(tracks), PPQ)
    return header + b''.join(tracks)


def write_midi(sc: Score, part: Part, path: str, gain_scale: float = 1.0, *, staff: int | None = None) -> str:
    data = midi_data(sc, part, gain_scale, staff=staff)
    destination = Path(path)
    if not destination.is_file() or destination.read_bytes() != data:
        destination.write_bytes(data)
    return path
