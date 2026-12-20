from __future__ import annotations

import json
import os
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from app.ai.plugin import MAX_COMMANDS, MuseSheetPlugin
from app.project import work_dir
from app.server import EditorHTTPServer, WORKSPACE, Workspace
from app.vendor.shareagent.runtime import APIError, Runtime
from app.vendor.shareagent.runtime.driver import DriverCancelled, DriverResult
from app.vendor.shareagent.runtime.mcp import forward as mcp_forward


def example_score() -> bytes:
    root = ET.Element("score-partwise", version="4.0")
    ET.SubElement(ET.SubElement(root, "work"), "work-title").text = "校谱示例"
    defaults = ET.SubElement(root, "defaults")
    scaling = ET.SubElement(defaults, "scaling")
    ET.SubElement(scaling, "millimeters").text = "7"
    ET.SubElement(scaling, "tenths").text = "40"
    parts = ET.SubElement(root, "part-list")
    for identifier, name in (("P1", "Soprano"), ("P2", "Piano")):
        ET.SubElement(ET.SubElement(parts, "score-part", id=identifier), "part-name").text = name
    melodies = (
        ("CDEG", "FEDC", "DEFE", "DCCC"),
        ("CCGE", "AFFC", "GGBD", "GCCC"),
    )
    words = iter("晨光照进窗前清风吹过山间一起歌唱")
    for index, passage in enumerate(melodies, 1):
        part = ET.SubElement(root, "part", id=f"P{index}")
        for measure_index, notes in enumerate(passage, 1):
            measure = ET.SubElement(part, "measure", number=str(measure_index))
            if measure_index == 1:
                attributes = ET.SubElement(measure, "attributes")
                ET.SubElement(attributes, "divisions").text = "4"
                ET.SubElement(ET.SubElement(attributes, "key"), "fifths").text = "0"
                time_el = ET.SubElement(attributes, "time")
                ET.SubElement(time_el, "beats").text = "4"
                ET.SubElement(time_el, "beat-type").text = "4"
                clef = ET.SubElement(attributes, "clef")
                ET.SubElement(clef, "sign").text = "G" if index == 1 else "F"
                ET.SubElement(clef, "line").text = "2" if index == 1 else "4"
                if index == 1:
                    direction = ET.SubElement(measure, "direction")
                    direction_type = ET.SubElement(direction, "direction-type")
                    metronome = ET.SubElement(direction_type, "metronome")
                    ET.SubElement(metronome, "beat-unit").text = "quarter"
                    ET.SubElement(metronome, "per-minute").text = "96"
                    ET.SubElement(direction, "sound", tempo="96")
            for step in notes:
                note = ET.SubElement(measure, "note")
                pitch = ET.SubElement(note, "pitch")
                ET.SubElement(pitch, "step").text = step
                ET.SubElement(pitch, "octave").text = "4" if index == 1 else "3"
                ET.SubElement(note, "duration").text = "4"
                ET.SubElement(note, "type").text = "quarter"
                if index == 1:
                    ET.SubElement(ET.SubElement(note, "lyric", number="1"), "text").text = next(words)
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def pitch_command(note_id: str, step: str, octave: int = 4, alter: int = 0) -> dict:
    return {"type": "pitch", "id": note_id, "step": step, "alter": alter, "octave": octave}


def make_workspace(root: Path, state_dir: Path | None = None) -> tuple[Workspace, Runtime]:
    work = work_dir(root)
    workspace = Workspace(root, work)
    state = state_dir if state_dir is not None else root / ".shareagent"
    runtime = Runtime(
        WORKSPACE,
        host=workspace.ai_host,
        state_dir=state,
        config={"backend": "qoder", "max_prompt_chars": 60000, "timeout_seconds": 5},
    )
    workspace.runtime = runtime
    workspace.ai_host.runtime = runtime
    return workspace, runtime


class FakeDriver:

    instances: list["FakeDriver"] = []
    behavior = None
    runtime = None
    block_started = threading.Event()

    def __init__(self, root, *, backend="", config=None):
        self.root = Path(root)
        self.backend = backend
        self.config = config or {}
        self.calls: list[dict] = []
        self.cancel_event = threading.Event()
        self.proposed_id = ""
        self.mcp_server: dict = {}
        self.context: dict = {}
        FakeDriver.instances.append(self)

    @classmethod
    def reset(cls):
        cls.instances = []
        cls.behavior = None
        cls.runtime = None
        cls.block_started = threading.Event()

    def available(self):
        return True, "fake AI driver"

    def cancel(self):
        self.cancel_event.set()
        return True

    def run(self, prompt, *, mcp_config, session_uuid="", resume_id="", on_event=None):
        config = json.loads(Path(mcp_config).read_text(encoding="utf-8"))
        self.calls.append({
            "prompt": prompt,
            "mcp_config": Path(mcp_config),
            "session_uuid": session_uuid,
            "resume_id": resume_id,
            "mcp_server": config["mcpServers"]["shareagent"],
            "env": config["mcpServers"]["shareagent"]["env"],
        })
        if FakeDriver.behavior is not None:
            return FakeDriver.behavior(self, on_event)
        if on_event:
            on_event({"type": "text_delta", "text": "完成"})
        return DriverResult(output="完成", session_id="fake-native-session")


def propose_behavior(runtime: Runtime, commands: list[dict], title: str = "AI 修改"):
    def behavior(driver: FakeDriver, on_event):
        env = driver.calls[-1]["env"]
        driver.mcp_server = driver.calls[-1]["mcp_server"]
        driver.context = runtime.call_tool(
            "score.context", {}, {"run_id": env["SHAREAGENT_RUN_ID"], "session_id": env["SHAREAGENT_SESSION_ID"]}
        )
        result = runtime.call_tool(
            "score.propose_commands",
            {"commands": commands, "title": title, "summary": "本轮摘要"},
            {"run_id": env["SHAREAGENT_RUN_ID"], "session_id": env["SHAREAGENT_SESSION_ID"]},
        )
        driver.proposed_id = result["id"]
        if on_event:
            on_event({"type": "text_delta", "text": "已提交修改提案"})
        return DriverResult(output="已提交修改提案", session_id="fake-native-session")
    return behavior


def blocking_behavior(driver: FakeDriver, on_event):
    FakeDriver.block_started.set()
    if not driver.cancel_event.wait(timeout=5):
        raise DriverCancelled("测试超时")
    raise DriverCancelled("任务已取消")


def wait_run(runtime: Runtime, run_id: str, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    after = 0
    events: list[dict] = []
    while time.monotonic() < deadline:
        payload = runtime.run_payload(run_id, after)
        events.extend(payload.get("events") or [])
        after = payload.get("next", after)
        if payload.get("status") != "running" and events:
            payload["events"] = events
            return payload
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not finish")


class PluginTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.song_dir = self.root / "content" / "Test"
        self.song_dir.mkdir(parents=True)
        self.source = self.song_dir / "Test.musicxml"
        self.original_xml = example_score()
        self.source.write_bytes(self.original_xml)
        self.workspace, self.runtime = make_workspace(self.root)
        self.opened = self.workspace.open("Test")
        self.draft = self.workspace.session(self.opened["session"])
        self.plugin = self.runtime.plugin
        FakeDriver.reset()

    def tearDown(self):
        self.workspace.jobs.close()
        FakeDriver.reset()
        self.tmp.cleanup()

    @property
    def state_dir(self) -> Path:
        return Path(self.runtime.state_dir)

    def cache_files(self, change_id: str) -> tuple[Path, Path]:
        base = self.state_dir / "cache" / "previews"
        return base / f"{change_id}.musicxml", base / f"{change_id}.json"

    def propose(self, commands, **extra) -> dict:
        args = {"commands": commands, **extra}
        result = self.runtime.call_tool("score.propose_commands", args, {})
        return result


class MuseSheetPluginTests(PluginTestBase):
    def test_context_reference_and_proposal_validation(self):
        ctx = self.runtime.call_tool("score.context", {}, {})
        self.assertTrue(ctx["ok"])
        self.assertEqual(ctx["song"], "Test")
        self.assertEqual(ctx["version"], self.opened["version"])
        self.assertEqual(ctx["revision"], self.opened["revision"])
        names = {tool["name"] for tool in self.runtime.tool_definitions()}
        self.assertIn("score.context", names)
        self.assertIn("score.propose_commands", names)
        self.assertNotIn("score.command_reference", names)
        reference = (WORKSPACE / "app/ai/COMMAND_REFERENCE.md").read_text(encoding="utf-8")
        self.assertIn("score.propose_commands", reference)
        self.assertIn("write-passage", reference)

        before_count = len(self.runtime.changes.list())
        proposed = self.propose(
            [pitch_command("0:0:0", "E")], title="改音", summary="把 C 改成 E", reason="测试"
        )
        change_id = proposed["id"]
        stored = self.runtime.changes.get(change_id)
        self.assertEqual(stored["kind"], "score_commands")
        self.assertEqual(stored["status"], "proposed")
        self.assertEqual(stored["files"], [])
        self.assertEqual(stored["title"], "改音")
        self.assertEqual(stored["payload"]["base_revision"], self.opened["revision"])
        self.assertEqual(stored["payload"]["base_version"], self.opened["version"])
        self.assertEqual(stored["payload"]["count"], 1)
        self.assertEqual(stored["payload"]["types"], ["pitch"])
        self.assertEqual(stored["payload"]["reason"], "测试")
        self.assertTrue(any("修改音高" in line and "E4" in line for line in stored["payload"]["summary"]))
        xml_path, meta_path = self.cache_files(change_id)
        self.assertTrue(xml_path.is_file())
        self.assertIn(b"<step>E</step>", xml_path.read_bytes())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["id"], change_id)
        self.assertEqual(meta["base_revision"], self.opened["revision"])
        self.assertIn("index", meta)
        self.assertEqual(len(self.runtime.changes.list()), before_count + 1)

        with self.assertRaises(APIError) as invalid:
            self.propose([pitch_command("9:9:9", "E")])
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(invalid.exception.code, "command")
        self.assertIn("找不到选中的音符", invalid.exception.message)

        with self.assertRaises(APIError) as unknown:
            self.propose([{"type": "not-a-real-command"}])
        self.assertEqual(unknown.exception.status, 422)
        self.assertEqual(unknown.exception.code, "command")

        with self.assertRaises(APIError) as noop:
            self.propose([pitch_command("0:0:0", "C")])
        self.assertEqual(noop.exception.status, 422)
        self.assertIn("未改变", noop.exception.message)

        for bad in ([], "bad", [{"id": "0:0:0"}], ["not-an-object"]):
            with self.assertRaises(APIError) as rejected:
                self.propose(bad)
            self.assertEqual(rejected.exception.status, 422)
        with self.assertRaises(APIError):
            self.runtime.call_tool("score.propose_commands", {}, {})
        with self.assertRaises(APIError):
            self.runtime.call_tool("score.propose_commands", {"title": "empty"}, {})
        self.assertEqual(len(self.runtime.changes.list()), before_count + 1)

        with self.assertRaises(APIError) as too_many:
            self.propose([pitch_command("0:0:0", "D")] * (MAX_COMMANDS + 1))
        self.assertEqual(too_many.exception.status, 422)
        self.assertIn(str(MAX_COMMANDS), too_many.exception.message)
        with self.assertRaises(APIError) as too_large:
            self.propose([{"type": "metadata", "title": "x" * (2 * 1024 * 1024)}])
        self.assertEqual(too_large.exception.status, 422)
        self.assertIn("超过", too_large.exception.message)

        batch = self.runtime.call_tool("score.propose_commands", {
            "score_commands": {"type": "batch", "commands": [
                pitch_command("0:0:0", "A"), pitch_command("0:0:1", "B"),
            ]},
            "title": "批量修改",
        }, {})
        batch_change = self.runtime.changes.get(batch["id"])
        self.assertEqual(batch_change["payload"]["count"], 2)
        self.assertEqual(batch_change["payload"]["types"], ["pitch", "pitch"])
        batch_xml, _ = self.cache_files(batch["id"])
        self.assertIn(b"<step>A</step>", batch_xml.read_bytes())
        self.assertIn(b"<step>B</step>", batch_xml.read_bytes())
        batch_preview = self.runtime.preview_change(batch["id"], {"start": "0", "count": "1"})
        notes = batch_preview["preview"]["index"]["parts"][0]["measures"][0]["notes"]
        self.assertEqual(notes[0]["step"], "A")
        self.assertEqual(notes[1]["step"], "B")

        forwarded = self.runtime.call_tool("changes.propose", {
            "commands": [pitch_command("0:0:2", "F")],
        }, {})
        self.assertEqual(forwarded["kind"], "score_commands")
        forwarded_change = self.runtime.changes.get(forwarded["id"])
        self.assertEqual(forwarded_change["payload"]["base_revision"], self.opened["revision"])
        self.assertEqual(forwarded_change["title"], "乐谱修改")

        with self.assertRaises(APIError):
            self.plugin.validate_change({
                "kind": "score_commands", "id": "../evil",
                "payload": {"commands": [pitch_command("0:0:0", "E")],
                            "base_revision": "a" * 64, "base_version": 1},
            })
        with self.assertRaises(APIError):
            self.plugin.validate_change({
                "kind": "score_commands", "files": [{"path": "x.txt", "action": "write"}],
                "payload": {"commands": [pitch_command("0:0:0", "E")],
                            "base_revision": "a" * 64, "base_version": 1},
            })
        with self.assertRaises(APIError):
            self.plugin.validate_change({"kind": "unknown", "payload": {}})
        with self.assertRaises((APIError, ValueError)):
            self.plugin.validate_change({
                "kind": "text_files", "files": [{"path": ".shareagent/server.json", "action": "write"}],
            })
        for bad_path in (".shareagent/server.json", "../outside.txt", "secret.txt"):
            with self.assertRaises((APIError, ValueError)):
                self.runtime.call_tool("changes.propose", {
                    "files": [{"path": bad_path, "content": "x"}],
                }, {})

    def test_apply_updates_draft_without_saving_and_keeps_undo_history(self):
        change_id = self.propose([pitch_command("0:0:0", "E")])["id"]
        applied = self.runtime.apply_change(change_id, {"version": self.opened["version"]})
        self.assertTrue(applied["ok"])
        result = applied["result"]
        self.assertEqual(result["version"], self.opened["version"] + 1)
        self.assertTrue(result["dirty"])
        self.assertTrue(result["ai_applied"])
        self.assertEqual(result["change_id"], change_id)
        self.assertIn("未保存", applied["message"])
        self.assertEqual(result["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(self.runtime.changes.get(change_id)["status"], "applied")
        self.assertEqual(self.source.read_bytes(), self.original_xml)
        self.assertEqual(result["source_hash"], self.opened["source_hash"])
        self.assertTrue(result["dirty"])
        xml_path, meta_path = self.cache_files(change_id)
        self.assertFalse(xml_path.exists())
        self.assertFalse(meta_path.exists())

        draft = self.workspace.session(self.opened["session"])
        self.assertTrue(draft.state()["can_undo"])
        undone = draft.action("undo", {"version": result["version"]})
        self.assertTrue(undone["can_redo"])
        self.assertEqual(undone["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "C")
        redone = draft.action("redo", {"version": undone["version"]})
        self.assertEqual(redone["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        second_id = self.propose([pitch_command("0:0:1", "A")])["id"]
        with self.assertRaises(APIError) as stale:
            self.runtime.apply_change(second_id, {"version": redone["version"] + 10})
        self.assertEqual(stale.exception.status, 409)
        self.assertEqual(stale.exception.code, "draft_version")
        current = draft.state()
        self.assertEqual(current["index"]["parts"][0]["measures"][0]["notes"][1]["step"], "D")
        applied_second = self.runtime.apply_change(second_id, {"version": redone["version"]})
        self.assertEqual(applied_second["result"]["index"]["parts"][0]["measures"][0]["notes"][1]["step"], "A")
        self.assertEqual(self.source.read_bytes(), self.original_xml)

    def test_conflict_never_overwrites_newer_edits_and_discard_cleans_cache(self):
        change_id = self.propose([pitch_command("0:0:0", "E")])["id"]
        draft = self.workspace.session(self.opened["session"])
        edited = draft.action("apply", {
            "version": self.opened["version"],
            "command": pitch_command("0:0:0", "G"),
        })
        self.assertNotEqual(edited["revision"], self.opened["revision"])
        with self.assertRaises(APIError) as conflict:
            self.runtime.apply_change(change_id, {"version": edited["version"]})
        self.assertEqual(conflict.exception.status, 409)
        self.assertEqual(conflict.exception.code, "ai_conflict")
        self.assertIn("草稿已变化", conflict.exception.message)
        self.assertEqual(conflict.exception.extra["base_revision"], self.opened["revision"])
        self.assertEqual(conflict.exception.extra["revision"], edited["revision"])
        state = draft.state()
        self.assertEqual(state["revision"], edited["revision"])
        self.assertEqual(state["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "G")
        self.assertEqual(self.runtime.changes.get(change_id)["status"], "proposed")
        xml_path, meta_path = self.cache_files(change_id)
        self.assertTrue(xml_path.is_file() and meta_path.is_file())
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        discarded = self.runtime.discard_change(change_id)
        self.assertTrue(discarded["ok"])
        self.assertEqual(self.runtime.changes.get(change_id)["status"], "discarded")
        self.assertFalse(xml_path.exists())
        self.assertFalse(meta_path.exists())
        with self.assertRaises(APIError) as gone:
            self.runtime.preview_change(change_id, {})
        self.assertEqual(gone.exception.status, 404)

        second_id = self.propose([pitch_command("0:0:1", "F")])["id"]
        with draft.lock:
            draft._load()
            draft._commit(dict(draft.data, version=draft.data["version"] + 1))
        bumped = draft.state()
        with self.assertRaises(APIError) as version_conflict:
            self.runtime.apply_change(second_id, {})
        self.assertEqual(version_conflict.exception.status, 409)
        self.assertEqual(version_conflict.exception.code, "ai_conflict")
        self.assertEqual(draft.state()["revision"], bumped["revision"])
        self.assertEqual(draft.state()["index"]["parts"][0]["measures"][0]["notes"][1]["step"], "D")
        self.runtime.discard_change(second_id)

        third_id = self.propose([pitch_command("0:0:2", "A")])["id"]
        xml3, meta3 = self.cache_files(third_id)
        self.assertTrue(xml3.is_file() and meta3.is_file())
        self.plugin.undo_change(self.runtime.changes.get(third_id))
        self.assertFalse(xml3.exists())
        self.assertFalse(meta3.exists())

    def test_preview_windows_errors_and_limits(self):
        change_id = self.propose([pitch_command("0:0:0", "E")])["id"]
        payload = self.runtime.preview_change(change_id, {"start": "0", "count": "1"})
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["change_id"], change_id)
        preview = payload["preview"]
        self.assertFalse(preview["live"])
        self.assertEqual(preview["change_id"], change_id)
        self.assertEqual(preview["base_revision"], self.opened["revision"])
        self.assertEqual(preview["base_version"], self.opened["version"])
        self.assertEqual(preview["count"], 1)
        self.assertEqual(preview["types"], ["pitch"])
        self.assertTrue(preview["fingerprint"])
        self.assertIsInstance(preview["spans"], list)
        root = ET.fromstring(preview["xml"])
        self.assertEqual(root.tag.split("}")[-1], "score-partwise")
        notes = root.findall(".//note")
        self.assertTrue(notes)
        self.assertEqual(notes[0].findtext("./pitch/step"), "E")
        self.assertEqual(preview["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")

        second_page = self.runtime.preview_change(change_id, {"start": "1", "count": "1"})["preview"]
        page_root = ET.fromstring(second_page["xml"])
        page_notes = page_root.findall(".//note")
        self.assertEqual(page_notes[0].findtext("./pitch/step"), "F")
        default_page = self.runtime.preview_change(change_id, {})["preview"]
        self.assertIn("<step>E</step>", default_page["xml"])

        for query in (
            {"start": "-1", "count": "1"},
            {"start": "0", "count": "0"},
            {"start": "0", "count": "97"},
            {"start": "x", "count": "1"},
            {"start": "0", "count": "x"},
        ):
            with self.assertRaises(APIError) as bad_window:
                self.runtime.preview_change(change_id, query)
            self.assertEqual(bad_window.exception.status, 400)
            self.assertEqual(bad_window.exception.code, "window")
            self.assertIn("曲谱范围无效", bad_window.exception.message)

        with self.assertRaises(APIError) as missing:
            self.runtime.preview_change("chg_missing", {})
        self.assertEqual(missing.exception.status, 404)

        xml_path, _ = self.cache_files(change_id)
        xml_path.unlink()
        with self.assertRaises(APIError) as no_cache:
            self.runtime.preview_change(change_id, {})
        self.assertEqual(no_cache.exception.status, 404)
        self.assertEqual(no_cache.exception.code, "preview_unavailable")
        self.assertIsNone(self.plugin.preview_change({"kind": "text_files", "status": "proposed"}, {}))

        applied_id = self.propose([pitch_command("0:0:1", "A")])["id"]
        self.runtime.apply_change(applied_id, {})
        with self.assertRaises(APIError) as applied_preview:
            self.runtime.preview_change(applied_id, {})
        self.assertEqual(applied_preview.exception.status, 404)
        self.assertEqual(applied_preview.exception.code, "preview_unavailable")

    def test_prepare_run_context_skills_references_and_fake_driver_flow(self):
        (self.song_dir / "Test-orig.pdf").write_bytes(b"%PDF-1.4 reference")
        (self.song_dir / "Test-ocr.xml").write_text("<score-partwise/>", encoding="utf-8")
        (self.song_dir / "Test-ocr.txt").write_text("ocr text", encoding="utf-8")
        (self.song_dir / "Test-photoscore.xml").write_text("<score-partwise/>", encoding="utf-8")
        (self.song_dir / "Test-scan.xml").write_text("<score-partwise/>", encoding="utf-8")
        (self.song_dir / "Test-empty-orig.pdf").write_bytes(b"")
        (self.song_dir / "Test-unrelated.pdf").write_bytes(b"%PDF-1.4 unrelated")
        (self.song_dir / "Other-orig.pdf").write_bytes(b"%PDF-1.4 other")
        (self.song_dir / "Test-dir-orig.pdf").mkdir()

        FakeDriver.runtime = self.runtime
        FakeDriver.behavior = propose_behavior(self.runtime, [pitch_command("0:0:0", "E")], title="改音")
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            started = self.runtime.start_run(
                "把第一个音改成 E4",
                skills=["clean-score"],
                context={
                    "selected": ["0:0:0"], "focusId": "0:0:0",
                    "passage": {"start": 0, "end": 0, "staves": [[0, 1]]},
                    "song": "Test", "session": self.opened["session"],
                    "revision": self.opened["revision"], "version": self.opened["version"],
                },
            )
            run_id = started["run"]["id"]
            sid = started["run"]["session_id"]
            done = wait_run(self.runtime, run_id)

        self.assertEqual(done["status"], "done")
        self.assertEqual(done["output"], "已提交修改提案")
        done_event = [event for event in done["events"] if event.get("type") == "done"][-1]
        self.assertEqual(done_event["changes"][0]["id"], FakeDriver.instances[-1].proposed_id)
        driver = FakeDriver.instances[-1]
        call = driver.calls[-1]
        self.assertEqual(call["prompt"].count("score.propose_commands") >= 1, True)
        self.assertIn("技能：clean-score", call["prompt"])
        self.assertIn("全谱精修", call["prompt"])
        self.assertIn("把第一个音改成 E4", call["prompt"])
        self.assertIn("## 项目说明", call["prompt"])
        self.assertEqual(call["mcp_server"]["args"][0:1], ["-u"])
        self.assertEqual(Path(call["mcp_server"]["args"][1]).resolve(), (WORKSPACE / "app/vendor/shareagent/runtime/mcp.py").resolve())
        self.assertEqual(call["mcp_server"]["args"][2:4], ["--root", str(WORKSPACE)])
        self.assertEqual(call["env"]["SHAREAGENT_RUN_ID"], run_id)
        self.assertEqual(call["env"]["SHAREAGENT_SESSION_ID"], sid)
        self.assertEqual(call["session_uuid"], sid)

        context_dir = self.state_dir / "runs" / run_id / "context"
        expected_files = {
            "info.json", "selection.json", "score-outline.md", "score-index.json", "draft.musicxml",
            "COMMAND_REFERENCE.md", "AI_SCORE_WORKFLOW.md", "reference", "skills",
        }
        self.assertEqual({path.name for path in context_dir.iterdir()}, expected_files)
        self.assertEqual((context_dir / "draft.musicxml").read_bytes(), self.original_xml)
        self.assertIn("score.propose_commands", (context_dir / "score-outline.md").read_text(encoding="utf-8"))
        self.assertIn("当前选区：第 1 小节（索引 0）", (context_dir / "score-outline.md").read_text(encoding="utf-8"))
        info = json.loads((context_dir / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["song"], "Test")
        self.assertEqual(info["skill"], "clean-score")
        self.assertEqual(info["selectedSkills"], ["clean-score"])
        self.assertEqual(info["skills"], ["audit-score", "clean-score", "rewrite-passage", "transcribe-score"])
        self.assertEqual(info["runId"], run_id)
        self.assertEqual(info["workflowId"], "")
        expected_refs = {"Test-orig.pdf", "Test-ocr.xml", "Test-ocr.txt", "Test-photoscore.xml", "Test-scan.xml"}
        self.assertEqual({item["name"] for item in info["references"]}, expected_refs)
        selection = json.loads((context_dir / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(selection["selection"]["selectedCount"], 1)
        self.assertEqual(selection["selectedNotes"][0]["id"], "0:0:0")
        self.assertEqual(selection["selection"]["passage"]["start"], 0)
        self.assertEqual({item["name"] for item in selection["reference"]}, expected_refs)
        score_index = json.loads((context_dir / "score-index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(score_index["parts"]), 2)
        self.assertEqual(score_index["parts"][0]["measures"][0]["notes"][0]["id"], "0:0:0")
        self.assertIn("score.propose_commands", (context_dir / "COMMAND_REFERENCE.md").read_text(encoding="utf-8"))
        self.assertIn(".shareagent", (context_dir / "AI_SCORE_WORKFLOW.md").read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(path.name for path in (context_dir / "skills").iterdir() if path.is_dir()),
            ["audit-score", "clean-score", "rewrite-passage", "transcribe-score"],
        )
        self.assertIn(
            "score.propose_commands",
            (context_dir / "skills" / "clean-score" / "SKILL.md").read_text(encoding="utf-8"),
        )
        reference_dir = context_dir / "reference"
        manifest = json.loads((reference_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["song"], "Test")
        self.assertEqual({item["name"] for item in manifest["files"]}, expected_refs)
        self.assertEqual(
            {path.name for path in reference_dir.iterdir()}, expected_refs | {"manifest.json"}
        )
        for name in expected_refs:
            self.assertEqual((reference_dir / name).read_bytes(), (self.song_dir / name).read_bytes())

        self.assertTrue(driver.context["ok"])
        self.assertEqual(driver.context["base_revision"], self.opened["revision"])
        self.assertEqual(driver.context["selected_skills"], ["clean-score"])
        self.assertEqual(driver.context["song"], "Test")
        self.assertTrue(Path(driver.context["context_dir"]).is_dir())

        proposed_id = driver.proposed_id
        change = self.runtime.changes.get(proposed_id)
        self.assertEqual(change["run_id"], run_id)
        self.assertEqual(change["session_id"], sid)
        self.assertEqual(change["payload"]["base_revision"], self.opened["revision"])
        session_payload = self.runtime.session_payload(sid)
        self.assertEqual([msg["role"] for msg in session_payload["messages"]], ["user", "assistant"])
        self.assertEqual(session_payload["messages"][1]["content"], "已提交修改提案")
        self.assertEqual(self.runtime.sessions.info(sid)["native_session_id"], "fake-native-session")

        applied = self.runtime.apply_change(proposed_id, {})
        self.assertTrue(applied["result"]["ai_applied"])
        self.assertEqual(applied["result"]["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        stale = context_dir / "reference" / "stale.txt"
        stale.write_text("stale", encoding="utf-8")
        stale_skill = context_dir / "skills" / "old-skill"
        stale_skill.mkdir()
        (stale_skill / "SKILL.md").write_text("old", encoding="utf-8")
        self.plugin.prepare_run(
            {"id": run_id, "workflow_id": "clean-score"},
            "again", {"selected": [], "song": "Test", "session": self.opened["session"]}, [],
        )
        refreshed = context_dir
        self.assertFalse(stale.exists())
        self.assertFalse(stale_skill.exists())
        refreshed_info = json.loads((refreshed / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(refreshed_info["workflowId"], "clean-score")

        FakeDriver.behavior = None
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            workflow = self.runtime.start_workflow("clean-score", {})
            self.assertEqual(workflow["kind"], "ai")
            self.assertEqual(workflow["workflow"], "clean-score")
            wf_run_id = workflow["run"]["id"]
            wf_done = wait_run(self.runtime, wf_run_id)
            self.assertEqual(wf_done["status"], "done")
        wf_prompt = FakeDriver.instances[-1].calls[-1]["prompt"]
        self.assertIn("## 当前工作流\nclean-score", wf_prompt)
        self.assertIn("技能：clean-score", wf_prompt)
        wf_info = json.loads(
            (self.state_dir / "runs" / wf_run_id / "context" / "info.json").read_text(encoding="utf-8")
        )
        self.assertEqual(wf_info["workflowId"], "clean-score")
        with self.assertRaises(APIError) as missing_wf:
            self.runtime.start_workflow("missing-workflow", {})
        self.assertEqual(missing_wf.exception.status, 404)

    def test_busy_guard_and_cancel(self):
        FakeDriver.behavior = blocking_behavior
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            started = self.runtime.start_run("取消测试", context={"song": "Test", "session": self.opened["session"]})
            run_id = started["run"]["id"]
            self.assertTrue(FakeDriver.block_started.wait(timeout=3))
            with self.assertRaises(APIError) as busy:
                self.runtime.start_run("重复任务", context={"song": "Test", "session": self.opened["session"]})
            self.assertEqual(busy.exception.status, 409)
            self.assertEqual(busy.exception.code, "busy")
            cancelled = self.runtime.cancel_run(run_id)
            self.assertTrue(cancelled["ok"])
            self.assertTrue(cancelled["stopping"])
            payload = wait_run(self.runtime, run_id)
            self.assertEqual(payload["status"], "cancelled")
            self.assertEqual(payload["events"][-1]["type"], "cancelled")

        FakeDriver.behavior = None
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            started = self.runtime.start_run("继续", context={"song": "Test", "session": self.opened["session"]})
            payload = wait_run(self.runtime, started["run"]["id"])
            self.assertEqual(payload["status"], "done")
            self.assertEqual(payload["output"], "完成")


class AIHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        song_dir = self.root / "content" / "Test"
        song_dir.mkdir(parents=True)
        self.original_xml = example_score()
        self.source = song_dir / "Test.musicxml"
        self.source.write_bytes(self.original_xml)
        self.workspace, self.runtime = make_workspace(self.root)
        self.state_dir = Path(self.runtime.state_dir)
        FakeDriver.reset()
        self.server = EditorHTTPServer(0, self.workspace)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.worker.join(timeout=5)
        self.server.server_close()
        self.workspace.jobs.close()
        FakeDriver.reset()
        self.tmp.cleanup()

    def request(self, method, path, body=None, headers=None, origin=True):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=10)
        default = {}
        if origin:
            default["Origin"] = f"http://127.0.0.1:{self.port}"
        if body is not None:
            default["Content-Type"] = "application/json"
            body = json.dumps(body).encode("utf-8")
        default.update(headers or {})
        try:
            connection.request(method, path, body=body, headers=default)
            response = connection.getresponse()
            data = response.read()
            content_type = response.getheader("Content-Type") or ""
            parsed = json.loads(data) if data and "json" in content_type else data
            return response.status, parsed
        finally:
            connection.close()

    def mcp(self, payload, *, token=None, headers=None):
        merged = {"Content-Type": "application/json"}
        if token is not None:
            merged["Authorization"] = f"Bearer {token}"
        merged.update(headers or {})
        return self.request("POST", "/api/ai/mcp", payload, headers=merged, origin=False)

    def open_test(self):
        status, opened = self.request("POST", "/api/open", {"song": "Test"})
        self.assertEqual(status, 200)
        return opened

    def wait_http_run(self, run_id, timeout=5.0):
        deadline = time.monotonic() + timeout
        after = 0
        events: list[dict] = []
        while time.monotonic() < deadline:
            status, payload = self.request("GET", f"/api/ai/run/{run_id}?after={after}")
            self.assertEqual(status, 200)
            events.extend(payload.get("events") or [])
            after = payload.get("next", after)
            if payload.get("status") != "running" and events:
                payload["events"] = events
                return payload
            time.sleep(0.01)
        self.fail("run timed out")

    def test_http_status_vendor_static_mcp_token_and_security(self):
        published = json.loads((self.state_dir / "server.json").read_text(encoding="utf-8"))
        self.assertEqual(published["base_url"], f"http://127.0.0.1:{self.port}")
        self.assertEqual(published["token"], self.runtime.token)
        self.assertEqual(published["pid"], os.getpid())

        status, info = self.request("GET", "/api/ai/status")
        self.assertEqual(status, 200)
        self.assertTrue(info["ok"])
        self.assertEqual(info["project"]["id"], "musesheet")
        self.assertEqual(info["manifest"]["api"], 1)
        self.assertEqual(
            [item["name"] for item in info["skills"]],
            ["audit-score", "clean-score", "rewrite-passage", "transcribe-score"],
        )
        self.assertEqual(
            [item["id"] for item in info["workflows"]],
            ["clean-score", "rewrite-passage", "transcribe-score"],
        )
        self.assertIn("backend", info)

        status, skills = self.request("GET", "/api/ai/skills")
        self.assertEqual(status, 200)
        for item in skills["skills"]:
            self.assertNotIn("Write", item["allowed_tools"])
            self.assertNotIn("Edit", item["allowed_tools"])
            self.assertTrue(item["read_only"])
        status, workflows = self.request("GET", "/api/ai/workflows")
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["id"] for item in workflows["workflows"]],
            ["clean-score", "rewrite-passage", "transcribe-score"],
        )
        for item in workflows["workflows"]:
            self.assertEqual(item["kind"], "ai")
            self.assertEqual(item["skill"], item["id"])
            self.assertTrue(item["prompt_template"])
        status, completion = self.request("GET", "/api/ai/completion")
        self.assertEqual(status, 200)
        self.assertIn("app/ai/COMMAND_REFERENCE.md", completion["files"])

        status, js = self.request("GET", "/vendor/shareagent/shareagent.js")
        self.assertEqual(status, 200)
        self.assertTrue(js)
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request("GET", "/vendor/shareagent/shareagent.js")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "text/javascript")
            connection.request("GET", "/vendor/shareagent/shareagent.css")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader("Content-Type"), "text/css")
            for path in ("/vendor/shareagent/%2e%2e/index.html", "/vendor/shareagent/unknown.js", "/vendor/shareagent/"):
                connection.request("GET", path)
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 404, path)
            connection.request("GET", "/")
            response = connection.getresponse()
            html = response.read()
            self.assertEqual(response.status, 200)
            self.assertIn(b"/vendor/shareagent/shareagent.js", html)
        finally:
            connection.close()

        legacy_run = "/api/ai/" + "run/run_x"
        self.assertEqual(self.request("GET", f"{legacy_run}/preview?start=0&count=1")[0], 404)
        self.assertEqual(self.request("POST", f"{legacy_run}/apply", {"version": 1})[0], 404)
        self.assertEqual(self.request("POST", f"{legacy_run}/discard", {})[0], 404)
        self.assertEqual(self.request("GET", "/api/ai/" + "run/missing?after=0")[0], 404)

        status, missing_token = self.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(status, 403)
        self.assertEqual(missing_token["code"], "unauthorized")
        status, wrong_token = self.mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token="wrong")
        self.assertEqual(status, 403)
        status, evil_origin = self.request(
            "POST", "/api/ai/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Authorization": f"Bearer {self.runtime.token}", "Origin": "http://evil.example"},
        )
        self.assertEqual(status, 403)
        status, bad_origin_run = self.request(
            "POST", "/api/ai/run", {"message": "x"}, headers={"Origin": "http://evil.example"}
        )
        self.assertEqual(status, 403)
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(
                "POST", "/api/ai/changes/chg_x/apply", body=b"{}",
                headers={"Origin": f"http://127.0.0.1:{self.port}"},
            )
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 415)
        finally:
            connection.close()

        status, listed = self.mcp({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token=self.runtime.token)
        self.assertEqual(status, 200)
        names = {tool["name"] for tool in listed["result"]["tools"]}
        for expected in ("score.context", "score.propose_commands", "changes.propose", "files.read", "web.search"):
            self.assertIn(expected, names)
        for removed in ("score.command_reference", "changes.apply", "changes.discard"):
            self.assertNotIn(removed, names)
        self.assertNotIn("Write", names)
        status, initialized = self.mcp(
            {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            token=self.runtime.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(initialized["result"]["serverInfo"]["name"], "shareagent")
        self.assertIn("score.propose_commands", initialized["result"]["instructions"])
        status, header_token = self.request(
            "POST", "/api/ai/mcp", {"jsonrpc": "2.0", "id": 4, "method": "ping"},
            headers={"Content-Type": "application/json", "X-ShareAgent-Token": self.runtime.token},
            origin=False,
        )
        self.assertEqual(status, 200)
        self.assertEqual(header_token["result"], {})

        opened = self.open_test()
        status, tool_result = self.mcp({
            "jsonrpc": "2.0", "id": 5, "method": "tools/call",
            "params": {"name": "score.propose_commands", "arguments": {
                "commands": [pitch_command("0:0:0", "E")], "title": "MCP 改音",
            }},
        }, token=self.runtime.token)
        self.assertEqual(status, 200)
        self.assertFalse(tool_result["result"]["isError"])
        structured = tool_result["result"]["structuredContent"]
        self.assertTrue(structured["ok"])
        self.assertEqual(structured["kind"], "score_commands")
        change_id = structured["id"]
        self.assertEqual(structured["payload"]["base_revision"], opened["revision"])
        status, preview = self.request("GET", f"/api/ai/changes/{change_id}/preview?start=0&count=1")
        self.assertEqual(status, 200)
        self.assertIn("<step>E</step>", preview["preview"]["xml"])
        status, invalid_tool = self.mcp({
            "jsonrpc": "2.0", "id": 6, "method": "tools/call",
            "params": {"name": "score.propose_commands", "arguments": {
                "commands": [pitch_command("9:9:9", "E")],
            }},
        }, token=self.runtime.token)
        self.assertEqual(status, 200)
        self.assertTrue(invalid_tool["result"]["isError"])
        self.assertIn("找不到选中的音符", invalid_tool["result"]["content"][0]["text"])
        status, context_tool = self.mcp({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "score.context", "arguments": {}},
        }, token=self.runtime.token)
        self.assertEqual(status, 200)
        self.assertEqual(context_tool["result"]["structuredContent"]["song"], "Test")

        bridge_root = self.root / "bridge"
        (bridge_root / ".shareagent").mkdir(parents=True)
        (bridge_root / ".shareagent" / "server.json").write_text(json.dumps({
            "base_url": f"http://127.0.0.1:{self.port}",
            "token": self.runtime.token,
            "pid": os.getpid(),
        }), encoding="utf-8")
        bridged = mcp_forward(bridge_root, {
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "score.context", "arguments": {}},
        })
        self.assertEqual(bridged["id"], 8)
        self.assertTrue(bridged["result"]["structuredContent"]["ok"])
        self.assertEqual(bridged["result"]["structuredContent"]["song"], "Test")

        status, discarded = self.request("POST", f"/api/ai/changes/{change_id}/discard", {})
        self.assertEqual(status, 200)
        xml_path = self.state_dir / "cache" / "previews" / f"{change_id}.musicxml"
        self.assertFalse(xml_path.exists())

    def test_http_end_to_end_run_preview_apply_undo_and_conflict(self):
        opened = self.open_test()
        session_id = opened["session"]
        FakeDriver.runtime = self.runtime
        FakeDriver.behavior = propose_behavior(self.runtime, [pitch_command("0:0:0", "E")], title="改音")
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            status, started = self.request("POST", "/api/ai/run", {
                "message": "把第一个音改成 E4",
                "skills": ["clean-score"],
                "context": {
                    "selected": ["0:0:0"], "focusId": "0:0:0",
                    "passage": {"start": 0, "end": 0, "staves": [[0, 1]]},
                    "song": "Test", "session": session_id,
                    "revision": opened["revision"], "version": opened["version"],
                },
            })
            self.assertEqual(status, 200)
            run_id = started["run"]["id"]
            run_session_id = started["run"]["session_id"]
            self.assertNotEqual(run_session_id, session_id)
            done = self.wait_http_run(run_id)

        self.assertEqual(done["status"], "done")
        self.assertEqual(done["output"], "已提交修改提案")
        self.assertEqual(len(done["changes"]), 1)
        change_id = done["changes"][0]["id"]
        self.assertEqual(change_id, FakeDriver.instances[-1].proposed_id)
        self.assertEqual(done["changes"][0]["kind"], "score_commands")
        status, listed = self.request("GET", f"/api/ai/changes?run_id={run_id}")
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in listed["changes"]], [change_id])
        status, fetched = self.request("GET", f"/api/ai/changes/{change_id}")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["change"]["status"], "proposed")
        status, session_payload = self.request("GET", f"/api/ai/session/{run_session_id}")
        self.assertEqual(status, 200)
        self.assertEqual([m["role"] for m in session_payload["messages"]], ["user", "assistant"])
        self.assertEqual(session_payload["messages"][1]["content"], "已提交修改提案")

        status, preview = self.request("GET", f"/api/ai/changes/{change_id}/preview?start=0&count=1")
        self.assertEqual(status, 200)
        self.assertEqual(preview["change_id"], change_id)
        preview_data = preview["preview"]
        self.assertFalse(preview_data["live"])
        self.assertIn("<step>E</step>", preview_data["xml"])
        self.assertIsInstance(preview_data["spans"], list)
        self.assertEqual(preview_data["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(preview_data["base_revision"], opened["revision"])
        for bad in ("start=-1&count=1", "start=0&count=0", "start=0&count=97", "start=x&count=1"):
            status, error = self.request("GET", f"/api/ai/changes/{change_id}/preview?{bad}")
            self.assertEqual(status, 400, bad)
            self.assertEqual(error["code"], "window")
        self.assertEqual(self.request("GET", "/api/ai/changes/chg_missing/preview?start=0&count=1")[0], 404)

        status, applied = self.request("POST", f"/api/ai/changes/{change_id}/apply", {"version": opened["version"]})
        self.assertEqual(status, 200)
        self.assertTrue(applied["ok"])
        self.assertIn("未保存", applied["message"])
        result = applied["result"]
        self.assertTrue(result["ai_applied"])
        self.assertEqual(result["version"], opened["version"] + 1)
        self.assertTrue(result["dirty"])
        self.assertEqual(result["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(self.source.read_bytes(), self.original_xml)
        self.assertFalse((self.state_dir / "cache" / "previews" / f"{change_id}.musicxml").exists())
        status, preview_gone = self.request("GET", f"/api/ai/changes/{change_id}/preview?start=0&count=1")
        self.assertEqual(status, 404)
        self.assertEqual(preview_gone["code"], "preview_unavailable")
        status, reapply = self.request("POST", f"/api/ai/changes/{change_id}/apply", {})
        self.assertEqual(status, 409)
        self.assertEqual(reapply["code"], "already_applied")

        status, undone = self.request("POST", f"/api/session/{session_id}/undo", {"version": result["version"]})
        self.assertEqual(status, 200)
        self.assertTrue(undone["can_redo"])
        self.assertEqual(undone["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "C")
        status, redone = self.request("POST", f"/api/session/{session_id}/redo", {"version": undone["version"]})
        self.assertEqual(status, 200)
        self.assertEqual(redone["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        conflict_change = self.runtime.call_tool("score.propose_commands", {
            "commands": [pitch_command("0:0:1", "A")], "title": "冲突测试",
        }, {})
        conflict_id = conflict_change["id"]
        status, edited = self.request("POST", f"/api/session/{session_id}/apply", {
            "version": redone["version"], "command": pitch_command("0:0:0", "G"),
        })
        self.assertEqual(status, 200)
        self.assertEqual(edited["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "G")
        status, conflict = self.request("POST", f"/api/ai/changes/{conflict_id}/apply", {"version": edited["version"]})
        self.assertEqual(status, 409)
        self.assertEqual(conflict["code"], "ai_conflict")
        self.assertIn("草稿已变化", conflict["message"])
        status, fetched = self.request("GET", f"/api/ai/changes/{conflict_id}")
        self.assertEqual(status, 200)
        self.assertEqual(fetched["change"]["status"], "proposed")
        self.assertIn("草稿", fetched["change"]["error"])
        current = self.workspace.session(session_id).state()
        self.assertEqual(current["index"]["parts"][0]["measures"][0]["notes"][0]["step"], "G")
        self.assertEqual(self.source.read_bytes(), self.original_xml)
        status, conflict_preview = self.request("GET", f"/api/ai/changes/{conflict_id}/preview?start=0&count=1")
        self.assertEqual(status, 200)
        status, discarded = self.request("POST", f"/api/ai/changes/{conflict_id}/discard", {})
        self.assertEqual(status, 200)
        self.assertFalse((self.state_dir / "cache" / "previews" / f"{conflict_id}.musicxml").exists())
        self.assertEqual(self.request("GET", f"/api/ai/changes/{conflict_id}/preview?start=0&count=1")[0], 404)

    def test_http_run_validation_busy_and_cancel(self):
        opened = self.open_test()
        session_id = opened["session"]
        status, invalid_skill = self.request("POST", "/api/ai/run", {
            "message": "x", "skills": ["missing-skill"],
            "context": {"song": "Test", "session": session_id},
        })
        self.assertEqual(status, 422)
        self.assertEqual(invalid_skill["code"], "validation")
        status, missing_message = self.request("POST", "/api/ai/run", {"message": "   "})
        self.assertEqual(status, 422)
        self.assertEqual(missing_message["code"], "validation")

        FakeDriver.behavior = blocking_behavior
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            status, started = self.request("POST", "/api/ai/run", {
                "message": "取消任务", "context": {"song": "Test", "session": session_id},
            })
            self.assertEqual(status, 200)
            run_id = started["run"]["id"]
            self.assertTrue(FakeDriver.block_started.wait(timeout=3))
            status, busy = self.request("POST", "/api/ai/run", {
                "message": "重复任务", "context": {"song": "Test", "session": session_id},
            })
            self.assertEqual(status, 409)
            self.assertEqual(busy["code"], "busy")
            status, cancelling = self.request("POST", f"/api/ai/run/{run_id}/cancel", {})
            self.assertEqual(status, 200)
            self.assertTrue(cancelling["stopping"])
            cancelled = self.wait_http_run(run_id)
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertEqual(cancelled["events"][-1]["type"], "cancelled")

        FakeDriver.behavior = None
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            status, started = self.request("POST", "/api/ai/run", {
                "message": "继续任务", "context": {"song": "Test", "session": session_id},
            })
            self.assertEqual(status, 200)
            finished = self.wait_http_run(started["run"]["id"])
            self.assertEqual(finished["status"], "done")
            self.assertEqual(finished["output"], "完成")


class LegacyImportGuardTests(unittest.TestCase):
    def test_old_modules_removed_and_plugin_is_loaded_by_runtime(self):
        with TemporaryDirectory() as folder:
            runtime = Runtime(WORKSPACE, state_dir=Path(folder) / "state", config={"backend": "qoder"})
            self.assertIsInstance(runtime.plugin, MuseSheetPlugin)
            self.assertEqual(runtime.plugin.project()["id"], "musesheet")
            self.assertEqual(
                [wf["id"] for wf in runtime.plugin.workflows()],
                ["clean-score", "rewrite-passage", "transcribe-score"],
            )
            for name in ("assistant", "claude", "store", "mcp_server"):
                path = WORKSPACE / "app" / "ai" / f"{name}.py"
                self.assertFalse(path.exists(), f"{path} should be removed")
                with self.assertRaises(ModuleNotFoundError):
                    __import__(f"app.ai.{name}")
            self.assertFalse((WORKSPACE / "app" / "ai" / "skills.py").exists())
            import importlib.util
            spec = importlib.util.find_spec("app.ai.skills")
            self.assertTrue(spec is None or spec.origin is None)


if __name__ == "__main__":
    unittest.main()
