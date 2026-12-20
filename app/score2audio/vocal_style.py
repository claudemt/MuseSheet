from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


ROLES = ('soprano', 'alto', 'tenor', 'baritone', 'bass')

DEFAULT_ROLE_PROFILE: Dict[str, Any] = {
    'vibrato_multiplier': 1.0,
    'tension_offset': 0.0,
    'vibrato_period_preference': None,
}

_ROLE_ALIASES = {
    'soprano': 'soprano', 'sop': 'soprano', 's': 'soprano',
    'alto': 'alto', 'a': 'alto',
    'tenor': 'tenor', 'ten': 'tenor', 't': 'tenor',
    'baritone': 'baritone', 'bar': 'baritone', 'baritone/bass': 'baritone',
    'bass': 'bass', 'b': 'bass',
}


def _as_number(value: Any, default: float, *, minimum: Optional[float] = None) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(number):
        return default
    if minimum is not None:
        number = max(minimum, number)
    return number


def _coerce_profile(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return dict(DEFAULT_ROLE_PROFILE)
    multiplier = _as_number(raw.get('vibrato_multiplier'), 1.0, minimum=0.0)
    offset = _as_number(raw.get('tension_offset'), 0.0)
    preference = raw.get('vibrato_period_preference')
    if not isinstance(preference, (int, float)):
        preference = None
    else:
        preference = float(preference)
        if not math.isfinite(preference) or preference <= 0:
            preference = None
    return {
        'vibrato_multiplier': multiplier,
        'tension_offset': offset,
        'vibrato_period_preference': preference,
    }


def _resolve_profiles(role_profiles: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(role_profiles, dict):
        return {}
    nested = role_profiles.get('role_profiles')
    if isinstance(nested, dict):
        role_profiles = nested
    return {str(role): _coerce_profile(conf) for role, conf in role_profiles.items()}


def _profile_for(role: str, profiles: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    key = _ROLE_ALIASES.get(str(role or '').strip().lower())
    if key is None:
        return dict(DEFAULT_ROLE_PROFILE)
    return profiles.get(key) or dict(DEFAULT_ROLE_PROFILE)


def resolve_voice_vocal(
    role: str,
    voice_index: int,
    vocal_opts: Dict[str, Any],
    role_profiles: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    k = int(voice_index) if voice_index is not None else 0
    profiles = _resolve_profiles(role_profiles)
    profile = _profile_for(role, profiles)

    base_scale = _as_number(vocal_opts.get('vibrato_scale'), 1.0)
    periods = vocal_opts.get('vibrato_periods')
    if not isinstance(periods, (list, tuple)) or not periods:
        periods = [150.0, 172.0, 192.0]
    periods = [float(x) for x in periods if isinstance(x, (int, float)) and math.isfinite(float(x))]
    if not periods:
        periods = [150.0, 172.0, 192.0]
    base_tension = _as_number(vocal_opts.get('tension'), 0.0)

    index_tweak = 1.0 + 0.07 * (k - 1)
    multiplier = float(profile['vibrato_multiplier'])
    vibrato_scale = base_scale * index_tweak * multiplier

    preference = profile['vibrato_period_preference']
    if preference is not None:
        vibrato_period = preference
    else:
        vibrato_period = periods[k % len(periods)]

    tension = base_tension + float(profile['tension_offset'])

    return {
        'vibrato_scale': vibrato_scale,
        'vibrato_period': vibrato_period,
        'tension': tension,
        'role': _ROLE_ALIASES.get(str(role or '').strip().lower(), str(role or '')),
    }


Interval = Tuple[float, float]


def extract_part_intervals(part: Any, staff: Optional[int] = None) -> List[Interval]:
    intervals: List[Interval] = []
    if part is None or not hasattr(part, 'voiced'):
        return intervals
    try:
        notes = part.voiced(staff)
    except Exception:
        return intervals
    for note in notes or []:
        try:
            lo = float(note.on)
            hi = float(note.on + note.dur)
        except (TypeError, ValueError, AttributeError):
            continue
        if hi > lo:
            intervals.append((lo, hi))
    return intervals


def _overlap(a: Interval, b: Interval, threshold: float) -> Optional[Interval]:
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    if hi - lo > threshold:
        return (lo, hi)
    return None


def ensemble_balance_warnings(
    parts_info: Dict[str, Dict[str, Any]],
    *,
    roles: Optional[Dict[str, str]] = None,
    threshold_seconds: float = 0.0,
) -> List[str]:
    if not isinstance(parts_info, dict):
        return []
    threshold = float(threshold_seconds or 0.0)
    entries: List[Dict[str, Any]] = []

    for pid, info in parts_info.items():
        if not isinstance(info, dict):
            continue
        singer = str(info.get('singer') or '').strip()
        if not singer:
            continue
        color = str(info.get('color') or info.get('voice_color') or '').strip()
        name = str(info.get('name') or pid)
        role = str(info.get('role') or (roles or {}).get(pid) or '')
        raw_intervals = info.get('intervals') or []
        intervals: List[Interval] = []
        if isinstance(raw_intervals, Sequence):
            for pair in raw_intervals:
                if not isinstance(pair, Sequence) or len(pair) != 2:
                    continue
                try:
                    lo, hi = float(pair[0]), float(pair[1])
                except (TypeError, ValueError):
                    continue
                if hi > lo:
                    intervals.append((lo, hi))
        entries.append({
            'pid': str(pid), 'name': name, 'role': role,
            'singer': singer, 'color': color, 'intervals': intervals,
        })

    warnings: List[str] = []
    for i, a in enumerate(entries):
        for b in entries[i + 1:]:
            if a['role'] and b['role'] and a['role'] != b['role']:
                continue
            if a['singer'] != b['singer'] or a['color'] != b['color']:
                continue
            overlap: Optional[Interval] = None
            for ia in a['intervals']:
                for ib in b['intervals']:
                    overlap = _overlap(ia, ib, threshold)
                    if overlap is not None:
                        break
                if overlap is not None:
                    break
            if overlap is None:
                continue
            color_label = a['color'] or '默认'
            warnings.append(
                f"合唱同质化：{a['name']}({a['pid']}) 与 {b['name']}({b['pid']}) "
                f"在 {overlap[0]:.2f}–{overlap[1]:.2f}s 同用声库 {a['singer']}、"
                f"同音色 {color_label}，建议错开声库/音色或拉开力度层次"
            )
    return warnings


VERDICTS: Tuple[str, ...] = ('通过', '降级', '需修')

REQUIRED_BENCHMARK_FIELDS: Tuple[str, ...] = (
    'song', 'singer', 'language', 'vocal_settings', 'verdict', 'artifacts',
)


def complete_vocal_settings(
    settings: Dict[str, Any],
    vocal_opts: Dict[str, Any],
    voice: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    out = dict(settings or {})
    voice = voice or {}
    periods = vocal_opts.get('vibrato_periods') if isinstance(vocal_opts, dict) else None
    fallback_period = periods[0] if isinstance(periods, (list, tuple)) and periods else None

    defaults = {
        'tension': _as_number((vocal_opts or {}).get('tension'), 0.0),
        'hum': bool((vocal_opts or {}).get('hum', False)),
        'breath': bool((vocal_opts or {}).get('hum', False)),
        'vibrato_period': fallback_period,
    }
    for key, value in defaults.items():
        out.setdefault(key, value)

    if 'voice_color' not in out:
        vcolor = voice.get('voice_color')
        if vcolor is not None:
            out['voice_color'] = vcolor
    return out


def build_benchmark_record(
    song: str,
    settings: Dict[str, Any],
    *,
    verdict: str = '',
    artifacts: Optional[Sequence[str]] = None,
    notes: str = '',
    singer: str = '',
    language: str = '',
) -> Dict[str, Any]:
    return {
        'song': str(song or ''),
        'singer': singer,
        'language': language,
        'vocal_settings': dict(settings or {}),
        'verdict': verdict,
        'artifacts': list(artifacts or []),
        'notes': notes,
    }


def validate_benchmark_record(record: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(record, dict):
        return ['基准记录不是 dict']

    for key in REQUIRED_BENCHMARK_FIELDS:
        if key not in record:
            errors.append(f'缺少字段 {key}')

    if not str(record.get('song') or '').strip():
        errors.append('song 为空')

    verdict = record.get('verdict', '')
    if verdict and verdict not in VERDICTS:
        errors.append(f'verdict 非法：{verdict}，应为 {VERDICTS} 之一或留空')

    artifacts = record.get('artifacts')
    if artifacts is not None and not isinstance(artifacts, list):
        errors.append('artifacts 必须为列表')

    vocal_settings = record.get('vocal_settings')
    if vocal_settings is not None and not isinstance(vocal_settings, dict):
        errors.append('vocal_settings 必须为 dict')

    return errors


def load_benchmarks(path: Optional[str] = None) -> Dict[str, Any]:
    if not path:
        return {}
    target = Path(path)
    if not target.exists():
        return {}
    try:
        import yaml
        data = yaml.safe_load(target.read_text(encoding='utf-8'))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_benchmark_record(path: Optional[str], song: str, record: Dict[str, Any]) -> Dict[str, Any]:
    if not path:
        return dict(record or {})
    data = load_benchmarks(path)
    data.setdefault('records', {})[str(song or '')] = dict(record or {})
    try:
        import yaml
        Path(path).write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding='utf-8',
        )
    except Exception:
        pass
    return dict(record or {})
