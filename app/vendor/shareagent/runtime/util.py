from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import tempfile
import uuid
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any


IGNORED_PARTS = {
    '.git', '.shareagent', '.workknacks', '.musesheet', '.claude', '.qoder', '.agents',
    '.ssh', '.aws', '__pycache__', '.pytest_cache', 'node_modules', '.venv', 'venv',
    'vendor', 'dist', 'coverage', '.next', '.nuxt', '.turbo', '.cache',
}
SENSITIVE_NAME_WORDS = {
    'cookie', 'cookies', 'credential', 'credentials', 'secret', 'secrets',
    'token', 'tokens', 'password', 'passwd', 'apikey',
}
_WORD_RE = re.compile(r'[a-z0-9]+')


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def new_id(prefix: str) -> str:
    return f'{prefix}_{uuid.uuid4().hex[:12]}'


def sha256_text(text: str) -> str:
    return hashlib.sha256(str(text).encode('utf-8')).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=str(target.parent))
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | Path, text: str) -> None:
    atomic_write_bytes(path, str(text).encode('utf-8'))


def read_json(path: str | Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def write_json(path: str | Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


def normalize_rel(value: str) -> str:
    raw = str(value or '').strip().replace('\\', '/')
    if not raw or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw):
        raise ValueError(f'路径必须是项目内相对路径：{value!r}')
    parts: list[str] = []
    for part in raw.split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            raise ValueError(f'路径不能跳出项目目录：{value!r}')
        parts.append(part)
    if not parts:
        raise ValueError(f'路径为空：{value!r}')
    return '/'.join(parts)


def resolve_inside(root: str | Path, relative: str, *, allow_missing: bool = True) -> Path:
    root_path = Path(root).resolve()
    rel = normalize_rel(relative)
    target = (root_path / PurePosixPath(rel)).resolve()
    try:
        target.relative_to(root_path)
    except ValueError as exc:
        raise ValueError(f'路径越界：{relative}') from exc
    if not allow_missing and not target.exists():
        raise FileNotFoundError(relative)
    return target


def is_sensitive_name(name: str) -> bool:
    low = str(name or '').casefold()
    if low.startswith('.env') or low in {'id_rsa', 'id_ed25519', 'server.json', 'mcp-token'}:
        return True
    stem = low.rsplit('.', 1)[0] if '.' in low else low
    if {'private', 'key'} <= set(_WORD_RE.findall(stem)):
        return True
    return bool(set(_WORD_RE.findall(stem)) & SENSITIVE_NAME_WORDS)


def normalize_ignore_prefixes(values: Any) -> tuple[str, ...]:
    result: list[str] = []
    for value in values or []:
        try:
            rel = normalize_rel(str(value))
        except ValueError:
            continue
        if rel not in result:
            result.append(rel)
    return tuple(result)


def is_ignored_rel(rel: str, ignore_prefixes: tuple[str, ...] | list[str] = ()) -> bool:
    normalized = normalize_rel(rel)
    parts = normalized.split('/')
    if any(part in IGNORED_PARTS or part.startswith('.') for part in parts):
        return True
    for prefix in ignore_prefixes:
        clean = str(prefix).strip('/')
        if clean and (normalized == clean or normalized.startswith(clean + '/')):
            return True
    return False


def is_readable_rel(rel: str, ignore_prefixes: tuple[str, ...] | list[str] = ()) -> bool:
    normalized = normalize_rel(rel)
    parts = PurePosixPath(normalized).parts
    if is_sensitive_name(parts[-1]):
        return False
    for index, part in enumerate(parts):
        if part in IGNORED_PARTS:
            if part == '.shareagent' and index == 0 and len(parts) >= 4 and parts[1] == 'runs' and parts[3] == 'context':
                continue
            return False
    for prefix in ignore_prefixes:
        clean = str(prefix).strip('/')
        if clean and (normalized == clean or normalized.startswith(clean + '/')):
            return False
    return True


def is_writable_rel(rel: str, ignore_prefixes: tuple[str, ...] | list[str] = ()) -> bool:
    normalized = normalize_rel(rel)
    parts = PurePosixPath(normalized).parts
    if is_sensitive_name(parts[-1]):
        return False
    for part in parts:
        if part in IGNORED_PARTS or part.startswith('.'):
            return False
    for prefix in ignore_prefixes:
        clean = str(prefix).strip('/')
        if clean and (normalized == clean or normalized.startswith(clean + '/')):
            return False
    return True


def list_project_files(root: str | Path, *, limit: int = 5000, prefix: str = '',
                       ignore_prefixes: tuple[str, ...] | list[str] = ()) -> list[str]:
    root_path = Path(root).resolve()
    ignore = tuple(str(item).strip('/') for item in ignore_prefixes if str(item).strip('/'))
    clean_prefix = normalize_rel(prefix) if str(prefix or '').strip() else ''
    result: list[str] = []

    def ignored(rel: str) -> bool:
        return any(rel == p or rel.startswith(p + '/') for p in ignore)

    def allowed_file(rel: str, name: str) -> bool:
        return not ((name in IGNORED_PARTS) or name.startswith('.') or is_sensitive_name(name) or ignored(rel))

    if clean_prefix:
        start = root_path / PurePosixPath(clean_prefix)
        try:
            start.relative_to(root_path)
        except ValueError:
            return []
        if start.is_symlink():
            return []
        if start.is_file():
            if any(part in IGNORED_PARTS or part.startswith('.') for part in clean_prefix.split('/')):
                return []
            return [clean_prefix] if allowed_file(clean_prefix, start.name) else []
        if not start.is_dir():
            return []
        stack: list[tuple[Path, str]] = [(start, clean_prefix)]
    else:
        stack = [(root_path, '')]
    while stack and len(result) < limit:
        directory, rel_dir = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            rel = f'{rel_dir}/{name}' if rel_dir else name
            if name in IGNORED_PARTS or name.startswith('.') or ignored(rel):
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append((Path(entry.path), rel))
                elif not is_sensitive_name(name):
                    result.append(rel)
            except OSError:
                continue
            if len(result) >= limit:
                break
    return sorted(result, key=str.casefold)


def make_diff(relative: str, before: str | None, after: str | None) -> str:
    old = (before or '').splitlines()
    new = (after or '').splitlines()
    lines = list(difflib.unified_diff(
        old, new,
        fromfile=f'a/{relative}' if before is not None else '/dev/null',
        tofile=f'b/{relative}' if after is not None else '/dev/null',
        lineterm='',
    ))
    diff = '\n'.join(lines)
    if len(diff) > 120_000:
        diff = diff[:120_000] + '\n... (diff truncated)'
    return diff


def strip_private(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: strip_private(item) for key, item in value.items() if not str(key).startswith('_')}
    if isinstance(value, list):
        return [strip_private(item) for item in value]
    return value
