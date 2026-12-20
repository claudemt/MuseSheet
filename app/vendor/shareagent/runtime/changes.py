from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .util import new_id, now_iso, read_json, write_json


class ChangeStore:
    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir).resolve()
        self.dir = self.state_dir / 'changes'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def _path(self, change_id: str) -> Path:
        safe = str(change_id or '').strip()
        if not safe or '/' in safe or '\\' in safe or '..' in safe:
            raise ValueError(f'无效的 Change ID：{change_id!r}')
        return self.dir / f'{safe}.json'

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            change = dict(data)
            change.setdefault('id', new_id('chg'))
            change.setdefault('status', 'proposed')
            change.setdefault('created_at', now_iso())
            change.setdefault('updated_at', change['created_at'])
            change.setdefault('title', '文件修改')
            change.setdefault('summary', '')
            change.setdefault('kind', 'text_files')
            change.setdefault('run_id', '')
            change.setdefault('session_id', '')
            change.setdefault('files', [])
            change.setdefault('payload', {})
            change.setdefault('result', {})
            change.setdefault('error', '')
            write_json(self._path(change['id']), change)
            return change

    def get(self, change_id: str) -> dict[str, Any] | None:
        with self.lock:
            path = self._path(change_id)
            if not path.is_file():
                return None
            data = read_json(path)
            return data if isinstance(data, dict) else None

    def save(self, change: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            updated = dict(change)
            updated['updated_at'] = now_iso()
            write_json(self._path(updated['id']), updated)
            return updated

    def update(self, change_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            change = self.get(change_id)
            if change is None:
                raise KeyError(f'Change 不存在：{change_id}')
            change.update(fields)
            return self.save(change)

    def list(self, *, run_id: str = '', session_id: str = '', status: str = '',
             kind: str = '', limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            items: list[dict[str, Any]] = []
            try:
                paths = sorted(self.dir.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
            except OSError:
                return []
            for path in paths:
                data = read_json(path)
                if not isinstance(data, dict):
                    continue
                if run_id and str(data.get('run_id') or '') != run_id:
                    continue
                if session_id and str(data.get('session_id') or '') != session_id:
                    continue
                if status and str(data.get('status') or '') != status:
                    continue
                if kind and str(data.get('kind') or '') != kind:
                    continue
                items.append(data)
                if len(items) >= limit:
                    break
            return items

    def backup_dir(self, change_id: str) -> Path:
        path = self.state_dir / 'backups' / str(change_id)
        path.mkdir(parents=True, exist_ok=True)
        return path



def public_change(change: dict[str, Any]) -> dict[str, Any]:
    files = []
    for item in change.get('files') or []:
        files.append({
            'path': item.get('path', ''),
            'action': item.get('action', 'write'),
            'reason': item.get('reason', ''),
            'diff': item.get('diff', ''),
            'base_sha256': item.get('base_sha256'),
        })
    return {
        'id': change.get('id', ''),
        'kind': change.get('kind', 'text_files'),
        'status': change.get('status', 'proposed'),
        'title': change.get('title', ''),
        'summary': change.get('summary', ''),
        'created_at': change.get('created_at', ''),
        'updated_at': change.get('updated_at', ''),
        'run_id': change.get('run_id', ''),
        'session_id': change.get('session_id', ''),
        'files': files,
        'payload': change.get('payload') or {},
        'result': change.get('result') or {},
        'error': change.get('error', ''),
    }


def public_change_summary(change: dict[str, Any]) -> dict[str, Any]:
    files = []
    for item in change.get('files') or []:
        files.append({
            'path': item.get('path', ''),
            'action': item.get('action', 'write'),
            'reason': item.get('reason', ''),
        })
    payload = change.get('payload') if isinstance(change.get('payload'), dict) else {}
    result = change.get('result') if isinstance(change.get('result'), dict) else {}
    return {
        'id': change.get('id', ''),
        'kind': change.get('kind', 'text_files'),
        'status': change.get('status', 'proposed'),
        'title': change.get('title', ''),
        'summary': change.get('summary', ''),
        'created_at': change.get('created_at', ''),
        'updated_at': change.get('updated_at', ''),
        'run_id': change.get('run_id', ''),
        'session_id': change.get('session_id', ''),
        'files': files,
        'payload_keys': sorted(payload.keys()),
        'result': {key: result[key] for key in ('action', 'route_id', 'route_name', 'message') if key in result},
        'error': change.get('error', ''),
    }
