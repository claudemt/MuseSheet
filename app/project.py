from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from .score2audio.spoken import input_snapshot


WEB = Path(__file__).with_name("web").resolve()


def work_dir(root: Path) -> Path:
    return root / "runtime" / "editor"


def config_path(root: Path) -> Path:
    return root / "config" / "config.yaml"


def editor_revision(root: Path) -> str:
    app = root / "app"
    files = []
    for path in app.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(app)
        if "__pycache__" in relative.parts or path.suffix in {".pyc", ".pyo"}:
            continue
        files.append(path)
    digest = sha256()
    for path in sorted(files, key=lambda item: item.relative_to(app).as_posix()):
        digest.update(path.relative_to(app).as_posix().encode())
        digest.update(b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:20]


def spoken_inputs(config: dict, song: str) -> dict:
    settings = ((config.get('performances') or {}).get(song) or {}).get('spoken_voice')
    try:
        return input_snapshot(settings)
    except (OSError, ValueError, KeyError) as exc:
        return {'unavailable': str(exc)}


def playback_revisions(config: dict, song: str, *, speech: dict | None = None) -> dict[str, str]:
    global_settings = {key: value for key, value in config.items() if key != 'performances'}
    specific = dict((config.get('performances') or {}).get(song, {}))
    engraving = specific.pop('engraving', None)
    direction_offsets = specific.pop('native_direction_offsets', None)
    midi = {key: specific.get(key) for key in ('divisi', 'piano_measures', 'rhythmic_voice')}
    midi['midi_programs'] = config.get('midi_programs')
    if specific.get('vocal_unison'):
        midi['vocal_unison'] = specific['vocal_unison']
    for option in ('vocal_languages', 'spoken_mode'):
        if option in specific:
            midi[option] = specific[option]
    audio = [global_settings, specific]
    if specific.get('spoken_voice'):
        audio.append(spoken_inputs(config, song) if speech is None else speech)
    revisions = {}
    for kind, payload in (('midi', midi), ('mp3', audio)):
        data = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode('utf-8')
        revisions[kind] = sha256(data).hexdigest()
    if engraving:
        data = json.dumps(engraving, ensure_ascii=False, sort_keys=True).encode('utf-8')
        revisions['pdf'] = sha256(data).hexdigest()
    if direction_offsets:
        data = json.dumps([engraving, direction_offsets], ensure_ascii=False, sort_keys=True).encode('utf-8')
        revisions['pdf'] = sha256(data).hexdigest()
    return revisions


def read_report(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def write_report(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')