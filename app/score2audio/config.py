from hashlib import sha256
from pathlib import Path
import os
import tempfile
from functools import lru_cache
import threading

_MIXER_LOCK = threading.Lock()


@lru_cache(maxsize=8)
def _read_yaml_cached(path: str, _mtime_ns: int):
    import yaml
    return yaml.safe_load(Path(path).read_text(encoding='utf-8'))


def read_yaml_cached(path: Path | str):
    target = Path(path).resolve()
    return _read_yaml_cached(str(target), target.stat().st_mtime_ns)


def _project_root(path: Path) -> Path | None:
    if path.name != "config.yaml":
        return None
    if path.parent.name == "config":
        return path.parent.parent
    if path.parent.name == "assets":
        return path.parent.parent.parent
    return None


def private_performances(path: Path) -> Path | None:
    root = _project_root(path)
    return root / "content" / ".performances.yaml" if root is not None else None


def private_mixer(path: Path) -> Path | None:
    root = _project_root(path)
    return root / "content" / ".mixer.yaml" if root is not None else None


def read_config(path) -> dict:
    import yaml

    if not path or not (base := Path(path)).is_file():
        return {}
    data = yaml.safe_load(base.read_text(encoding="utf-8")) or {}
    private = private_performances(base)
    if private is not None and private.is_file():
        overrides = yaml.safe_load(private.read_text(encoding="utf-8")) or {}
        settings = data.get("performances") or {}
        data["performances"] = {**settings, **(overrides.get("performances") or {})}
    mixer = private_mixer(base)
    if mixer is not None and mixer.is_file():
        saved = yaml.safe_load(mixer.read_text(encoding="utf-8")) or {}
        settings = data.get("performances") or {}
        merged = dict(settings)
        for song, entry in (saved.get("mixer") or {}).items():
            if isinstance(entry, dict):
                merged[song] = {**(merged.get(song) or {}), "editor_mixer": entry}
        data["performances"] = merged
    assets = base.parent
    if assets.name == "config" and base.name == "config.yaml":
        assets = assets.parent / "runtime" / "assets"
    if assets.name == "assets":
        settings_items = [data, *(data.get("performances") or {}).values()]
        for settings in settings_items:
            if not isinstance(settings, dict):
                continue
            for key in ("dotnet_runtime", "piano_sfz"):
                value = settings.get(key)
                if not isinstance(value, str) or not value:
                    continue
                authored = Path(value)
                if authored.parts[:1] == ("assets",):
                    installed = assets.joinpath(*authored.parts[1:]).resolve()
                    if installed.is_file():
                        settings[key] = str(installed)
    return data


def config_revision(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = sha256(path.read_bytes())
    private = private_performances(path)
    if private is not None and private.is_file():
        digest.update(b"\0private-performances\0")
        digest.update(private.read_bytes())
    mixer = private_mixer(path)
    if mixer is not None and mixer.is_file():
        digest.update(b"\0private-mixer\0")
        digest.update(mixer.read_bytes())
    return digest.hexdigest()


def write_editor_mixer(path, song: str, settings: dict | None) -> None:
    import yaml

    target = private_mixer(Path(path))
    if target is None:
        return
    with _MIXER_LOCK:
        data = {}
        if target.is_file():
            loaded = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict) and isinstance(loaded.get("mixer"), dict):
                data = dict(loaded["mixer"])
        if settings is None:
            data.pop(song, None)
        else:
            data[song] = settings
        if not data:
            if target.exists():
                target.unlink()
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = yaml.safe_dump({"mixer": data}, allow_unicode=True, sort_keys=False)
        fd, temp = tempfile.mkstemp(prefix=".mixer-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
