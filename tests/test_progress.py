import contextlib
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import progress
from app.editor.jobs import ExportQueue
from app.score2audio import render
from app.storage import sha_file
from app.tools import wash


class ProgressEventTests(unittest.TestCase):
    def test_emit_and_parse_progress_marker(self):
        with patch.dict(os.environ, {"MUSESHEET_JOB_PROGRESS": "1"}):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                progress.emit("render", "渲染分轨", percent=150, completed=2, total=4, unit="轨")
            line = stream.getvalue().strip()
        self.assertTrue(line.startswith(progress.PREFIX))
        self.assertEqual(progress.parse_line(line), {
            "stage": "render", "message": "渲染分轨", "active": True,
            "percent": 100.0, "completed": 2, "total": 4, "unit": "轨",
        })
        self.assertIsNone(progress.parse_line("ordinary line"))
        self.assertIsNone(progress.parse_line(progress.PREFIX + "not json"))

    def test_emit_is_opt_in_and_emitter_maps_range(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MUSESHEET_JOB_PROGRESS", None)
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                progress.emit("render", "hidden", percent=10)
            self.assertEqual(stream.getvalue(), "")
        with patch.dict(os.environ, {"MUSESHEET_JOB_PROGRESS": "1"}):
            stream = io.StringIO()
            emit = progress.emitter(20, 60, prefix="MP3 · ")
            with contextlib.redirect_stdout(stream):
                emit("render", "分轨 1/2", percent=50, completed=1, total=2)
            event = progress.parse_line(stream.getvalue().strip())
        self.assertEqual(event["percent"], 50.0)
        self.assertEqual(event["message"], "MP3 · 分轨 1/2")
        self.assertEqual(event["completed"], 1)
        self.assertEqual(event["total"], 2)

    def test_audio_workers_are_adaptive_and_overridable(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MUSESHEET_MP3_WORKERS", None)
            self.assertEqual(wash._audio_workers({}), 4)
            self.assertEqual(wash._audio_workers({"workers": 3}), 3)
            self.assertEqual(wash._audio_workers({"workers": "bad"}), 4)
            self.assertEqual(wash._audio_workers({"workers": 99}), 8)
        with patch.dict(os.environ, {"MUSESHEET_MP3_WORKERS": "6"}):
            self.assertEqual(wash._audio_workers({"workers": 2}), 6)

    def test_render_progress_reports_real_completion_order(self):
        events = []

        def listener(stage, message, **fields):
            events.append((stage, message, fields))

        def slow():
            time.sleep(0.12)
            return True

        def fast():
            time.sleep(0.02)
            return True

        failed = render._run([("slow", slow), ("fast", fast)], 2, listener)
        self.assertEqual(failed, [])
        self.assertEqual(events[0][2]["total"], 2)
        completed = [event for event in events if event[2].get("completed")]
        self.assertEqual([event[2]["completed"] for event in completed], [1, 2])
        self.assertIn("fast", completed[0][1])
        self.assertIn("slow", completed[1][1])
        self.assertTrue(all(event[2]["unit"] == "轨" for event in completed))


class ExportQueueProgressTests(unittest.TestCase):
    def test_job_progress_markers_map_formats_and_stay_out_of_log(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            program = root / "program"
            (program / "app" / "tools").mkdir(parents=True)
            (program / "app" / "__init__.py").write_text("", encoding="utf-8")
            (program / "app" / "tools" / "__init__.py").write_text("", encoding="utf-8")
            (program / "app" / "tools" / "wash.py").write_text(
                "import json, os, sys, time\n"
                "command = sys.argv[1]\n"
                "print(f'progress-env={os.environ.get(\"MUSESHEET_JOB_PROGRESS\")}', flush=True)\n"
                "event = dict(stage=command, message=f'正在{command} 1/2', percent=50,\n"
                "             completed=1, total=2, unit='轨')\n"
                "print('@@progress ' + json.dumps(event, ensure_ascii=False), flush=True)\n"
                "time.sleep(0.15)\n"
                "print('普通日志', flush=True)\n"
                "event = dict(stage=command, message=f'正在{command}', percent=100, active=False)\n"
                "print('@@progress ' + json.dumps(event, ensure_ascii=False), flush=True)\n",
                encoding="utf-8")
            config = root / "config.yaml"
            config.write_text("{}\n", encoding="utf-8")
            song = root / "content" / "Fixture"
            song.mkdir(parents=True)
            score = song / "Fixture.musicxml"
            score.write_bytes(b"<score-partwise/>")
            workspace = ExportQueue(root, script_root=program, config=config, work=root / "work")
            try:
                job = workspace.submit("Fixture", ["pdf", "mp3"], sha_file(score))
                deadline = time.monotonic() + 10
                seen_progress = None
                while time.monotonic() < deadline:
                    current = workspace.get(job["id"])
                    job = current
                    if current["status"] not in ("queued", "running"):
                        break
                    snapshot = current.get("progress") or {}
                    if "1/2" in snapshot.get("message", ""):
                        seen_progress = snapshot
                    if snapshot.get("stage") == "mp3" and snapshot.get("completed") == 1:
                        seen_progress = snapshot
                    time.sleep(0.02)
                self.assertEqual(job["status"], "succeeded")
                self.assertIsNotNone(seen_progress, job)
                self.assertEqual(seen_progress["unit"], "轨")
                self.assertEqual(seen_progress["completed"], 1)
                self.assertEqual(seen_progress["total"], 2)
                self.assertEqual(seen_progress["percent"], 63.1)
                self.assertEqual(job["progress"]["percent"], 100)
                self.assertFalse(job["progress"]["active"])
                self.assertIn("progress-env=1", job["lines"])
                self.assertIn("普通日志", job["lines"])
                self.assertFalse(any(line.startswith("@@progress") for line in job["lines"]))
                self.assertFalse(any(line.startswith("@@progress")
                                     for line in (root / "work" / "editor" / "jobs" / job["id"] / "job.log")
                                     .read_text(encoding="utf-8").splitlines()))
            finally:
                workspace.close()


if __name__ == "__main__":
    unittest.main()
