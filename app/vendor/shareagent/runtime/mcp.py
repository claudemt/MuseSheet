from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _error_response(request_id: Any, message: str) -> dict[str, Any]:
    return {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': -32000, 'message': message}}


def _read_server(root: Path) -> dict[str, Any] | None:
    path = root / '.shareagent' / 'server.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def forward(root: Path, payload: Any, timeout: float = 600.0) -> Any:
    info = _read_server(root)
    if not info or not info.get('base_url') or not info.get('token'):
        raise RuntimeError('ShareAgent 服务未启动。')
    base = str(info['base_url']).rstrip('/')
    url = base + '/api/ai/mcp'
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {info.get("token") or ""}',
        'X-ShareAgent-Run': os.environ.get('SHAREAGENT_RUN_ID', ''),
        'X-ShareAgent-Session': os.environ.get('SHAREAGENT_SESSION_ID', ''),
    }
    request = urllib.request.Request(url, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', 'replace')[:500]
        raise RuntimeError(f'MCP 请求被拒绝（HTTP {exc.code}）：{detail}') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f'连接失败：{exc.reason}') from exc
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise RuntimeError('MCP 返回无效 JSON') from exc


def serve_stdio(root: Path) -> int:
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except ValueError as exc:
            sys.stdout.write(json.dumps(_error_response(None, f'无效 JSON：{exc}')) + '\n')
            sys.stdout.flush()
            continue
        request_id = payload.get('id') if isinstance(payload, dict) else None
        if request_id is None and isinstance(payload, dict) and str(payload.get('method') or '').startswith('notifications/'):
            continue
        try:
            response = forward(root, payload)
        except Exception as exc:
            if request_id is None and isinstance(payload, dict) and str(payload.get('method') or '').startswith('notifications/'):
                continue
            response = _error_response(request_id, str(exc))
        if response is None or response == []:
            if request_id is None:
                continue
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + '\n')
        sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='ShareAgent stdio MCP bridge')
    parser.add_argument('--root', default='')
    args = parser.parse_args(argv)
    root = Path(args.root).expanduser().resolve() if args.root else Path.cwd().resolve()
    return serve_stdio(root)


if __name__ == '__main__':
    raise SystemExit(main())
