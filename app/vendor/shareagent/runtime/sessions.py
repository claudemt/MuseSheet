from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from .util import now_iso, read_json, write_json


class SessionStore:
    VERSION = 1

    def __init__(self, state_dir: str | Path):
        self.state_dir = Path(state_dir).resolve()
        self.dir = self.state_dir / 'sessions'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.meta_path = self.dir / 'index.json'
        self._lock = threading.RLock()

    def _load(self) -> dict[str, dict[str, Any]]:
        data = read_json(self.meta_path, {})
        if not isinstance(data, dict) or int(data.get('version') or 0) != self.VERSION:
            return {}
        sessions = data.get('sessions')
        return sessions if isinstance(sessions, dict) else {}

    def _save(self, sessions: dict[str, dict[str, Any]]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_json(self.meta_path, {'version': self.VERSION, 'sessions': sessions})

    def _path(self, session_id: str) -> Path:
        try:
            uuid.UUID(str(session_id))
        except ValueError as exc:
            raise ValueError('会话 ID 必须是 UUID') from exc
        return self.dir / f'{session_id}.jsonl'

    def create(self, title: str = '新会话') -> dict[str, Any]:
        with self._lock:
            sessions = self._load()
            now = now_iso()
            session_id = str(uuid.uuid4())
            item = {
                'id': session_id,
                'title': _safe_title(title),
                'created_at': now,
                'updated_at': now,
                'message_count': 0,
                'native_session_id': '',
            }
            sessions[session_id] = item
            self._path(session_id).touch(exist_ok=True)
            self._save(sessions)
            return dict(item)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            sessions = self._load()
            items = [dict(value) for value in sessions.values() if isinstance(value, dict)]
        return sorted(items, key=lambda item: str(item.get('updated_at') or ''), reverse=True)

    def info(self, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            raw = self._load().get(str(session_id))
            return dict(raw) if isinstance(raw, dict) else None

    def append(self, session_id: str, role: str, content: str, **extra: Any) -> dict[str, Any]:
        if role not in {'user', 'assistant', 'system'}:
            raise ValueError('role 必须是 user/assistant/system')
        with self._lock:
            sessions = self._load()
            if session_id not in sessions:
                raise KeyError(session_id)
            record = {'ts': now_iso(), 'role': role, 'content': str(content), **extra}
            path = self._path(session_id)
            with path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + '\n')
            meta = sessions[session_id]
            meta['updated_at'] = record['ts']
            meta['message_count'] = int(meta.get('message_count') or 0) + 1
            self._save(sessions)
            return dict(meta)

    def set_native_session(self, session_id: str, native_id: str) -> None:
        if not native_id:
            return
        with self._lock:
            sessions = self._load()
            if session_id in sessions:
                sessions[session_id]['native_session_id'] = str(native_id)
                sessions[session_id]['updated_at'] = now_iso()
                self._save(sessions)

    def read(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        path = self._path(session_id)
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        try:
            lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            return []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                records.append(item)
        return records[-limit:] if limit else records

    def rename(self, session_id: str, title: str) -> dict[str, Any]:
        with self._lock:
            sessions = self._load()
            if session_id not in sessions:
                raise KeyError(session_id)
            sessions[session_id]['title'] = _safe_title(title)
            sessions[session_id]['updated_at'] = now_iso()
            self._save(sessions)
            return dict(sessions[session_id])

    def delete(self, session_id: str) -> None:
        with self._lock:
            sessions = self._load()
            sessions.pop(session_id, None)
            try:
                self._path(session_id).unlink()
            except FileNotFoundError:
                pass
            self._save(sessions)

    def revision(self) -> tuple[int, int]:
        try:
            stat = self.meta_path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return 0, 0


def _safe_title(value: str) -> str:
    title = ' '.join(str(value or '').split()).strip()
    return title[:80] or '新会话'
