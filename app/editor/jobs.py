from __future__ import annotations

from collections import deque
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
import json
import os
import queue
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from urllib.parse import quote

from .. import progress
from ..project import config_path, work_dir
from ..score2audio.config import config_revision
from ..storage import read_json, sha_file, write_json


FORMATS = ("pdf", "midi", "mp3", "mp4")
PROGRESS_WEIGHTS = {"pdf": 16, "midi": 4, "mp3": 45, "mp4": 70}
JOB_ID = re.compile(r"[0-9a-f]{32}\Z")
JOB_FIELDS = ("id", "song", "kind", "status", "cancelable", "message", "outputs", "created")


def _terminal_progress(job: dict, status: str, message: str) -> dict:
    previous = job.get("progress") if isinstance(job.get("progress"), dict) else {}
    percent = previous.get("percent")
    if status == "succeeded":
        percent = 100.0
    elif not isinstance(percent, (int, float)):
        percent = 0.0
    return {"stage": status, "message": message, "percent": round(float(percent), 1),
            "active": False, "completed": None, "total": None, "etaSeconds": None}


class ExportQueue:

    def __init__(self, root: Path, *, script_root: Path | None = None, config: Path | None = None,
                 work: Path | None = None):
        self.root = root
        self.script_root = script_root or root
        self.work = work or work_dir(root)
        self.directory = self.work / "editor" / "jobs"
        self.config = config if config is not None else config_path(self.script_root)
        self._lock = threading.RLock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._jobs: dict[str, dict] = {}
        self._lines: dict[str, deque] = {}
        self._timing: dict[tuple[str, str], tuple[float, float]] = {}
        self._process: tuple[str, subprocess.Popen] | None = None
        self._closed = False
        if self.directory.is_dir():
            for path in self.directory.glob("*/job.json"):
                if not JOB_ID.fullmatch(path.parent.name):
                    continue
                try:
                    job = read_json(path)
                    if job.get("id") != path.parent.name or not all(key in job for key in JOB_FIELDS):
                        continue
                    if not isinstance(job["created"], str) or not isinstance(job["outputs"], list):
                        continue
                    if job["status"] in ("queued", "running"):
                        message = "服务结束前任务未完成，可重新导出。"
                        self._update(job, status="failed", cancelable=False, message=message,
                                     progress=_terminal_progress(job, "failed", message))
                except (OSError, ValueError):
                    continue
                self._jobs[job["id"]] = job
        self._worker = threading.Thread(target=self._work, name="MuseSheet exports", daemon=True)
        self._worker.start()

    def _update(self, job: dict, *, persist: bool = True, **fields) -> None:
        job.update(fields)
        if persist:
            write_json(self.directory / job["id"] / "job.json", job)

    def submit(self, song: str, formats, source_hash: str, *, visible_staves=None, audio=None) -> dict:
        formats = tuple(formats)
        if not formats or any(item not in FORMATS for item in formats):
            raise ValueError("导出格式无效。")
        formats = tuple(item for item in FORMATS if item in set(formats))
        kind = "+".join(formats)
        with self._lock:
            if self._closed:
                raise OSError("导出服务正在停止。")
            config_hash = config_revision(self.config)
            for job in self._jobs.values():
                if (job["status"] in ("queued", "running")
                        and (job["song"], job["kind"], job["source_hash"], job["config_hash"])
                            == (song, kind, source_hash, config_hash)
                        and job.get("visible_staves") == visible_staves and job.get("audio") == audio
                        and self._formats(job) == formats):
                    return self._public(job)
            job_id = uuid.uuid4().hex
            job = dict(id=job_id, song=song, kind=kind, source_hash=source_hash, config_hash=config_hash,
                       visible_staves=visible_staves, audio=audio, formats=list(formats),
                       status="queued", cancelable=True, message="等待导出", outputs=[],
                       progress={"stage": "queued", "message": "等待导出", "percent": 0.0,
                                 "active": False, "completed": None, "total": None, "etaSeconds": None},
                       created=datetime.now(UTC).isoformat())
            self._update(job)
            self._jobs[job_id] = job
            self._queue.put(job_id)
            return self._public(job)

    @staticmethod
    def _formats(job: dict) -> tuple[str, ...]:
        return tuple(job.get("formats") or ())

    def _public(self, job: dict) -> dict:
        result = {key: job[key] for key in JOB_FIELDS}
        snapshot = job.get("progress")
        if not isinstance(snapshot, dict):
            active = job["status"] in ("queued", "running")
            snapshot = {"stage": job["status"], "message": job["message"],
                        "percent": 100.0 if job["status"] == "succeeded" else 0.0,
                        "active": active, "completed": None, "total": None, "etaSeconds": None}
        result["progress"] = dict(snapshot)
        lines = self._lines.get(job["id"])
        if lines is None:
            path = self.directory / job["id"] / "job.log"
            with suppress(OSError):
                with path.open("rb") as handle:
                    size = handle.seek(0, os.SEEK_END)
                    handle.seek(max(size - 20000, 0))
                    lines = deque(handle.read().decode("utf-8", errors="replace").splitlines(), maxlen=60)
        result["lines"] = list(lines or ())
        return result

    def get(self, job_id: str) -> dict:
        with self._lock:
            return self._public(self._jobs[job_id])

    def list(self) -> list[dict]:
        with self._lock:
            latest = sorted(self._jobs.values(), key=lambda job: job["created"], reverse=True)[:25]
            return [self._public(job) for job in latest]

    def staged_artifact(self, job_id: str, kind: str) -> Path:
        with self._lock:
            job = self._jobs[job_id]
            filtered = kind == "filtered-pdf"
            extension = "pdf" if filtered else kind
            stage_name = job.get("filtered_stage" if filtered else "stage")
            if extension not in ("pdf", "midi", "mp3") or not stage_name:
                raise KeyError(kind)
            stage = self.work / "wash" / job["song"] / stage_name
            path = stage / f"{job['song']}.{extension}"
            proof = read_json(stage / "stage.json")
            if stage_name.startswith("audio-") and (
                    proof.get("input"), proof.get("config"), proof.get("audio")) != (
                        job["source_hash"], job["config_hash"], job["audio"]):
                raise FileNotFoundError(path)
            expected = (proof.get("files") or {}).get(extension)
            if not expected or not path.is_file() or sha_file(path) != expected:
                raise FileNotFoundError(path)
            return path

    def cancel(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs[job_id]
            if not job["cancelable"]:
                raise ValueError("此任务目前无法取消。")
            if job["status"] == "queued":
                snapshot = _terminal_progress(job, "cancelled", "已取消")
                self._update(job, status="cancelled", message="已取消", cancelable=False, progress=snapshot)
                return self._public(job)
            previous = dict(job.get("progress") or {})
            previous.update(message="正在取消", active=False, etaSeconds=None)
            self._update(job, cancel_requested=True, cancelable=False, message="正在取消", progress=previous)
            process = self._process[1] if self._process and self._process[0] == job_id else None
        if process is not None:
            self._terminate(process)
        return self.get(job_id)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for job in self._jobs.values():
                if job["status"] == "queued":
                    snapshot = _terminal_progress(job, "cancelled", "服务已停止")
                    self._update(job, status="cancelled", message="服务已停止", cancelable=False,
                                 progress=snapshot)
            current = self._process
            if current and self._jobs[current[0]]["cancelable"]:
                self._update(self._jobs[current[0]], cancel_requested=True, cancelable=False)
            else:
                current = None
        if current:
            self._terminate(current[1])
        self._queue.put(None)
        self._worker.join(timeout=3)

    def _work(self) -> None:
        while (job_id := self._queue.get()) is not None:
            with self._lock:
                job = self._jobs[job_id]
                if job["status"] != "queued":
                    continue
                self._update(job, status="running",
                             cancelable=bool({"mp3", "mp4"} & set(self._formats(job))),
                             message="正在准备导出",
                             progress={"stage": "prepare", "message": "正在准备导出", "percent": 0.0,
                                       "active": True, "completed": None, "total": None, "etaSeconds": None})
            try:
                self._execute(job)
            except Exception as exc:
                with self._lock:
                    if job.get("cancel_requested"):
                        snapshot = _terminal_progress(job, "cancelled", "已取消")
                        self._update(job, status="cancelled", message="已取消", cancelable=False,
                                     progress=snapshot)
                    else:
                        message = str(exc)
                        snapshot = _terminal_progress(job, "failed", message)
                        self._update(job, status="failed", message=message, cancelable=False,
                                     progress=snapshot)

    def _current(self, job: dict) -> bool:
        song = job["song"]
        path = self.root / "content" / song / f"{song}.musicxml"
        try:
            return (sha_file(path) == job["source_hash"]
                    and (config_revision(self.config)) == job["config_hash"])
        except FileNotFoundError:
            return False

    def _execute(self, job: dict) -> None:
        if not self._current(job):
            self._finish(job, "stale", "谱或播放配置已变更，请从当前版本重新导出。")
            return
        self._execute_formats(job, self._formats(job))

    def _execute_formats(self, job: dict, formats: tuple[str, ...]) -> None:
        song = job["song"]
        outputs = []
        for kind in formats:
            if job.get("cancel_requested") or not self._current(job):
                self._check_failure(job, "谱或播放配置已变更，本次结果未交付。", outputs)
                return
            if kind == "pdf":
                if job.get("visible_staves"):
                    rc, stage = self._run(job, "pdf", "--editor-staves", json.dumps(job["visible_staves"]),
                                          message="正在打印所选谱表")
                    if rc or not stage:
                        self._check_failure(job, "所选谱表的 A4 PDF 打印失败，查看任务日志。", outputs)
                        return
                    with self._lock:
                        self._update(job, filtered_stage=stage)
                    outputs.append(self._filtered_output(job))
                else:
                    rc, _ = self._run(job, "pdf", message="正在导出 PDF")
                    if rc:
                        self._check_failure(job, "PDF 导出失败，查看任务日志。", outputs)
                        return
                    outputs.append(dict(kind="pdf", url=f"/api/song/{quote(song, safe='')}/artifact/pdf"))
            elif kind == "midi":
                rc, _ = self._run(job, "midi", message="正在导出 MIDI")
                if rc:
                    self._check_failure(job, "MIDI 导出失败，查看任务日志。", outputs)
                    return
                outputs.append(dict(kind="midi", url=f"/api/song/{quote(song, safe='')}/artifact/midi"))
            elif kind == "mp3":
                if job.get("audio") is not None:
                    options = ["--audio-plan", json.dumps(job["audio"], ensure_ascii=False, separators=(",", ":"))]
                    if job["config_hash"] is not None:
                        options.extend(["--expected-config", job["config_hash"]])
                    rc, stage = self._run(job, "audio", *options, message="正在导出音频")
                    if rc or not stage:
                        self._check_failure(job, "音频导出失败。", outputs)
                        return
                    with self._lock:
                        self._update(job, stage=stage)
                    outputs.append(dict(kind="mp3", url=f"/api/job/{job['id']}/artifact/mp3"))
                else:
                    rc, _ = self._run(job, "mp3", message="正在导出 MP3")
                    if rc:
                        self._check_failure(job, "MP3 导出失败，查看任务日志。", outputs)
                        return
                    outputs.append(dict(kind="mp3", url=f"/api/song/{quote(song, safe='')}/artifact/mp3"))
            elif kind == "mp4":
                rc, _ = self._run(job, "mp4", message="正在导出 MP4 谱面视频")
                if rc:
                    self._check_failure(job, "MP4 导出失败，查看任务日志。", outputs)
                    return
                outputs.append(dict(kind="mp4", url=f"/api/song/{quote(song, safe='')}/artifact/mp4"))
        if job.get("cancel_requested"):
            self._check_failure(job, "已取消", outputs)
            return
        if not self._current(job):
            self._finish(job, "stale", "导出后谱或播放配置已变更。", outputs=outputs)
            return
        self._finish(job, "succeeded", "导出完成", outputs=outputs)

    @staticmethod
    def _filtered_output(job):
        return dict(kind="pdf", label="所选谱表 PDF", url=f"/api/job/{job['id']}/artifact/filtered-pdf")

    def _check_failure(self, job: dict, message: str, outputs=None) -> None:
        outputs = list(outputs or ([self._filtered_output(job)] if job.get("filtered_stage") else []))
        if job.get("cancel_requested"):
            self._finish(job, "cancelled", "已取消", outputs=outputs)
        elif not self._current(job):
            self._finish(job, "stale", "权威谱或播放配置已变更，本次结果未交付。", outputs=outputs)
        else:
            self._finish(job, "failed", message, outputs=outputs)

    def _finish(self, job: dict, status: str, message: str, **details) -> None:
        with self._lock:
            previous = job.get("progress") if isinstance(job.get("progress"), dict) else {}
            snapshot = _terminal_progress(job, status, message)
            if status == "failed" and isinstance(previous.get("percent"), (int, float)):
                snapshot["percent"] = round(float(previous["percent"]), 1)
            self._update(job, status=status, message=message, cancelable=False,
                         progress=snapshot, **details)

    def _span(self, job: dict, kind: str) -> tuple[float, float]:
        key = "mp3" if kind == "audio" else kind
        formats = self._formats(job)
        weights = {item: PROGRESS_WEIGHTS.get(item, 10) for item in formats}
        total = float(sum(weights.values())) or 1.0
        if key not in weights:
            return 0.0, 100.0
        before = sum(weights[item] for item in formats[:formats.index(key)])
        return before * 100.0 / total, weights[key] * 100.0 / total

    def _apply_progress(self, job: dict, kind: str, event: dict) -> None:
        base, span = self._span(job, kind)
        previous = job.get("progress") if isinstance(job.get("progress"), dict) else {}
        percent = event.get("percent")
        mapped = None
        if isinstance(percent, (int, float)):
            mapped = base + max(0.0, min(100.0, float(percent))) * span / 100.0
        if mapped is None:
            prior = previous.get("percent")
            mapped = float(prior) if isinstance(prior, (int, float)) else base
        prior_percent = previous.get("percent")
        if isinstance(prior_percent, (int, float)):
            mapped = max(mapped, float(prior_percent))
        message = str(event.get("message") or previous.get("message") or job["message"])
        stage = str(event.get("stage") or kind)
        now = time.monotonic()
        eta = None
        child = event.get("percent")
        timing_key = (job["id"], kind)
        if isinstance(child, (int, float)):
            child = max(0.0, min(100.0, float(child)))
            started, start_percent = self._timing.get(timing_key, (now, child))
            if timing_key not in self._timing:
                self._timing[timing_key] = (now, child)
            elif child > start_percent + 0.5 and now > started + 0.5:
                eta = (now - started) * (100.0 - child) / (child - start_percent)
        snapshot = {"stage": stage, "kind": "mp3" if kind == "audio" else kind,
                    "message": message, "percent": round(min(99.9, mapped), 1),
                    "active": bool(event.get("active", True)) and not job.get("cancel_requested"),
                    "completed": event.get("completed"), "total": event.get("total"),
                    "unit": event.get("unit") or ("秒" if stage == "video" else None),
                    "etaSeconds": round(float(eta), 1) if eta is not None and eta < 86400 else None}
        self._update(job, persist=False, message=message, progress=snapshot)

    def _run(self, job: dict, kind: str, *arguments: str, message: str) -> tuple[int, str | None]:
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
                   MUSESHEET_CONTENT_DIR=str(self.root / "content"),
                   MUSESHEET_WASH_DIR=str(self.work / "wash"),
                   MUSESHEET_CONFIG_PATH=str(self.config), MUSESHEET_WAIT_FOR_RENDERER="1",
                   MUSESHEET_JOB_PROGRESS="1")
        command = [sys.executable, "-m", "app.tools.wash", kind,
                   "--expected-source", job["source_hash"], *arguments, "--", job["song"]]
        launch = dict(creationflags=subprocess.CREATE_NO_WINDOW) if os.name == "nt" else dict(start_new_session=True)
        path = self.directory / job["id"] / "job.log"
        with self._lock:
            if job.get("cancel_requested"):
                return 1, None
            base, _ = self._span(job, kind)
            snapshot = {"stage": kind, "kind": "mp3" if kind == "audio" else kind,
                        "message": message, "percent": round(base, 1), "active": True,
                        "completed": None, "total": None, "etaSeconds": None}
            self._update(job, message=message, progress=snapshot)
            process = subprocess.Popen(command, cwd=self.script_root, env=env, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                       errors="replace", **launch)
            self._process = (job["id"], process)
        stage = None
        try:
            with path.open("a", encoding="utf-8") as log, process.stdout as output:
                for raw in output:
                    line = raw.rstrip()
                    if not line:
                        continue
                    if line.startswith(progress.PREFIX):
                        event = progress.parse_line(line)
                        if event:
                            with self._lock:
                                self._apply_progress(job, kind, event)
                        continue
                    log.write(line + "\n")
                    log.flush()
                    with self._lock:
                        self._lines.setdefault(job["id"], deque(maxlen=60)).append(line[:1200])
                    if line.startswith(("暂存验收通过：", "所选谱表的 A4 校样暂存通过：", "分声部导出暂存通过：")):
                        candidate = Path(line.partition("：")[2].strip()).resolve()
                        parent = (self.work / "wash" / job["song"]).resolve()
                        if (candidate.parent == parent and candidate.name.startswith(("publish-", "print-", "audio-"))
                                and (candidate / "stage.json").is_file()):
                            stage = candidate.name
            return process.wait(), stage
        finally:
            if process.poll() is None:
                self._terminate(process)
                process.wait()
            with self._lock:
                self._process = None
