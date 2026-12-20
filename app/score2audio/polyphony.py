from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Optional

from .score import Note, Part, Score

LANE_SUFFIX = '_L'
_EPS = 1e-9


def _pitched(note: Note) -> bool:
    return not note.rest and not note.grace


def _chains(notes: list[Note]) -> list[list[Note]]:
    groups: dict[tuple[int, int, int], list[Note]] = defaultdict(list)
    for note in notes:
        if _pitched(note):
            groups[(note.staff, note.voice, note.midi)].append(note)

    chains: list[list[Note]] = []
    for key in sorted(groups):
        ordered = sorted(groups[key], key=lambda n: (n.on, n.dur))
        current: list[Note] = []
        for note in ordered:
            if (current and note.tie_stop and current[-1].tie_start
                    and note.on >= current[-1].on + current[-1].dur - 1e-6
                    and note.on <= current[-1].on + current[-1].dur + 0.05):
                current.append(note)
                continue
            if current:
                chains.append(current)
            current = [note]
        if current:
            chains.append(current)
    return chains


def _color(chains: list[list[Note]]) -> list[int]:
    order = sorted(range(len(chains)),
                   key=lambda i: (chains[i][0].on, chains[i][0].midi or -1))
    lane_end: list[float] = []
    lane_of: dict[int, int] = {}
    for i in order:
        head = chains[i][0]
        end = chains[i][-1].on + chains[i][-1].dur
        placed = False
        for lane, old_end in enumerate(lane_end):
            if old_end <= head.on + _EPS:
                lane_of[i] = lane
                lane_end[lane] = end
                placed = True
                break
        if not placed:
            lane_of[i] = len(lane_end)
            lane_end.append(end)
    return [lane_of[i] for i in range(len(chains))]


def split_part(part: Part, *, log=None) -> Optional[dict[str, Part]]:
    buckets: dict[int, list[list[Note]]] = {}
    split = False

    for staff in range(1, part.staves + 1):
        staff_notes = [n for n in part.notes if n.staff == staff]
        chains = _chains(staff_notes)

        seen: set[tuple] = set()
        deduped: list[list[Note]] = []
        dropped_ids: set[int] = set()
        dropped = 0
        for chain in chains:
            key = tuple((n.on, n.dur, n.midi, n.staff, n.voice) for n in chain)
            if key in seen:
                dropped += 1
                dropped_ids.update(id(n) for n in chain)
                continue
            seen.add(key)
            deduped.append(chain)
        chains = deduped
        if dropped and log:
            log(f'{part.pid} 谱表 {staff} 去除 {dropped} 个完全重复音高起音')

        lanes = _color(chains)
        n_lanes = max(lanes) + 1 if lanes else 1
        buckets[staff] = [[] for _ in range(n_lanes)]
        if n_lanes > 1:
            split = True

        lane_by_id: dict[int, int] = {}
        for chain, lane in zip(chains, lanes):
            for note in chain:
                lane_by_id[id(note)] = lane

        pitched_sorted = sorted((n for n in staff_notes if _pitched(n)),
                                key=lambda n: n.on)
        for note in staff_notes:
            if id(note) in dropped_ids:
                continue
            if id(note) in lane_by_id:
                buckets[staff][lane_by_id[id(note)]].append(note)
            elif note.grace:
                nxt = next((x for x in pitched_sorted if x.on >= note.on - _EPS), None)
                lane = lane_by_id[id(nxt)] if nxt is not None else 0
                buckets[staff][lane].append(note)
            else:
                prev = next((x for x in reversed(pitched_sorted) if x.on <= note.on + _EPS), None)
                lane = lane_by_id[id(prev)] if prev is not None else 0
                buckets[staff][lane].append(note)

    if not split:
        return None

    base_notes = [note for staff in buckets for note in buckets[staff][0]]
    replacement: dict[str, Part] = {
        part.pid: replace(part, notes=base_notes),
    }
    extra = 1
    for staff, line in buckets.items():
        for lane in range(1, len(line)):
            extra += 1
            pid = f'{part.pid}{LANE_SUFFIX}{extra}'
            replacement[pid] = replace(
                part, pid=pid, name=f'{part.name} {extra}',
                notes=line[lane], staves=1,
                source_pid=part.source_pid or part.pid)
    return replacement


def apply_polyphony(score: Score, *, skip_pids=(), log=None) -> Score:
    from . import instruments, rhythmic_voice

    parts = dict(score.parts)
    skipped = set(skip_pids)
    for pid, part in list(score.parts.items()):
        if pid in skipped:
            continue
        if rhythmic_voice.percussion(part) or instruments.orchestral(part):
            continue
        if not (instruments.is_voice(part.program)
                or any(n.lyric.strip() for n in part.notes)):
            continue
        replacement = split_part(part, log=log)
        if replacement is None:
            continue
        conflicts = replacement.keys() & (parts.keys() - {pid})
        if conflicts:
            raise ValueError(f'自动拆轨 ID 与已有声部重复：{sorted(conflicts)}')
        parts.pop(pid)
        parts.update(replacement)
        if log:
            extra = [k for k in replacement if k != pid]
            if extra:
                log(f'自动重叠拆轨 {pid} -> {", ".join([pid, *extra])}')
    return replace(score, parts=parts)
