from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import is_readable_rel, is_writable_rel, normalize_rel

PLUGIN_API = 1


class PluginBase:
    """Project-specific adapter loaded by ShareAgent runtime."""

    api_version = PLUGIN_API

    def __init__(self, root: str | Path, host: Any = None):
        self.root = Path(root).expanduser().resolve()
        self.host = host

    # ---- project metadata ----
    def project(self) -> dict[str, Any]:
        return {}

    def instructions(self) -> str:
        return ''

    # ---- path / change policy ----
    def check_read_path(self, rel: str) -> str:
        normalized = normalize_rel(rel)
        if not is_readable_rel(normalized):
            raise ValueError(f'不允许读取敏感/内部路径：{rel}')
        return normalized

    def check_write_path(self, rel: str, action: str = 'write') -> str:
        normalized = normalize_rel(rel)
        if not is_writable_rel(normalized):
            raise ValueError(f'不允许写入敏感/内部路径：{rel}')
        return normalized

    def validate_change(self, change: dict[str, Any]) -> None:
        if change.get('kind') == 'text_files':
            for item in change.get('files') or []:
                self.check_write_path(str(item.get('path') or ''), str(item.get('action') or 'write'))

    # ---- change lifecycle hooks ----
    def propose_change(self, args: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any] | None:
        """Return a custom change dict, or None to let the runtime handle text files."""
        return None

    def apply_change(self, change: dict[str, Any], body: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Handle custom change kinds. Return None to use the generic file transaction."""
        return None

    def discard_change(self, change: dict[str, Any]) -> None:
        return None

    def post_apply(self, change: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """Return extra result fields after a successful apply (e.g. scripts/compile)."""
        return result

    def preview_change(self, change: dict[str, Any], query: dict[str, Any] | None = None) -> dict[str, Any] | None:
        return None

    def undo_change(self, change: dict[str, Any]) -> None:
        return None

    # ---- AI runs / workflows ----
    def prepare_run(self, run: dict[str, Any], message: str, context: dict[str, Any],
                    skills: list[Any]) -> dict[str, Any]:
        """May write run context files and return {'instructions': str, 'context': str}."""
        return {}

    def tools(self) -> list[dict[str, Any]]:
        return []

    def call_tool(self, name: str, args: dict[str, Any], ctx: dict[str, Any]) -> Any:
        raise KeyError(f'未知工具：{name}')

    def workflows(self) -> list[dict[str, Any]]:
        return []

    def completion(self) -> dict[str, Any]:
        return {}
