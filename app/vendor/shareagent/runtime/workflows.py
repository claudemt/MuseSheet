from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .util import new_id, now_iso, read_json, write_json


class WorkflowStore:
    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir).resolve() / 'workflows'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    def _path(self, run_id: str) -> Path:
        safe = str(run_id or '').strip()
        if not safe or '/' in safe or '\\' in safe or '..' in safe:
            raise ValueError('无效的工作流运行 ID')
        return self.dir / f'{safe}.json'

    def create(self, workflow_id: str, args: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            run = {
                'id': new_id('wf'),
                'workflow_id': workflow_id,
                'status': 'running',
                'args': args,
                'events': [],
                'result': {},
                'error': '',
                'created_at': now_iso(),
                'updated_at': now_iso(),
            }
            write_json(self._path(run['id']), run)
            return run

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self.lock:
            data = read_json(self._path(run_id))
            return data if isinstance(data, dict) else None

    def save(self, run: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            updated = dict(run)
            updated['updated_at'] = now_iso()
            write_json(self._path(updated['id']), updated)
            return updated

    def update(self, run_id: str, **fields: Any) -> dict[str, Any]:
        with self.lock:
            run = self.get(run_id)
            if run is None:
                raise KeyError(f'工作流运行不存在：{run_id}')
            run.update(fields)
            return self.save(run)

    def append(self, run_id: str, event: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            run = self.get(run_id)
            if run is None:
                raise KeyError(f'工作流运行不存在：{run_id}')
            events = list(run.get('events') or [])
            events.append({'ts': now_iso(), **event})
            run['events'] = events[-500:]
            return self.save(run)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock:
            items = []
            try:
                paths = sorted(self.dir.glob('*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
            except OSError:
                return []
            for path in paths[:limit]:
                data = read_json(path)
                if isinstance(data, dict):
                    items.append(data)
            return items


class WorkflowContext:
    def __init__(self, runtime: Any, run: dict[str, Any], cancel_event: threading.Event):
        self.runtime = runtime
        self.run = run
        self.cancel_event = cancel_event

    @property
    def root(self) -> Path:
        return self.runtime.root

    def emit(self, event: dict[str, Any]) -> None:
        self.runtime.workflows.append(self.run['id'], event)

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise InterruptedError('工作流已取消')
