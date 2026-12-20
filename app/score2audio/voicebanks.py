from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .language import LANGUAGE_NAMES, normalize_language

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG = ROOT / 'config' / 'voicebanks.yaml'

ROLE_PRESETS = {
    'soprano': (0.0, 1.005, 0.0, 0.0, 0.0),
    'alto': (2.0, 0.985, 14.0, -4.0, -2.0),
    'tenor': (-3.0, 0.96, 0.0, -8.0, 0.0),
    'baritone': (-2.0, 0.93, 14.0, -10.0, -2.0),
    'bass': (0.0, 0.90, 28.0, -12.0, -3.0),
}


def catalog_path() -> Path:
    return Path(os.environ.get('MUSESHEET_VOICEBANKS') or DEFAULT_CATALOG)


def _validate_catalog(data, path: str) -> Dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get('banks'), dict):
        raise ValueError(f'声库登记表格式无效：{path}')
    banks: Dict[str, Dict[str, Any]] = {}
    for name, entry in data['banks'].items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise ValueError(f'声库登记表条目不合法：{name!r}')
        item = dict(entry)
        for key in ('languages', 'roles', 'trained_languages', 'untrained_languages',
                    'experimental_languages', 'dictionary_languages'):
            value = item.get(key) or []
            if not isinstance(value, list):
                raise ValueError(f'{name}.{key} 应为列表')
            item[key] = [normalize_language(v) if key != 'dictionary_languages' else str(v)
                         for v in value]
        if not isinstance(item.get('redistributable'), bool):
            raise ValueError(f'{name}.redistributable 应为布尔值')
        if item.get('release_policy') not in ('redistributable', 'link_only', 'local_only'):
            raise ValueError(f'{name}.release_policy 不合法')
        banks[name] = item
    return {'version': data.get('version'), 'banks': banks,
            'voice_plans': data.get('voice_plans') or {}}


def load_catalog(path: Optional[Path | str] = None) -> Dict[str, Any]:
    target = Path(path) if path else catalog_path()
    from .config import read_yaml_cached
    return _validate_catalog(read_yaml_cached(target), str(target))


def banks(path: Optional[Path | str] = None) -> Dict[str, Dict[str, Any]]:
    return load_catalog(path)['banks']


def bank(name: str, path: Optional[Path | str] = None) -> Optional[Dict[str, Any]]:
    return banks(path).get(name)


def installed(name: str, meta: Optional[dict] = None) -> bool:
    from . import render

    meta = meta or bank(name) or {}
    directory = meta.get('install_dir') or name
    root = Path(render.SINGERS)
    return (root / directory).is_dir() or (root / name).is_dir()


def supports(meta: dict, language: str) -> bool:
    code = normalize_language(language)
    return bool(code) and code in (meta.get('languages') or [])


def eligible_banks(language: str, role: str, path: Optional[Path | str] = None,
                   *, check_installed: bool = True) -> List[Tuple[str, dict]]:
    code = normalize_language(language)
    found = []
    for name, meta in banks(path).items():
        if not supports(meta, code) or role not in (meta.get('roles') or []):
            continue
        if meta.get('status') in ('disabled', 'deprecated'):
            continue
        if check_installed and not installed(name, meta):
            continue
        found.append((name, meta))
    found.sort(key=lambda item: (not item[1].get('preferred_default', False),
                                 item[1].get('status') != 'verified', item[0]))
    return found


def _plan_for(bank_name: str, role: str) -> List[tuple]:
    detune, formant, delay, gen, gain = ROLE_PRESETS.get(
        role, ROLE_PRESETS['tenor'])
    return [(bank_name, detune, formant, delay, gen, gain)]


def resolve_default(language: str, role: str, path: Optional[Path | str] = None,
                    *, check_installed: bool = True) -> Tuple[Optional[List[tuple]], str, List[str]]:
    code = normalize_language(language)
    if not code or code == 'zh':
        return None, '', []
    label = LANGUAGE_NAMES.get(code, code)
    candidates = eligible_banks(code, role, path, check_installed=check_installed)
    if not candidates:
        any_language = [name for name, meta in banks(path).items()
                        if supports(meta, code)
                        and meta.get('status') not in ('disabled', 'deprecated')
                        and (not check_installed or installed(name, meta))]
        if any_language:
            return None, '', [f'声库登记表中没有同时支持 {label}（{code}）和 {role} 声部的声库；'
                              f'可用语言声库未登记该声部：{", ".join(any_language)}']
        return None, '', [f'没有本地声库登记支持 {label}（{code}）语言，无法为该声部匹配语言×声部声库']
    bank_name, meta = candidates[0]
    warns: List[str] = []
    untrained = set(meta.get('untrained_languages') or []) | set(meta.get('experimental_languages') or [])
    if code in untrained:
        warns.append(f'{bank_name} 对 {label}（{code}）为非训练/实验性支持，口音或词典覆盖可能不足')
    if meta.get('release_policy') == 'link_only':
        warns.append(f'{bank_name} 为仅链接分发（link_only），发布产物时不得打包声库本体')
    return _plan_for(bank_name, role), bank_name, warns


def range_warnings(plan: List[tuple], part, *, path: Optional[Path | str] = None,
                   language: str = '') -> List[str]:
    notes = part.voiced()
    if not notes:
        return []
    pitches = [n.midi for n in notes if n.midi is not None]
    if not pitches:
        return []
    lo, hi = min(pitches), max(pitches)
    sessions = banks(path)
    warns = []
    seen = set()
    for spec in plan:
        singer = spec[0] if spec else ''
        if not singer or singer in seen:
            continue
        seen.add(singer)
        meta = sessions.get(singer) or {}
        bounds = meta.get('recommended_range_midi')
        if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
            if lo < bounds[0] or hi > bounds[1]:
                label = LANGUAGE_NAMES.get(normalize_language(language), language or '当前语言')
                warns.append(f'{part.pid} {part.name} 音域 {lo}~{hi} 超出 {singer} 的登记范围 '
                             f'{bounds[0]}~{bounds[1]}（{label}），请核对声部音高或换用更适配音库')
        if meta is not None and not meta:
            warns.append(f'{part.pid} 使用的声库 {singer} 未在 config/voicebanks.yaml 登记，'
                         '无法确认语言/授权/音域')
    return warns
