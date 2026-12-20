from __future__ import annotations

import argparse
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
import gzip
import hashlib
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import webbrowser
from urllib.parse import parse_qs, quote, unquote, urlsplit
from xml.etree import ElementTree as ET

from .editor.jobs import ExportQueue, FORMATS
from .project import WEB, config_path, editor_revision, work_dir
from .storage import draft_lock, editor_instance_lock, read_json, score_lock, sha_file, write_atomic, write_json
from .vendor.shareagent.runtime import APIError as ShareAPIError, Runtime as ShareRuntime


WORKSPACE = Path(__file__).resolve().parents[1]
ARTIFACTS = FORMATS
ORIGINAL_EXTENSIONS = (("pdf", "pdf"), ("png", "png"), ("mid", "midi"), ("midi", "midi"), ("sib", "sib"))
MEDIA_TYPES = dict(pdf="application/pdf", png="image/png", midi="audio/midi", sib="application/octet-stream",
                   mp3="audio/mpeg", mp4="video/mp4")
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_IMPORT_BYTES = 32 * 1024 * 1024
MAX_HISTORY = 100
BYTE_RANGE = re.compile(r"bytes=(\d*)-(\d*)\Z")
VERSION_HASH = re.compile(r"[0-9a-f]{64}\Z")
LOGGER = logging.getLogger("MuseSheet")


class RequestError(Exception):
    def __init__(self, status: int, message: str, code: str = "request", **details):
        super().__init__(message)
        self.status = status
        self.payload = _error_payload(message, code, **details)


def _error_payload(message: str, code: str, **details) -> dict:
    return dict(ok=False, message=message, error=message, code=code, **details)


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=512)
def _file_revision(path: Path, identity: tuple[int, int, int, int]) -> str:
    return sha_file(path)


def file_revision(path: Path) -> str:
    stat = path.stat()
    return _file_revision(path, (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino))


@lru_cache(maxsize=128)
def catalog_header(path: Path, revision: str) -> tuple[str, str]:
    from .editor.header import header

    def local(tag):
        return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else tag

    with path.open('rb') as source:
        events = ET.iterparse(source, events=('start',))
        _, root = next(events, ('start', None))
        if root is not None:
            for _, item in events:
                if local(item.tag) in ('part-list', 'part'):
                    metadata = header(root)
                    return metadata['title'], metadata['composer']
    return '', ''


def optional_json(path: Path) -> dict:
    with suppress(OSError, ValueError):
        return read_json(path)
    return {}


def read_snapshot(path: Path, revision: str) -> bytes:
    try:
        xml = gzip.decompress(path.read_bytes())
    except (OSError, EOFError) as exc:
        raise RequestError(422, "当前编辑版本不可读。已保存的权威谱仍在曲目目录。", "draft_missing") from exc
    if sha_bytes(xml) != revision:
        raise RequestError(422, "当前编辑版本校验失败。已保存的权威谱仍在曲目目录。", "draft_corrupt")
    return xml


@lru_cache(maxsize=12)
def projected_score(path: Path, revision: str, start: int, count: int) -> bytes:
    from .editor.core import render_window

    return render_window(read_snapshot(path, revision), start, count)


@lru_cache(maxsize=12)
def projected_spans(path: Path, revision: str, start: int, count: int) -> dict:
    from .editor.passages import span_index

    return span_index(read_snapshot(path, revision), start, count)


@lru_cache(maxsize=12)
def projected_audit(path: Path, revision: str) -> dict:
    from .editor.audit import inspect_audit

    return inspect_audit(read_snapshot(path, revision))


@lru_cache(maxsize=8)
def projected_mixer(path: Path, revision: str, name: str, directory: Path,
                    config: Path, _config_revision) -> list:
    from .editor.playback import draft_lanes

    return draft_lanes(read_snapshot(path, revision), name, directory, config)


@dataclass(frozen=True)
class Song:
    name: str
    directory: Path
    work: Path

    @property
    def key(self) -> str:
        return sha_bytes(self.name.encode("utf-8"))[:32]

    @property
    def score(self) -> Path:
        return self.directory / f"{self.name}.musicxml"

    @property
    def url(self) -> str:
        return f"/api/song/{quote(self.name, safe='')}"

    def file(self, suffix: str) -> Path | None:
        path = self.directory / f"{self.name}{suffix}"
        if path.is_file() and path.resolve().parent == self.directory and not path.is_symlink():
            return path
        return None

    def original(self) -> tuple[str, Path] | None:
        for extension, kind in ORIGINAL_EXTENSIONS:
            if path := self.file(f"-orig.{extension}"):
                return kind, path
        return None


class Draft:

    def __init__(self, song: Song):
        self.song = song
        self.directory = song.work / "editor"
        self.meta = self.directory / "session.json"
        self.lock = threading.RLock()
        self.data: dict = {}
        self._index_revision = None
        self._index = None

    def _load(self) -> None:
        if not self.meta.is_file():
            return
        data = read_json(self.meta)
        history = data.get("history")
        position = data.get("position")
        if (not isinstance(history, list) or any(not isinstance(h, str) or not VERSION_HASH.fullmatch(h)
                                                for h in history)
                or type(position) is not int or not 0 <= position < len(history)
                or type(data.get("version")) is not int
                or not VERSION_HASH.fullmatch(str(data.get("source_hash", "")))):
            raise RequestError(422, "编辑会话记录损坏。草稿仍保存在编辑目录。", "draft_corrupt")
        self.data = data

    def _snapshot(self, revision: str) -> Path:
        return self.directory / "revisions" / f"{revision}.xml.gz"

    def _record(self, xml: bytes) -> str:
        revision = sha_bytes(xml)
        path = self._snapshot(revision)
        if not path.is_file():
            write_atomic(path, gzip.compress(xml, compresslevel=1, mtime=0))
        return revision

    def _commit(self, data: dict) -> None:
        write_json(self.meta, data)
        self.data = data

    @property
    def revision(self) -> str:
        return self.data["history"][self.data["position"]]

    @property
    def dirty(self) -> bool:
        return self.revision != self.data["source_hash"]

    def bytes(self) -> bytes:
        return read_snapshot(*self.snapshot_ref())

    def snapshot_ref(self) -> tuple[Path, str]:
        return self._snapshot(self.revision), self.revision

    def _source(self) -> Path:
        path = self.song.file(".musicxml")
        if path is None:
            raise RequestError(404, "曲目目录中没有同名 MusicXML。", "score_missing")
        return path

    def _reset(self, source: bytes) -> None:
        from .editor.core import inspect
        from .editor.importing import normalize_musicxml, requires_normalization

        original = source
        normalized = None
        if requires_normalization(source):
            try:
                normalized = normalize_musicxml(source, self.song.name).xml
            except ValueError:
                normalized = None
        if normalized is not None:
            source = normalized
        try:
            index = inspect(source)
        except ValueError as original_error:
            try:
                source = normalize_musicxml(source, self.song.name).xml
            except ValueError:
                raise original_error
            normalized = source
            index = inspect(source)
        if normalized is not None and normalized != original:
            path = self._source()
            with score_lock(self.song.work):
                if path.is_file() and path.read_bytes() == original:
                    backup = self.directory / "backups" / f"normalized-{sha_bytes(original)[:16]}.musicxml"
                    if not backup.is_file():
                        write_atomic(backup, original)
                    write_atomic(path, normalized)
        revision = self._record(source)
        self._commit(dict(source_hash=revision, version=self.data.get("version", 0) + 1,
                          history=[revision], position=0))
        self._index_revision, self._index = revision, index

    def open(self) -> dict:
        with self.lock, draft_lock(self.song.work):
            self._load()
            path = self._source()
            actual = file_revision(path)
            if not self.data or (not self.dirty and self.revision != actual):
                self._reset(path.read_bytes())
            elif self.dirty and self.revision == actual:
                self._commit(dict(self.data, source_hash=actual, version=self.data["version"] + 1))
            return self.state()

    def ensure_version(self, submitted) -> None:
        if type(submitted) is not int or submitted != self.data["version"]:
            raise RequestError(409, "编辑会话已更新，请重新打开当前曲目。", "draft_version",
                               version=self.data["version"])

    def state(self, *, include_index: bool = True) -> dict:
        from .editor.core import inspect

        if include_index and self._index_revision != self.revision:
            self._index = inspect(self.bytes())
            self._index_revision = self.revision
        source = self.song.file(".musicxml")
        actual = file_revision(source) if source else None
        position = self.data["position"]
        data = dict(song=self.song.name, session=self.song.key, version=self.data["version"],
                    revision=self.revision, source_hash=self.data["source_hash"], latest_source_hash=actual,
                    dirty=self.dirty, conflict=actual != self.data["source_hash"], can_undo=position > 0,
                    can_redo=position + 1 < len(self.data["history"]))
        if include_index:
            data["index"] = self._index
        return data

    def _apply(self, command: dict) -> None:
        from .editor.core import apply_with_index

        prior_index = self._index if self._index_revision == self.revision else None
        previous = self.bytes()
        clipboard = None
        if command.get("type") in ("paste", "paste-passage") and "sourceRevision" in command:
            revision = command["sourceRevision"]
            if not isinstance(revision, str) or not VERSION_HASH.fullmatch(revision):
                raise ValueError("剪贴版本无效")
            if revision != self.revision:
                clipboard = read_snapshot(self._snapshot(revision), revision)
        changed, index = apply_with_index(previous, command, prior_index=prior_index,
                                          clipboard_xml=clipboard)
        if changed == previous:
            return
        revision = self._record(changed)
        history = [*self.data["history"][:self.data["position"] + 1], revision][-MAX_HISTORY:]
        self._commit(dict(self.data, version=self.data["version"] + 1,
                          position=len(history) - 1, history=history))
        self._index_revision, self._index = revision, index

    def _move(self, delta: int) -> None:
        position = self.data["position"] + delta
        if not 0 <= position < len(self.data["history"]):
            raise RequestError(409, "没有相应的历史版本。", "history")
        self._commit(dict(self.data, version=self.data["version"] + 1, position=position))

    def _save(self) -> None:
        path = self._source()
        with score_lock(self.song.work):
            previous = path.read_bytes()
            current = sha_bytes(previous)
            if self.dirty and current == self.revision:
                self._commit(dict(self.data, source_hash=current, version=self.data["version"] + 1))
                return
            if current != self.data["source_hash"]:
                raise RequestError(409, "权威谱已被其他操作修改，草稿已保留。", "source_conflict",
                                   source_hash=current)
            if not self.dirty:
                return
            changed = self.bytes()
            backup = self.directory / "backups" / f"{current}.musicxml"
            if not backup.is_file():
                write_atomic(backup, previous)
            if sha_file(path) != current:
                raise RequestError(409, "保存时权威谱发生变化，草稿已保留。", "source_conflict")
            write_atomic(path, changed)
            self._commit(dict(self.data, source_hash=self.revision, version=self.data["version"] + 1))

    def _discard(self) -> None:
        if self.dirty:
            archived = self.directory / "archive" / f"discarded-{self.data['version']}.json"
            write_json(archived, self.data)
        self._reset(self._source().read_bytes())

    def action(self, action: str, payload: dict) -> dict:
        with self.lock, draft_lock(self.song.work):
            self._load()
            self.ensure_version(payload.get("version"))
            if action == "apply":
                command = payload.get("command")
                if not isinstance(command, dict):
                    raise RequestError(400, "需要编辑指令对象。", "command")
                self._apply(command)
            elif action in ("undo", "redo"):
                self._move(-1 if action == "undo" else 1)
            elif action == "save":
                self._save()
            else:
                self._discard()
            return self.state(include_index=action != "save" or payload.get("include_index") is not False)

    def _mixer_lanes(self, config: Path):
        from .score2audio.config import config_revision

        return projected_mixer(*self.snapshot_ref(), self.song.name, self.directory / "preview",
                               config, config_revision(config))

    def mixer_view(self, config: Path) -> list[dict]:
        from .score2audio.audio_selection import view
        from .score2audio.config import read_config

        with self.lock, draft_lock(self.song.work):
            self._load()
            lanes = self._mixer_lanes(config)
        saved = ((read_config(config).get("performances") or {}).get(self.song.name) or {}).get("editor_mixer")
        return view(saved, lanes)

    def save_mix(self, payload: dict, config: Path) -> list[dict]:
        from .score2audio.audio_selection import is_custom, validate_settings, view
        from .score2audio.config import write_editor_mixer

        with self.lock, draft_lock(self.song.work):
            self._load()
            self.ensure_version(payload.get("version"))
            lanes = self._mixer_lanes(config)
            if not lanes:
                raise RequestError(400, "当前没有可导出的声部。", "audio_selection")
            try:
                settings = validate_settings(payload, lanes)
            except ValueError as error:
                raise RequestError(400, str(error), "audio_selection") from error
            stored = settings if is_custom(settings) else None
            write_editor_mixer(config, self.song.name, stored)
            return view(stored, lanes)

    def export(self, payload: dict, jobs: ExportQueue) -> dict:
        from .editor.printing import check_visible_staves
        from .score2audio.audio_selection import is_custom, validate, validate_settings
        from .score2audio.config import write_editor_mixer

        with self.lock, draft_lock(self.song.work):
            self._load()
            self.ensure_version(payload.get("version"))
            requested = payload.get("formats")
            if (not isinstance(requested, list) or not requested
                    or any(not isinstance(item, str) or item not in FORMATS for item in requested)):
                raise RequestError(400, "请选择导出格式。", "export_kind")
            wanted = set(requested)
            formats = [item for item in FORMATS if item in wanted]
            if self.dirty:
                raise RequestError(409, "请先保存编辑，再导出。", "unsaved")
            if sha_file(self._source()) != self.revision:
                raise RequestError(409, "权威谱已更新，请重新打开曲目。", "source_conflict")
            visible_staves = None
            if "pdf" in formats and payload.get("visibleStaves") is not None:
                try:
                    visible_staves = check_visible_staves(payload["visibleStaves"], self.state()["index"])
                except ValueError as error:
                    raise RequestError(400, str(error), "print_selection") from error
            if {"mp3", "mp4"} & set(formats) and payload.get("audio") is not None:
                try:
                    lanes = self._mixer_lanes(jobs.config)
                    selected = validate(payload.get("audio"), lanes)
                    if not selected:
                        raise ValueError("当前没有可导出的声部。")
                    by_id = {row["id"]: row for row in selected}
                    settings = validate_settings({
                        "tracks": [dict(id=lane.id, gainDb=by_id[lane.id]["gainDb"],
                                        lyrics=by_id[lane.id]["lyrics"]) if lane.id in by_id
                                   else dict(id=lane.id, gainDb=0, lyrics=True) for lane in lanes],
                        "muted": [lane.id for lane in lanes if lane.id not in by_id],
                    }, lanes)
                    write_editor_mixer(jobs.config, self.song.name,
                                       settings if is_custom(settings) else None)
                except ValueError as error:
                    raise RequestError(400, str(error), "audio_selection") from error
            return jobs.submit(self.song.name, formats, self.revision,
                               visible_staves=visible_staves, audio=None)


class _AIHost:

    def __init__(self, workspace: "Workspace"):
        self.workspace = workspace
        self.runtime = None

    @property
    def draft(self):
        return self.workspace.current


class Workspace:
    def __init__(self, root: Path, work: Path | None = None):
        self.root = root.resolve()
        self.content = (self.root / "content").resolve()
        self.build = (work or work_dir(self.root)).resolve()
        self.wash = self.build / "wash"
        self.config = config_path(self.root)
        self.sessions: dict[str, Draft] = {}
        self.current: Draft | None = None
        self._lock = threading.Lock()
        self.jobs = ExportQueue(self.root, script_root=WORKSPACE, config=self.config, work=self.build)
        self.ai_host = _AIHost(self)
        self.runtime = ShareRuntime(WORKSPACE, host=self.ai_host)
        self.ai_host.runtime = self.runtime

    def song(self, name: str) -> Song:
        if (not isinstance(name, str) or not name or name.startswith(".")
                or any(separator in name for separator in ("/", "\\", ":", "\0"))):
            raise RequestError(404, "未找到曲目。", "song")
        directory = self.content / name
        if (not directory.is_dir() or directory.is_symlink() or directory.is_junction()
                or directory.resolve().parent != self.content):
            raise RequestError(404, "未找到曲目。", "song")
        work = self.wash / name
        if work.is_symlink() or work.is_junction() or work.resolve().parent != self.wash:
            raise RequestError(404, "未找到曲目工作目录。", "song")
        return Song(directory.name, directory.resolve(), work)

    def catalog(self) -> dict:
        from .project import playback_revisions, spoken_inputs
        from .score2audio.config import read_config

        songs = []
        if not self.content.is_dir():
            return dict(songs=songs)
        config = read_config(self.config)
        for path in sorted(self.content.iterdir(), key=lambda p: p.name.casefold()):
            try:
                song = self.song(path.name)
            except RequestError:
                continue
            with suppress(OSError, ValueError):
                score = song.file(".musicxml")
                original = song.original()
                if not score and not original:
                    continue
                deliveries = optional_json(song.work / "delivery.json")
                revision = file_revision(score) if score else None
                title, composer = '', ''
                if score:
                    with suppress(ET.ParseError, ValueError):
                        title, composer = catalog_header(score, revision)
                if "".join(title.split()).casefold() == "".join(song.name.split()).casefold():
                    title = song.name
                speech = spoken_inputs(config, song.name) if deliveries.get("mp3") else {}
                revisions = playback_revisions(config, song.name, speech=speech)
                artifacts = {}
                for kind in ARTIFACTS:
                    artifact = song.file(f".{kind}")
                    delivered = deliveries.get(kind)
                    delivered = delivered if isinstance(delivered, dict) else {}
                    current = bool(artifact and revision and delivered.get("score") == revision
                                   and delivered.get("file") == file_revision(artifact)
                                   and ("playback" not in delivered or delivered["playback"] == revisions.get(kind)))
                    if current and kind == "mp3" and speech and delivered.get("scope") != "preview":
                        current = "unavailable" not in speech and delivered.get("spoken_inputs") == speech
                    if current and kind == "mp4":
                        current = (artifacts["mp3"]["current"]
                                   and delivered.get("mp3") == deliveries["mp3"]["file"])
                    artifacts[kind] = dict(exists=bool(artifact), current=current,
                                           url=f"{song.url}/artifact/{kind}", scope=delivered.get("scope"))
                songs.append(dict(id=song.name, title=title or song.name, composer=composer,
                                  has_score=bool(score), artifacts=artifacts,
                                  original=dict(kind=original[0], url=f"{song.url}/original") if original else None))
        return dict(songs=songs)

    def import_score(self, data: bytes, filename: str = "") -> dict:
        from .editor.importing import normalize_musicxml, unique_song_name

        result = normalize_musicxml(data, filename)
        with self._lock:
            self.content.mkdir(parents=True, exist_ok=True)
            name = unique_song_name(self.content, result.title, filename)
            directory = self.content / name
            if directory.exists() or directory.is_symlink() or directory.is_junction():
                raise RequestError(409, "曲目目录刚刚被创建，请重试导入。", "import_conflict")
            work = self.wash / name
            if work.is_symlink() or work.is_junction():
                raise RequestError(409, "曲目工作目录不可用，请重试导入。", "import_conflict")
            work_existed = work.exists()
            directory.mkdir()
            score = directory / f"{name}.musicxml"
            try:
                for relative in ("editor/revisions", "editor/preview"):
                    (work / relative).mkdir(parents=True, exist_ok=True)
                with score_lock(work):
                    write_atomic(score, result.xml)
            except Exception:
                with suppress(OSError):
                    score.unlink(missing_ok=True)
                with suppress(OSError):
                    directory.rmdir()
                if not work_existed:
                    with suppress(OSError):
                        shutil.rmtree(work)
                raise
        return dict(song=name, title=result.title, composer=result.composer)

    def open(self, name: str) -> dict:
        song = self.song(name)
        with self._lock:
            draft = self.sessions.setdefault(song.key, Draft(song))
            self.current = draft
        return draft.open()

    def session(self, session_id: str) -> Draft:
        with self._lock:
            draft = self.sessions.get(session_id)
            if draft is not None:
                self.current = draft
        if draft is None:
            raise RequestError(404, "请先打开曲目以恢复编辑会话。", "session")
        return draft


def parse_byte_range(header: str, size: int) -> tuple[int, int]:
    match = BYTE_RANGE.fullmatch(header)
    if match is None or size <= 0:
        raise ValueError("range")
    left, right = match.groups()
    if not left:
        count = int(right or 0)
        if count <= 0:
            raise ValueError("range")
        return max(size - count, 0), size - 1
    first, last = int(left), min(int(right), size - 1) if right else size - 1
    if first > last:
        raise ValueError("range")
    return first, last


def accepts_gzip(header: str) -> bool:
    quality = {}
    for entry in header.lower().split(","):
        coding, *parameters = entry.split(";")
        weight = 1.0
        for parameter in parameters:
            name, _, value = parameter.partition("=")
            if name.strip() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        quality[coding.strip()] = weight
    return 0.0 < quality.get("gzip", quality.get("*", 0.0)) <= 1.0


class EditorHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, workspace: Workspace):
        super().__init__(("127.0.0.1", port), EditorHandler)
        self.workspace = workspace
        self.revision = editor_revision(WORKSPACE)
        self.preview_cache = {}
        self.preview_lock = threading.Lock()
        self.web = {path.relative_to(WEB).as_posix(): path.read_bytes()
                    for path in WEB.rglob("*") if path.is_file() and not path.is_symlink()}
        vendor_web = (WORKSPACE / "app" / "vendor" / "shareagent" / "web").resolve()
        self.vendor_web = {}
        if vendor_web.is_dir():
            self.vendor_web = {
                path.relative_to(vendor_web).as_posix(): path.read_bytes()
                for path in vendor_web.rglob("*")
                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(vendor_web)
            }
        runtime = getattr(workspace, "runtime", None)
        if runtime is not None:
            runtime.publish_server(f"http://127.0.0.1:{self.server_port}")


class EditorHandler(BaseHTTPRequestHandler):
    server: EditorHTTPServer
    server_version = "MuseSheet"
    sys_version = ""

    def log_message(self, format, *args):
        LOGGER.debug(format, *args)

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def _dispatch(self) -> None:
        try:
            port = self.server.server_port
            host = self.headers.get("Host")
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise RequestError(403, "MuseSheet 仅接受本机服务地址。", "host")
            url = urlsplit(self.path)
            if url.netloc or not url.path.startswith("/"):
                raise RequestError(404, "未找到页面。", "route")
            route = [unquote(segment) for segment in url.path.removeprefix("/").split("/")]
            if self.command == "POST":
                origin = self.headers.get("Origin")
                if route == ["api", "ai", "mcp"]:
                    if origin is not None and origin != f"http://{host}":
                        raise RequestError(403, "请求须来自当前 MuseSheet 页面。", "origin")
                    if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
                        raise RequestError(403, "请求须来自当前 MuseSheet 页面。", "origin")
                elif origin != f"http://{host}" or self.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
                    raise RequestError(403, "写入请求须来自当前 MuseSheet 页面。", "origin")
                if route == ["api", "import"]:
                    self._post_import(parse_qs(url.query))
                else:
                    self._post(route, self._body(allow_list=(route == ["api", "ai", "mcp"])))
            else:
                self._get(route, parse_qs(url.query))
        except ConnectionError:
            return
        except RequestError as exc:
            self._json(exc.payload, status=exc.status)
        except ShareAPIError as exc:
            self._json(exc.payload(), status=exc.status)
        except (FileNotFoundError, KeyError):
            self._json(_error_payload("未找到文件或任务。", "missing"), status=404)
        except PermissionError:
            self._json(_error_payload("文件正被其他程序使用，请关闭该文件后再试。", "busy"), status=409)
        except TimeoutError as exc:
            self._json(_error_payload(str(exc), "busy"), status=409)
        except ValueError as exc:
            self._json(_error_payload(str(exc), "validation"), status=422)
        except Exception:
            LOGGER.exception("MuseSheet editor request failed")
            self._json(_error_payload("本地服务处理失败，请查看启动日志。", "server"), status=500)

    def _body(self, *, allow_list: bool = False) -> dict | list:
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "请求应为 JSON 数据。", "body")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError as exc:
            raise RequestError(400, "缺少请求数据长度。", "body") from exc
        if not 0 < length <= MAX_REQUEST_BYTES:
            raise RequestError(413, "提交的编辑数据太大。", "body")
        try:
            data = json.loads(self.rfile.read(length))
        except (UnicodeError, ValueError) as exc:
            raise RequestError(400, "请求 JSON 格式有误。", "body") from exc
        if allow_list and isinstance(data, list):
            return data
        if not isinstance(data, dict):
            raise RequestError(400, "请求需要 JSON 对象。", "body")
        return data

    def _post_import(self, query: dict) -> None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError as exc:
            raise RequestError(400, "缺少导入数据长度。", "body") from exc
        if not 0 < length <= MAX_IMPORT_BYTES:
            self.close_connection = True
            raise RequestError(413, "导入的 MusicXML 文件过大（上限 32 MB）。", "body")
        data = self.rfile.read(length)
        if len(data) != length:
            raise RequestError(400, "导入数据不完整，请重试。", "body")
        raw_name = self.headers.get("X-MuseSheet-Filename") or (query.get("filename") or [""])[0]
        filename = unquote(raw_name).strip()
        filename = re.split(r"[\\/]", filename)[-1][:200]
        result = self.server.workspace.import_score(data, filename)
        self._json(result, status=201)

    def _ai(self, method: str, body: dict | list | None = None) -> None:
        runtime = self.server.workspace.runtime
        try:
            payload = runtime.handle_api(method, self.path, body=body, headers=dict(self.headers))
        except PermissionError as exc:
            self._json(_error_payload(str(exc) or "无效的 ShareAgent MCP token。", "unauthorized"), status=403)
            return
        self._json(payload)

    def _post(self, route: list[str], body: dict | list) -> None:
        workspace = self.server.workspace
        if route[:2] == ["api", "ai"]:
            self._ai("POST", body)
            return
        match route:
            case ["api", "open"]:
                self._json(workspace.open(body.get("song")))
            case ["api", "session", session_id, action] if action in ("apply", "undo", "redo", "save", "discard"):
                self._json(workspace.session(session_id).action(action, body))
            case ["api", "session", session_id, "mix"]:
                mix = workspace.session(session_id).save_mix(body, workspace.config)
                self._json(dict(tracks=mix))
            case ["api", "session", session_id, "export"]:
                export = workspace.session(session_id).export(body, workspace.jobs)
                self._json(dict(job=export), status=202)
            case ["api", "job", job_id, "cancel"]:
                self._json(dict(job=workspace.jobs.cancel(job_id)))
            case _:
                raise RequestError(404, "未找到此接口。", "route")

    def _get(self, route: list[str], query: dict) -> None:
        workspace = self.server.workspace
        if route[:2] == ["api", "ai"]:
            self._ai("GET")
            return
        match route:
            case ["api", "health"]:
                self._json(dict(ok=True, service="MuseSheet", app="MuseSheet", root=str(workspace.root), editorProtocol=7,
                                editorRevision=self.server.revision))
            case ["api", "catalog"]:
                self._json(workspace.catalog())
            case ["api", "instruments"]:
                from .score2audio.instruments import BANK, FLUID, PATCHES, SAMPLE_ROOTS, VOICE_PATCHES

                self._json(dict(programs={key: value[0] for key, value in PATCHES.items()},
                                voices={key: value[0] for key, value in VOICE_PATCHES.items()},
                                roots=SAMPLE_ROOTS, ready=BANK.is_file() and FLUID.is_file()))
            case ["api", "sample", program, pitch] if program.isascii() and program.isdigit() and pitch.isascii() and pitch.isdigit():
                from .score2audio.instruments import BANK, FLUID, sample

                if not BANK.is_file() or not FLUID.is_file():
                    raise RequestError(503, "交响音色运行时尚未安装。", "soundfont")
                self._file(sample(workspace.build / "editor" / "samples", int(program), int(pitch)), "audio/wav")
            case ["api", "session", session_id, endpoint] if endpoint in ("score.xml", "preview", "spans", "audit", "mix"):
                self._score(session_id, endpoint, query)
            case ["api", "song", song_id, "original"]:
                original = workspace.song(song_id).original()
                if original is None:
                    raise RequestError(404, "此曲目没有可打开的原谱。", "original")
                kind, path = original
                self._file(path, MEDIA_TYPES[kind], named=True)
            case ["api", "song", song_id, "artifact", kind] if kind in ARTIFACTS:
                file = workspace.song(song_id).file(f".{kind}")
                if file is None:
                    raise RequestError(404, "此曲目尚无该成品。", "artifact")
                self._file(file, MEDIA_TYPES[kind], named=True)
            case ["api", "jobs"]:
                self._json(dict(jobs=workspace.jobs.list()))
            case ["api", "job", job_id]:
                self._json(workspace.jobs.get(job_id))
            case ["api", "job", job_id, "artifact", kind] if kind in ARTIFACTS:
                self._file(workspace.jobs.staged_artifact(job_id, kind), MEDIA_TYPES[kind], named=True)
            case ["api", "job", job_id, "artifact", "filtered-pdf"]:
                self._file(workspace.jobs.staged_artifact(job_id, "filtered-pdf"), MEDIA_TYPES["pdf"], named=True)
            case _ if len(route) >= 2 and route[0] == "vendor" and route[1] == "shareagent":
                self._static(route[2:], self.server.vendor_web)
            case _ if route[0] != "api":
                self._static(route, self.server.web)
            case _:
                raise RequestError(404, "未找到此接口。", "route")

    def _score(self, session_id: str, endpoint: str, query: dict) -> None:
        workspace = self.server.workspace
        draft = workspace.session(session_id)
        with draft.lock, draft_lock(draft.song.work):
            draft._load()
            if "version" in query:
                draft.ensure_version(int(query["version"][0]))
            path, revision = draft.snapshot_ref()
        if endpoint == "preview":
            from .editor.playback import make_preview
            from .score2audio.config import config_revision

            key = (str(draft.directory), draft.song.name, revision, config_revision(workspace.config))
            with self.server.preview_lock:
                cached = self.server.preview_cache.pop(key, None)
                if cached is not None:
                    self.server.preview_cache[key] = cached
            if cached is None:
                xml = read_snapshot(path, revision)
                cached = make_preview(xml, draft.song.name, draft.directory / "preview", workspace.config)
                with self.server.preview_lock:
                    self.server.preview_cache[key] = cached
                    while len(self.server.preview_cache) > 8:
                        self.server.preview_cache.pop(next(iter(self.server.preview_cache)))
            self._json(cached)
            return
        if endpoint == "mix":
            self._json(dict(tracks=draft.mixer_view(workspace.config)))
            return
        if endpoint == "spans":
            start, count = int(query.get("start", ["0"])[0]), int(query.get("count", ["16"])[0])
            if start < 0 or not 1 <= count <= 96:
                raise RequestError(400, "显示的曲谱范围有误。", "window")
            self._json(projected_spans(path, revision, start, count))
            return
        if endpoint == "audit":
            self._json(projected_audit(path, revision))
            return
        if "start" in query or "count" in query:
            start, count = int(query.get("start", ["0"])[0]), int(query.get("count", ["16"])[0])
            if start < 0 or not 1 <= count <= 96:
                raise RequestError(400, "显示的曲谱范围有误。", "window")
            xml = projected_score(path, revision, start, count)
        else:
            xml = read_snapshot(path, revision)
        self._bytes(xml, "application/xml")

    def _static(self, route: list[str], files: dict[str, bytes]) -> None:
        parts = ["index.html"] if route == [""] else route
        if not parts or any(not x or x.startswith(".") or any(c in x for c in ("/", "\\", ":", "\0")) for x in parts):
            raise RequestError(404, "未找到页面资源。", "static")
        key = "/".join(parts)
        data = files.get(key)
        if data is None:
            raise RequestError(404, "未找到页面资源。", "static")
        self._bytes(data, self._asset_mimetype(key))

    @staticmethod
    def _asset_mimetype(key: str) -> str:
        if key.endswith(".js"):
            return "text/javascript"
        known = {"css": "text/css", "json": "application/json", "svg": "image/svg+xml"}
        return known.get(Path(key).suffix.lower().lstrip(".")) or mimetypes.guess_type(key)[0] or "application/octet-stream"

    def _headers(self, status: int, mimetype: str, size: int, **headers) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mimetype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data: blob:; media-src 'self' blob:; frame-src 'self' blob:; "
                         "worker-src 'self' blob:; object-src 'self'; base-uri 'none'; frame-ancestors 'self'")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()

    def _bytes(self, data: bytes, mimetype: str, *, status: int = 200) -> None:
        headers = {}
        if len(data) > 4096:
            headers["Vary"] = "Accept-Encoding"
            if accepts_gzip(self.headers.get("Accept-Encoding", "")):
                data = gzip.compress(data, compresslevel=1, mtime=0)
                headers["Content_Encoding"] = "gzip"
        with suppress(ConnectionError):
            self._headers(status, mimetype, len(data), **headers)
            if self.command != "HEAD":
                self.wfile.write(data)

    def _json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._bytes(data, "application/json; charset=utf-8", status=status)

    def _file(self, path: Path, mimetype: str, *, named: bool = False) -> None:
        with path.open("rb") as source:
            size = source.seek(0, 2)
            first, last = 0, size - 1
            status = 200
            extra = {"Accept_Ranges": "bytes"}
            if named:
                disposition = "attachment" if mimetype in ("audio/midi", "application/octet-stream") else "inline"
                extra["Content_Disposition"] = f"{disposition}; filename*=UTF-8''{quote(path.name, safe='')}"
            requested = self.headers.get("Range")
            if requested:
                try:
                    first, last = parse_byte_range(requested, size)
                except ValueError:
                    self._headers(416, mimetype, 0, Content_Range=f"bytes */{size}", **extra)
                    return
                status = 206
                extra["Content_Range"] = f"bytes {first}-{last}/{size}"
            remaining = last - first + 1
            self._headers(status, mimetype, remaining, **extra)
            if self.command != "HEAD":
                source.seek(first)
                while remaining:
                    chunk = source.read(min(remaining, 128 * 1024))
                    if not chunk:
                        return
                    self.wfile.write(chunk)
                    remaining -= len(chunk)


def reuse_editor(instance_file: Path, root: Path, open_browser: bool) -> bool:
    record = optional_json(instance_file)
    url = record.get("url")
    revision = record.get("editorRevision")
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d{1,5})/", url) if isinstance(url, str) else None
    if not match or not 0 < int(match[1]) <= 65535 or not isinstance(revision, str):
        return False
    connection = HTTPConnection("127.0.0.1", int(match[1]), timeout=1)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            return False
        health = json.loads(response.read(4096))
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        connection.close()
    if not (isinstance(health, dict) and health.get("service") == "MuseSheet"
            and health.get("root") == str(root) and health.get("editorRevision") == revision):
        return False
    print(f"[MuseSheet] {url}", flush=True)
    if open_browser:
        webbrowser.open(f"{url}?v={revision}")
    return True


def serve_editor(port: int, root: Path, work: Path, instance_file: Path, open_browser: bool) -> None:
    workspace = Workspace(root, work)
    try:
        with EditorHTTPServer(port, workspace) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            write_json(instance_file, dict(url=url, editorRevision=server.revision))
            print(f"[MuseSheet] {url}", flush=True)
            print("[MuseSheet] Press Ctrl+C to stop.", flush=True)
            if open_browser:
                threading.Thread(target=webbrowser.open, args=(f"{url}?v={server.revision}",),
                                 daemon=True).start()
            try:
                server.serve_forever()
            finally:
                instance_file.unlink(missing_ok=True)
    finally:
        try:
            runtime = getattr(workspace, "runtime", None)
            if runtime is not None:
                info = runtime.server_info()
                if isinstance(info, dict) and info.get("pid") == os.getpid():
                    with suppress(OSError):
                        (runtime.state_dir / "server.json").unlink(missing_ok=True)
        finally:
            workspace.jobs.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", type=Path, default=WORKSPACE, help="Use a separate working score catalog.")
    parser.add_argument("--work-dir", type=Path, help="Store generated files outside the score catalog.")
    parser.add_argument("--instance-file", type=Path, help="Register the local editor for start.bat.")
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    root = args.root.resolve()
    work = (args.work_dir or work_dir(root)).resolve()
    instance = args.instance_file or work / "instance.json"
    try:
        if reuse_editor(instance, root, args.open_browser):
            return 0
        with editor_instance_lock(work):
            if not reuse_editor(instance, root, args.open_browser):
                serve_editor(args.port, root, work, instance, args.open_browser)
    except KeyboardInterrupt:
        pass
    except TimeoutError:
        if reuse_editor(instance, root, args.open_browser):
            return 0
        print("[MuseSheet] The editor is initializing. Try again in a moment.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"[MuseSheet] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
