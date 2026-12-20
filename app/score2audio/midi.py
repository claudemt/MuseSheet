from __future__ import annotations

import struct
from dataclasses import replace
from typing import Dict, List, Optional, Tuple

from . import rhythmic_voice, ustx
from .piano import _meter_events, _track, _vlq, _velocity, build_part_events as piano_build
from .score import Score, gliss_key, gliss_spans

PPQ = 480
PROG_DEFAULT = 0
RHYTHM_CHANNEL = 9
RHYTHM_SOUND = 69


def _meta_track(sc: Score, title: str) -> bytes:
    name = title[:120].encode('utf-8') or b'score'
    ev: List[Tuple[int, int, bytes]] = [(0, 0, b'\xff\x03' + _vlq(len(name)) + name)]
    for q, bpm in sc.tempos:
        us = int(round(60_000_000 / bpm))
        ev.append((int(round(q * PPQ)), 0, b'\xff\x51\x03' + us.to_bytes(3, 'big')))
    ev.extend(_meter_events(sc))
    return _track(ev)


def _rhythmic_track(name: str, attacks: list[rhythmic_voice.Attack]) -> bytes:
    label = f'{name} (unpitched voice)'.encode('utf-8')
    events = [(0, 0, b'\xff\x03' + _vlq(len(label)) + label)]
    for attack in attacks:
        on, off = round(attack.on * PPQ), round(attack.end * PPQ)
        text = attack.lyric.encode('utf-8')
        if text:
            events.append((on, 0, b'\xff\x05' + _vlq(len(text)) + text))
        if attack.delivery == 'spoken':
            continue
        sound = 39 if attack.delivery == 'clap' else RHYTHM_SOUND
        events += [(on, 2, bytes([0x90 | RHYTHM_CHANNEL, sound, attack.strength])),
                   (max(on + 1, off), 1, bytes([0x80 | RHYTHM_CHANNEL, sound, 0]))]
    return _track(events)


def _pitch_bend(channel: int, value: int) -> bytes:
    value = min(16383, max(0, value))
    return bytes((0xE0 | channel, value & 127, value >> 7))


def _glissando_events(sc: Score, channel: int, start: int, stop: int,
                      semitones: int, bend_range: int) -> list[tuple[int, int, bytes]]:
    start_s, stop_s = sc.q2s(start / PPQ), sc.q2s(stop / PPQ)
    if stop - start < 2 or not start_s < stop_s:
        raise ValueError('MIDI 滑音的跨度太短。')
    events = []
    for tick in range(start + 6, stop - 1, 6):
        elapsed = sc.q2s(tick / PPQ) - start_s
        bend = round(8192 * semitones / bend_range * elapsed / (stop_s - start_s))
        events.append((tick, 0, _pitch_bend(channel, 8192 + bend)))
    events.append((stop - 1, 0, _pitch_bend(channel, 8192 + round(8192 * semitones / bend_range))))
    events.append((stop, 1, _pitch_bend(channel, 8192)))
    return events


def _midi_glisses(raw: list, merged: list) -> dict[tuple[int, int, float, int | None], tuple]:
    result = {}
    for (staff, voice, begin_on, midi), target in gliss_spans(raw, allow_tied=True).items():
        covering = [note for note in merged
                    if (note.staff, note.voice, note.midi) == (staff, voice, midi)
                    and note.on <= begin_on + 1e-6 and begin_on < note.on + note.dur - 1e-6]
        if not covering:
            raise ValueError('滑音起点没有对应的合并主音。')
        head = min(covering, key=lambda note: begin_on - note.on)
        stopping = [note for note in merged
                    if (note.staff, note.voice, note.midi) == (target.staff, target.voice, target.midi)
                    and abs(note.on - target.on) < 1e-6]
        if not stopping:
            raise ValueError(f'm{target.measure} 滑音终点必须落在独立主音上。')
        key = gliss_key(head)
        if key in result:
            raise ValueError('同一主音包含多个 MIDI 滑音。')
        result[key] = (begin_on, target)
    return result


def write_score_midi(sc: Score, path: str, title: str = 'score',
                     programs: Optional[Dict[str, int]] = None) -> str:
    with open(path, 'wb') as file:
        file.write(score_midi_data(sc, title, programs))
    return path


def score_midi_data(sc: Score, title: str = 'score', programs: Optional[Dict[str, int]] = None,
                    *, track_roles: Optional[Dict[int, str]] = None,
                    track_lanes: Optional[Dict[int, list[str]]] = None) -> bytes:
    from .performance import split_parts
    from .instruments import midi_program, orchestral

    programs = programs or {}
    original_part_ids = tuple(sc.parts)
    sc = replace(sc, parts=dict(sc.parts))
    vocal_ids, roles, piano_pid = split_parts(sc)
    has_instruments = any(orchestral(part) for part in sc.parts.values())
    tracks = [_meta_track(sc, title)]
    rhythm_tracks = {pid: attacks for pid, part in sc.parts.items() if pid in vocal_ids or rhythmic_voice.percussion(part)
                     if (attacks := rhythmic_voice.attacks(sc, pid, include_unassigned=True))}
    merged = {pid: ustx.merge_ties([n for n in part.voiced() if n.midi]) for pid, part in sc.parts.items()}
    entries = [pid for pid in sc.parts if merged[pid]]
    gliss_tracks = {pid: _midi_glisses(sc.parts[pid].notes, merged[pid])
                    for pid in vocal_ids if pid in sc.parts}
    gliss_tracks = {pid: spans for pid, spans in gliss_tracks.items() if spans}
    channels = None
    if gliss_tracks and len(entries) > 15:
        melodic = [c for c in range(16)
                   if not ((rhythm_tracks or gliss_tracks or has_instruments) and c == RHYTHM_CHANNEL)]
        gliss_pids = [pid for pid in entries if pid in gliss_tracks]
        if len(gliss_pids) >= len(melodic) and len(gliss_pids) < len(entries):
            raise ValueError('MIDI 可用独立通道不足，不能共用带滑音的通道。')
        if len(gliss_pids) > len(melodic):
            raise ValueError('MIDI 可用独立通道不足，不能共用带滑音的通道。')
        dedicated = dict(zip(gliss_pids, melodic))
        rest = [c for c in melodic if c not in dedicated.values()]
        channels = {}
        index = 0
        for pid in entries:
            if pid in dedicated:
                channels[pid] = dedicated[pid]
            else:
                channels[pid] = rest[index % len(rest)]
                index += 1
    ch = 0
    for pid, part in sc.parts.items():
        notes = merged[pid]
        if not notes:
            continue
        if channels is not None:
            ch = channels[pid]
        else:
            if gliss_tracks and ch >= 16:
                raise ValueError('MIDI 可用独立通道不足，不能共用带滑音的通道。')
            ch = ch % 16
            if (rhythm_tracks or gliss_tracks or has_instruments) and ch == RHYTHM_CHANNEL:
                ch += 1
        prog = midi_program(part.program) if part.program_explicit or orchestral(part) else None
        if prog is None:
            prog = programs.get(pid, programs.get(part.source_pid))
        if prog is None and pid == 'P_PIANO':
            prog = next((programs[source_id] for source_id in original_part_ids
                         if source_id not in sc.parts and source_id in programs), None)
        if prog is None:
            prog = PROG_DEFAULT
        name = (part.name or pid)[:60].encode('utf-8')

        if pid == piano_pid:
            staves = sorted({n.staff for n in ustx.merge_ties([n for n in part.voiced() if n.midi])}) or [1]
            for k, ev in enumerate(piano_build(sc, part, channel=ch)):
                hdr: List[Tuple[int, int, bytes]] = [
                    (0, 0, b'\xff\x03' + _vlq(len(name)) + name),
                    (0, 0, bytes([0xC0 | ch, prog]))]
                if track_roles is not None:
                    track_roles[len(tracks)] = 'piano'
                if track_lanes is not None:
                    staff = staves[k] if k < len(staves) else 1
                    track_lanes[len(tracks)] = [f'{pid}:{staff}']
                tracks.append(_track(hdr + ev))
            ch += 1
            continue

        ev = [(0, 0, b'\xff\x03' + _vlq(len(name)) + name),
              (0, 0, bytes([0xC0 | ch, prog]))]
        glisses = gliss_tracks.get(pid, {})
        bend_range = max((abs(k[3] - target.midi) for k, (begin_on, target) in glisses.items()), default=0)
        if bend_range:
            if bend_range > 24:
                raise ValueError(f'{pid} MIDI 滑音超过兼容的两个八度范围。')
            for controller, value in ((101, 0), (100, 0), (6, bend_range), (38, 0),
                                      (101, 127), (100, 127)):
                ev.append((0, 0, bytes((0xB0 | ch, controller, value))))
        for n in notes:
            on = max(0, int(round(n.on * PPQ)))
            dur = n.dur
            if 'staccato' in n.arts:
                dur *= 0.55
            elif 'staccatissimo' in n.arts:
                dur *= 0.35
            off = on + max(int(round(dur * PPQ)), 30)
            entry = glisses.get(gliss_key(n))
            if entry is not None:
                begin_on, target = entry
                off = round(target.on * PPQ)
                if begin_on + 1e-6 < n.on or begin_on >= target.on:
                    raise ValueError(f'{pid} m{n.measure} 滑音端点时值有误。')
                if any(other is not n and round(other.on * PPQ) < off
                       and round((other.on + other.dur) * PPQ) > on for other in notes):
                    raise ValueError(f'{pid} m{n.measure} 有音符与 MIDI 滑音共用通道，请先拆分。')
            v = max(20, min(127, int(round(_velocity(n)))))
            ev.append((on, 2, bytes([0x90 | ch, n.midi, v])))
            ev.append((off, 1, bytes([0x80 | ch, n.midi, 0])))
            if entry is not None:
                begin_on, target = entry
                ev.extend(_glissando_events(sc, ch, round(begin_on * PPQ), off,
                                            target.midi - n.midi, bend_range))
        if track_roles is not None:
            track_roles[len(tracks)] = roles.get(pid) or {
                'voice-male': 'tenor', 'voice-female': 'soprano',
            }.get(part.program, 'instrument')
        if track_lanes is not None:
            staves = sorted({note.staff for note in part.notes if not note.rest or note.unpitched})
            track_lanes[len(tracks)] = [f'{pid}:{staff}' for staff in staves]
        tracks.append(_track(ev))
        ch += 1
    for pid, attacks in rhythm_tracks.items():
        if track_roles is not None:
            track_roles[len(tracks)] = roles.get(pid, 'instrument')
        if track_lanes is not None:
            part = sc.parts[pid]
            staves = sorted({note.staff for note in part.notes if not note.rest or note.unpitched})
            track_lanes[len(tracks)] = [f'{pid}:{staff}' for staff in staves]
        tracks.append(_rhythmic_track(sc.parts[pid].name or pid, attacks))
    header = b'MThd' + struct.pack('>IHHH', 6, 1, len(tracks), PPQ)
    return header + b''.join(tracks)
