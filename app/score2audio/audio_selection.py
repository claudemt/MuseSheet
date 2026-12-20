from dataclasses import dataclass, replace
from math import isfinite

from . import instruments
from .rhythmic_voice import percussion


@dataclass(frozen=True)
class Lane:
    part: str
    staff: int
    name: str
    vocal: bool

    @property
    def id(self):
        return f'{self.part}:{self.staff}'

    def public(self):
        return dict(id=self.id, name=self.name, vocal=self.vocal)


def lanes(score, voices, piano):
    result = []
    for pid, part in score.parts.items():
        if pid != piano and pid not in voices and not instruments.orchestral(part) and not percussion(part):
            continue
        active_staves = sorted({note.staff for note in part.notes if not note.rest or note.unpitched})
        for staff in active_staves:
            name = part.name or pid
            if part.staves > 1 or len(active_staves) > 1:
                name += f' · {staff}'
            result.append(Lane(pid, staff, name, pid in voices))
    return result


def validate(payload, available):
    if payload is None:
        return [dict(id=lane.id, gainDb=0, lyrics=True) for lane in available]
    if (not isinstance(payload, dict) or set(payload) != {'tracks'}
            or not isinstance(payload['tracks'], list) or not payload['tracks']):
        raise ValueError('请选择声部。')
    by_id = {lane.id: lane for lane in available}
    selected = {}
    for row in payload['tracks']:
        if not isinstance(row, dict) or set(row) - {'id', 'gainDb', 'lyrics'}:
            raise ValueError('音量设置有误。')
        key = row.get('id')
        if not isinstance(key, str) or key not in by_id or key in selected:
            raise ValueError('请选择当前谱中的声部。')
        gain = row.get('gainDb', 0)
        lyrics = row.get('lyrics', True)
        if type(gain) not in (int, float) or not -24 <= gain <= 12 or not isfinite(gain):
            raise ValueError('音量范围为 −24 到 +12 dB。')
        if type(lyrics) is not bool or not lyrics and not by_id[key].vocal:
            raise ValueError('只有人声可切换唱词。')
        selected[key] = dict(id=key, gainDb=round(gain, 2), lyrics=lyrics)
    return [selected[lane.id] for lane in available if lane.id in selected]


def apply(score, choices, voices, roles, piano):
    catalog = lanes(score, voices, piano)
    selected = {row['id']: row for row in validate({'tracks': choices}, catalog)}
    parts, chosen_roles = {}, {}
    reserved = set(score.parts)
    for lane in catalog:
        if lane.id not in selected:
            continue
        row = selected[lane.id]
        part = score.parts[lane.part]
        if lane.part == piano:
            existing = parts.get(piano, part)
            parts[piano] = replace(existing, selected_piano_gains={**existing.selected_piano_gains,
                                                                    lane.staff: row['gainDb']})
            continue
        pid = lane.part
        if part.staves > 1 or any(note.staff != 1 for note in part.notes):
            pid = f'{lane.part}_export_s{lane.staff}'
            while pid in reserved:
                pid += '_'
            reserved.add(pid)
            notes = [replace(note, staff=1) for note in part.notes if note.staff == lane.staff]
            dynamics = [replace(mark, staff=1) if mark.staff is not None else mark
                        for mark in part.dynamics if mark.staff in (None, lane.staff)]
            part = replace(part, pid=pid, name=lane.name, notes=notes, staves=1, dynamics=dynamics,
                           source_pid=part.source_pid or lane.part)
        if not row['lyrics'] and any(note.unpitched for note in part.notes):
            notes = [note for note in part.notes if not note.unpitched or note.delivery == 'clap']
            if not any(not note.rest for note in notes):
                raise ValueError(f'{lane.name} 没有可唱成「啊」的音高。')
            part = replace(part, notes=notes)
        parts[pid] = replace(part, export_gain_db=row['gainDb'], wordless=not row['lyrics'])
        if lane.vocal:
            chosen_roles[pid] = roles[lane.part]
    score.parts = parts
    return list(chosen_roles), chosen_roles, piano if piano in parts else None


def _gain(value, label='音量'):
    if type(value) not in (int, float) or not -24 <= value <= 12 or not isfinite(value):
        raise ValueError('音量范围为 −24 到 +12 dB。')
    return round(value, 2)


def validate_settings(payload, available):
    if payload is None:
        return dict(tracks=[dict(id=lane.id, gainDb=0, lyrics=True) for lane in available], muted=[])
    if not isinstance(payload, dict) or set(payload) - {'tracks', 'muted'}:
        raise ValueError('音量设置有误。')
    by_id = {lane.id: lane for lane in available}
    rows = {}
    for row in payload.get('tracks') or []:
        if not isinstance(row, dict) or set(row) - {'id', 'gainDb', 'lyrics'}:
            raise ValueError('音量设置有误。')
        key = row.get('id')
        if not isinstance(key, str) or key not in by_id or key in rows:
            raise ValueError('请选择当前谱中的声部。')
        gain = _gain(row.get('gainDb', 0))
        lyrics = row.get('lyrics', True)
        if type(lyrics) is not bool or not lyrics and not by_id[key].vocal:
            raise ValueError('只有人声可切换唱词。')
        rows[key] = dict(id=key, gainDb=gain, lyrics=lyrics)
    muted = payload.get('muted') or []
    if not isinstance(muted, list) or any(not isinstance(key, str) or key not in by_id for key in muted):
        raise ValueError('静音设置有误。')
    if len(set(muted)) != len(muted):
        raise ValueError('静音设置有误。')
    ordered = []
    for lane in available:
        ordered.append(rows.get(lane.id) or dict(id=lane.id, gainDb=0, lyrics=True))
    return dict(tracks=ordered, muted=[lane.id for lane in available if lane.id in set(muted)])


def is_custom(settings):
    if not isinstance(settings, dict):
        return False
    return bool(settings.get('muted')) or any(
        row.get('gainDb', 0) != 0 or row.get('lyrics', True) is False
        for row in settings.get('tracks') or []
    )


def resolve(saved, available, *, allow_empty=False):
    by_id = {lane.id: lane for lane in available}
    rows = {}
    muted = set()
    if isinstance(saved, dict):
        for row in saved.get('tracks') or []:
            if not isinstance(row, dict):
                continue
            key = row.get('id')
            if key not in by_id or key in rows:
                continue
            gain = row.get('gainDb', 0)
            lyrics = row.get('lyrics', True)
            try:
                gain = _gain(gain)
            except ValueError:
                gain = 0
            if type(lyrics) is not bool or (not lyrics and not by_id[key].vocal):
                lyrics = True
            rows[key] = dict(id=key, gainDb=gain, lyrics=lyrics)
        raw_muted = saved.get('muted') or []
        if isinstance(raw_muted, list):
            muted = {key for key in raw_muted if key in by_id}
    ordered = []
    for lane in available:
        if lane.id in muted:
            continue
        ordered.append(rows.get(lane.id) or dict(id=lane.id, gainDb=0, lyrics=True))
    if not ordered and not allow_empty:
        raise ValueError('请至少保留一个声部。')
    return ordered


def view(saved, available):
    rows = {row['id']: row for row in (saved or {}).get('tracks') or [] if isinstance(row, dict)}
    muted = set((saved or {}).get('muted') or [])
    result = []
    for lane in available:
        row = rows.get(lane.id) or {}
        gain = row.get('gainDb', 0)
        lyrics = row.get('lyrics', True)
        try:
            gain = _gain(gain)
        except ValueError:
            gain = 0
        if type(lyrics) is not bool or (not lyrics and not lane.vocal):
            lyrics = True
        result.append({**lane.public(), 'gainDb': gain, 'lyrics': lyrics, 'muted': lane.id in muted})
    return result

def pending_review(settings, score, voices):
    if settings.get('audio_review_scope') == 'lyrics' and all(score.parts[pid].wordless for pid in voices):
        return []
    return settings.get('audio_review') or []
