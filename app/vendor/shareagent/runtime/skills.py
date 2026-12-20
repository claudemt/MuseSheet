from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import normalize_rel

_SKILL_NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')


@dataclass(frozen=True, slots=True)
class SkillSpec:
    name: str
    label: str
    description: str
    path: Path
    allowed_tools: tuple[str, ...] = ()
    read_only: bool = False

    def public(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'label': self.label,
            'description': self.description,
            'source': 'project',
            'source_label': '项目',
            'allowed_tools': list(self.allowed_tools),
            'read_only': self.read_only,
        }

    def content(self) -> str:
        return self.path.read_text(encoding='utf-8', errors='replace')


def skills_dir(root: str | Path, manifest: dict[str, Any] | None = None) -> Path:
    base = Path(root).expanduser().resolve()
    configured = str((manifest or {}).get('skills') or 'app/ai/skills')
    rel = normalize_rel(configured)
    return base / rel


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith('---'):
        return {}, text
    lines = text.splitlines()
    try:
        end = lines.index('---', 1)
    except ValueError:
        return {}, text
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        if ':' not in line:
            continue
        key, value = line.split(':', 1)
        meta[key.strip()] = value.strip().strip('"\'')
    return meta, '\n'.join(lines[end + 1:])


def list_skills(root: str | Path, manifest: dict[str, Any] | None = None) -> list[SkillSpec]:
    directory = skills_dir(root, manifest)
    if not directory.is_dir():
        return []
    result: list[SkillSpec] = []
    seen: set[str] = set()
    try:
        entries = sorted(directory.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir() or entry.is_symlink() or not _SKILL_NAME_RE.fullmatch(entry.name):
            continue
        path = entry / 'SKILL.md'
        if not path.is_file() or path.is_symlink():
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        meta, body = parse_frontmatter(text)
        declared = str(meta.get('name') or '').strip()
        if declared and (not _SKILL_NAME_RE.fullmatch(declared) or declared != entry.name):
            continue
        name = entry.name
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        label = str(meta.get('label') or name).strip() or name
        description = str(meta.get('description') or _first_paragraph(body) or name).strip()
        allowed = tuple(piece for piece in re.split(r'[\s,]+', str(meta.get('allowed-tools') or '')) if piece)
        read_only = not ({'write', 'edit'} & {item.casefold() for item in allowed}) if allowed else False
        result.append(SkillSpec(name=name, label=label, description=description, path=path,
                                allowed_tools=allowed, read_only=read_only))
    return result


def get_skill(name: str, root: str | Path, manifest: dict[str, Any] | None = None) -> SkillSpec | None:
    key = str(name or '').strip().casefold().lstrip('/')
    if not key:
        return None
    return next((spec for spec in list_skills(root, manifest) if spec.name.casefold() == key), None)


def resolve_selected_skills(names: list[str] | tuple[str, ...] | None, root: str | Path,
                           manifest: dict[str, Any] | None = None) -> list[SkillSpec]:
    specs = list_skills(root, manifest)
    by_name = {spec.name.casefold(): spec for spec in specs}
    selected: list[SkillSpec] = []
    seen: set[str] = set()
    for raw in names or ():
        key = str(raw or '').strip().casefold().lstrip('/')
        spec = by_name.get(key)
        if spec is None:
            raise ValueError(f'未知技能：{raw}')
        if key not in seen:
            seen.add(key)
            selected.append(spec)
    return selected


def _first_paragraph(text: str) -> str:
    for chunk in re.split(r'\n\s*\n', str(text or '').strip()):
        cleaned = ' '.join(line.strip('# ').strip() for line in chunk.splitlines() if line.strip())
        if cleaned:
            return cleaned[:300]
    return ''
