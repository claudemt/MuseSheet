from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.ai.plugin import MuseSheetPlugin
from app.editor.core import apply_with_index
from app.server import WORKSPACE
from app.vendor.shareagent.runtime import APIError, Runtime, get_skill, list_skills, resolve_selected_skills
from tests.test_ai_assistant import (
    FakeDriver,
    example_score,
    make_workspace,
    pitch_command,
    propose_behavior,
    wait_run,
)


RUNTIME_SKILL_ORDER = ["audit-score", "clean-score", "rewrite-passage", "transcribe-score"]
SKILL_TOOLS = ("Read", "Glob", "Grep", "mcp_list", "mcp_get", "mcp_call")
SKILL_LABELS = {
    "audit-score": "谱面审查",
    "clean-score": "全谱精修",
    "rewrite-passage": "片段改写",
    "transcribe-score": "逆向校谱",
}


def make_runtime(folder: str) -> Runtime:
    return Runtime(WORKSPACE, state_dir=Path(folder) / "state", config={"backend": "qoder"})


class ShareAgentSkillLoadingTests(unittest.TestCase):
    def test_bundled_skills_use_runtime_loader_and_are_read_only(self):
        with TemporaryDirectory() as folder:
            runtime = make_runtime(folder)
            specs = runtime.skills()
            self.assertEqual([spec.name for spec in specs], RUNTIME_SKILL_ORDER)
            for spec in specs:
                self.assertEqual(spec.label, SKILL_LABELS[spec.name])
                self.assertTrue(spec.description)
                self.assertTrue(spec.path.is_file())
                self.assertEqual(spec.allowed_tools, SKILL_TOOLS)
                self.assertTrue(spec.read_only)
                self.assertEqual(spec.content(), spec.path.read_text(encoding="utf-8"))
                public = spec.public()
                self.assertEqual(public["source"], "project")
                self.assertEqual(public["source_label"], "项目")
                self.assertEqual(public["allowed_tools"], list(SKILL_TOOLS))
                self.assertTrue(public["read_only"])
            audit = get_skill("audit-score", WORKSPACE, runtime.manifest)
            self.assertIsNotNone(audit)
            self.assertTrue(audit.read_only)
            self.assertEqual(get_skill("CLEAN-SCORE", WORKSPACE, runtime.manifest).name, "clean-score")
            self.assertIsNone(get_skill("missing-skill", WORKSPACE, runtime.manifest))
            self.assertIsNone(get_skill("", WORKSPACE, runtime.manifest))
            selected = resolve_selected_skills(["Clean-Score", "audit-score", "clean-score"], WORKSPACE, runtime.manifest)
            self.assertEqual([spec.name for spec in selected], ["clean-score", "audit-score"])
            with self.assertRaises(ValueError) as unknown:
                resolve_selected_skills(["nope"], WORKSPACE, runtime.manifest)
            self.assertIn("未知技能", str(unknown.exception))

    def test_runtime_skill_loader_reads_manifest_directory_without_legacy_overrides(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            legacy = root / ".musesheet" / "skills" / "legacy-override"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text(
                "---\nname: legacy-override\nlabel: 旧覆盖\ndescription: 不应加载\nallowed-tools: Read, Write\n---\n# 旧覆盖\n",
                encoding="utf-8",
            )
            project = root / "app" / "ai" / "skills" / "project-lint"
            project.mkdir(parents=True)
            (project / "SKILL.md").write_text(
                "---\nname: project-lint\nlabel: 项目自定义\ndescription: 自定义检查\nallowed-tools: Read, Write\n---\n# 自定义检查\n\n检查每个小节。\n",
                encoding="utf-8",
            )
            bad_name = root / "app" / "ai" / "skills" / "bad name"
            bad_name.mkdir()
            (bad_name / "SKILL.md").write_text("---\nlabel: 无效\n---\n", encoding="utf-8")
            specs = list_skills(root, {"skills": "app/ai/skills"})
            self.assertEqual([spec.name for spec in specs], ["project-lint"])
            lint = get_skill("PROJECT-LINT", root, {"skills": "app/ai/skills"})
            self.assertIsNotNone(lint)
            self.assertEqual(lint.label, "项目自定义")
            self.assertEqual(lint.description, "自定义检查")
            self.assertEqual(lint.allowed_tools, ("Read", "Write"))
            self.assertFalse(lint.read_only)
            public = lint.public()
            self.assertEqual(public["source"], "project")
            self.assertEqual(public["allowed_tools"], ["Read", "Write"])
            self.assertIsNone(get_skill("legacy-override", root, {"skills": "app/ai/skills"}))
            alt = root / "custom-skills" / "audit-score"
            alt.mkdir(parents=True)
            (alt / "SKILL.md").write_text("---\nlabel: 审阅\nallowed-tools: Read\n---\n# 审阅\n", encoding="utf-8")
            alt_specs = list_skills(root, {"skills": "custom-skills"})
            self.assertEqual([spec.name for spec in alt_specs], ["audit-score"])
            self.assertEqual(alt_specs[0].label, "审阅")
            self.assertEqual(alt_specs[0].read_only, True)


class ShareAgentProjectAndReferenceTests(unittest.TestCase):
    def test_project_tools_workflows_completion_and_command_reference(self):
        with TemporaryDirectory() as folder:
            runtime = make_runtime(folder)
            plugin = runtime.plugin
            project = plugin.project()
            self.assertEqual(project["id"], "musesheet")
            self.assertEqual(project["kind"], "score_editor")
            self.assertEqual(project["tools"], ["score.context", "score.propose_commands"])
            self.assertEqual(project["workflows"], ["clean-score", "rewrite-passage", "transcribe-score"])
            self.assertEqual(project["skills"], ["clean-score", "rewrite-passage", "transcribe-score", "audit-score"])
            domain_tools = plugin.tools()
            self.assertEqual([tool["name"] for tool in domain_tools], project["tools"])
            self.assertEqual({tool["name"] for tool in domain_tools}, {"score.context", "score.propose_commands"})
            for tool in domain_tools:
                self.assertTrue(tool["title"])
                self.assertTrue(tool["description"])
                self.assertEqual(tool["inputSchema"].get("type"), "object")
            propose_schema = domain_tools[1]["inputSchema"]
            self.assertIn("commands", propose_schema["properties"])
            self.assertIn("score_commands", propose_schema["properties"])
            self.assertIn("anyOf", propose_schema)
            instructions = plugin.instructions()
            self.assertIn("score.propose_commands", instructions)
            self.assertIn("不要直接创建/修改/删除任何文件", instructions)
            self.assertIn("不要保存草稿", instructions)
            self.assertIn("score_commands", instructions)

            workflows = runtime.list_workflows()
            self.assertEqual([item["id"] for item in workflows], ["clean-score", "rewrite-passage", "transcribe-score"])
            for item in workflows:
                self.assertEqual(item["kind"], "ai")
                self.assertEqual(item["skill"], item["id"])
                self.assertEqual(item["label"], SKILL_LABELS[item["id"]])
                self.assertTrue(item["description"])
                self.assertTrue(item["prompt_template"])
                self.assertEqual(item["inputSchema"], {"type": "object", "properties": {}})
                self.assertTrue(get_skill(item["skill"], WORKSPACE, runtime.manifest))

            completion = runtime.plugin.completion()
            for rel in completion["files"]:
                self.assertTrue((WORKSPACE / rel).is_file(), rel)
            self.assertIn("app/ai/COMMAND_REFERENCE.md", completion["files"])
            self.assertIn("docs/AI_SCORE_WORKFLOW.md", completion["files"])

            content = (WORKSPACE / "app/ai/COMMAND_REFERENCE.md").read_text(encoding="utf-8")
            self.assertIn("score.propose_commands", content)
            self.assertIn("changes.propose", content)
            self.assertIn("4096", content)
            self.assertIn("2 MB", content)
            for kind in (
                "pitch", "accidental", "transpose", "transpose_score", "lyric", "rhythm", "insert", "rest", "delete",
                "clear-passage", "write-passage", "mark", "span", "tuplet", "attribute", "barline",
                "measure", "metadata", "batch",
            ):
                self.assertIn(kind, content, f"command reference documents {kind}")

            workflow_doc = (WORKSPACE / "docs" / "AI_SCORE_WORKFLOW.md").read_text(encoding="utf-8")
            self.assertIn("ShareAgent", workflow_doc)
            self.assertIn("score.propose_commands", workflow_doc)

            names = {tool["name"] for tool in runtime.tool_definitions()}
            for expected in ("score.context", "score.propose_commands",
                             "project.info", "skills.list", "skills.read", "files.read", "files.search",
                             "changes.list", "changes.get", "changes.propose", "workflows.list", "web.search", "web.fetch"):
                self.assertIn(expected, names)
            for removed in ("score.command_reference", "changes.apply", "changes.discard"):
                self.assertNotIn(removed, names)
            standalone = MuseSheetPlugin(WORKSPACE)
            self.assertEqual(standalone.project()["id"], "musesheet")
            self.assertEqual(standalone.project()["tools"], ["score.context", "score.propose_commands"])
            with self.assertRaises(KeyError):
                standalone.call_tool("score.command_reference", {}, {})
            with self.assertRaises(APIError):
                standalone.call_tool("score.context", {}, {})

    def test_skill_contents_reference_shareagent_workflow(self):
        with TemporaryDirectory() as folder:
            runtime = make_runtime(folder)
            texts = {spec.name: spec.content() for spec in runtime.skills()}
            self.assertIn("score.propose_commands", texts["clean-score"])
            self.assertIn("write-passage", texts["rewrite-passage"])
            self.assertIn("score.propose_commands", texts["rewrite-passage"])
            self.assertIn("score.propose_commands", texts["transcribe-score"])
            self.assertIn("reference/", texts["transcribe-score"])
            self.assertIn("只读", texts["audit-score"])
            self.assertIn("不提交 Change", texts["audit-score"])
            for name, text in texts.items():
                self.assertNotIn("allowed-tools: Read, Edit, Write", text, name)
                self.assertIn("allowed-tools: " + ", ".join(SKILL_TOOLS), text, name)
                self.assertNotIn("commands.json", text, name)
                self.assertNotIn("ShareAgent 适配说明", text, name)
                self.assertNotIn("旧 assistant", text, name)


class ShareAgentContextPreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.song_dir = self.root / "content" / "Test"
        self.song_dir.mkdir(parents=True)
        self.original_xml = example_score()
        self.source = self.song_dir / "Test.musicxml"
        self.source.write_bytes(self.original_xml)
        (self.song_dir / "Test-orig.pdf").write_bytes(b"%PDF-1.4 reference")
        (self.song_dir / "Test-ocr.txt").write_text("ocr text", encoding="utf-8")
        self.workspace, self.runtime = make_workspace(self.root)
        self.opened = self.workspace.open("Test")
        FakeDriver.reset()

    def tearDown(self):
        self.workspace.jobs.close()
        FakeDriver.reset()
        self.tmp.cleanup()

    def test_prepare_run_for_audit_skill_writes_context_and_updates_run_meta(self):
        selected = resolve_selected_skills(["audit-score"], WORKSPACE, self.runtime.manifest)
        extra = self.runtime.plugin.prepare_run(
            {"id": "run_audit_ctx", "workflow_id": "audit-score"},
            "请只读审查全谱",
            {
                "song": "Test", "session": self.opened["session"],
                "selected": [], "focusId": None, "passage": None,
            },
            selected,
        )
        self.assertIn("score.propose_commands", extra["instructions"])
        self.assertIn("不要保存草稿", extra["instructions"])
        self.assertIn("song=Test", extra["context"])
        self.assertIn("Test-orig.pdf", extra["context"])
        self.assertIn("audit-score", extra["context"])
        context_dir = Path(self.runtime.state_dir) / "runs" / "run_audit_ctx" / "context"
        self.assertEqual(
            {path.name for path in context_dir.iterdir()},
            {
                "info.json", "selection.json", "score-outline.md", "score-index.json", "draft.musicxml",
                "COMMAND_REFERENCE.md", "AI_SCORE_WORKFLOW.md", "reference", "skills",
            },
        )
        info = json.loads((context_dir / "info.json").read_text(encoding="utf-8"))
        self.assertEqual(info["skill"], "audit-score")
        self.assertEqual(info["selectedSkills"], ["audit-score"])
        self.assertEqual(info["skills"], RUNTIME_SKILL_ORDER)
        self.assertEqual(info["workflowId"], "audit-score")
        self.assertEqual(info["runId"], "run_audit_ctx")
        self.assertEqual(info["song"], "Test")
        self.assertEqual({item["name"] for item in info["references"]}, {"Test-orig.pdf", "Test-ocr.txt"})
        selection = json.loads((context_dir / "selection.json").read_text(encoding="utf-8"))
        self.assertEqual(selection["selection"]["selectedCount"], 0)
        self.assertEqual({item["name"] for item in selection["reference"]}, {"Test-orig.pdf", "Test-ocr.txt"})
        self.assertEqual((context_dir / "draft.musicxml").read_bytes(), self.original_xml)
        self.assertEqual(
            (context_dir / "COMMAND_REFERENCE.md").read_text(encoding="utf-8"),
            (WORKSPACE / "app/ai/COMMAND_REFERENCE.md").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            (context_dir / "skills" / "audit-score" / "SKILL.md").read_text(encoding="utf-8"),
            (WORKSPACE / "app/ai/skills/audit-score/SKILL.md").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            sorted(path.name for path in (context_dir / "skills").iterdir() if path.is_dir()),
            RUNTIME_SKILL_ORDER,
        )
        reference_dir = context_dir / "reference"
        manifest = json.loads((reference_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["song"], "Test")
        self.assertEqual({item["name"] for item in manifest["files"]}, {"Test-orig.pdf", "Test-ocr.txt"})
        self.assertEqual((reference_dir / "Test-orig.pdf").read_bytes(), (self.song_dir / "Test-orig.pdf").read_bytes())
        self.assertEqual((reference_dir / "Test-ocr.txt").read_bytes(), (self.song_dir / "Test-ocr.txt").read_bytes())
        self.assertIn("只读", manifest["note"])
        score_index = json.loads((context_dir / "score-index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(score_index["parts"]), 2)
        self.assertEqual(score_index["parts"][0]["measures"][0]["fifths"], 0)
        self.assertEqual(score_index["parts"][0]["measures"][0]["notes"][0]["id"], "0:0:0")
        outline = (context_dir / "score-outline.md").read_text(encoding="utf-8")
        self.assertIn("score.propose_commands", outline)
        self.assertIn("Part 0", outline)

        ctx = self.runtime.call_tool("score.context", {}, {"run_id": "run_audit_ctx"})
        self.assertTrue(ctx["ok"])
        self.assertEqual(ctx["run_id"], "run_audit_ctx")
        self.assertEqual(ctx["song"], "Test")
        self.assertEqual(ctx["selected_skills"], ["audit-score"])
        self.assertEqual(ctx["skills"], RUNTIME_SKILL_ORDER)
        self.assertEqual(ctx["base_revision"], self.opened["revision"])
        self.assertEqual(ctx["base_version"], self.opened["version"])
        self.assertEqual({item["name"] for item in ctx["references"]}, {"Test-orig.pdf", "Test-ocr.txt"})
        self.assertTrue(Path(ctx["context_dir"]).is_dir())
        self.assertEqual(ctx["summary"], "未选择音符或小节")

    def test_stale_context_reference_and_skills_are_refreshed(self):
        context_dir = Path(self.runtime.state_dir) / "runs" / "run_stale" / "context"
        (context_dir / "reference").mkdir(parents=True)
        (context_dir / "skills" / "old-skill").mkdir(parents=True)
        (context_dir / "reference" / "stale.pdf").write_bytes(b"stale")
        (context_dir / "skills" / "old-skill" / "SKILL.md").write_text("stale", encoding="utf-8")
        (self.song_dir / "Test-orig.pdf").unlink()
        selected = resolve_selected_skills(["clean-score"], WORKSPACE, self.runtime.manifest)
        self.runtime.plugin.prepare_run(
            {"id": "run_stale", "workflow_id": ""},
            "重新整理上下文",
            {"song": "Test", "session": self.opened["session"], "selected": [], "focusId": None, "passage": None},
            selected,
        )
        self.assertFalse((context_dir / "reference" / "stale.pdf").exists())
        self.assertFalse((context_dir / "skills" / "old-skill").exists())
        self.assertFalse((context_dir / "reference" / "Test-orig.pdf").exists())
        self.assertTrue((context_dir / "reference" / "Test-ocr.txt").is_file())
        self.assertEqual(
            sorted(path.name for path in (context_dir / "skills").iterdir() if path.is_dir()),
            RUNTIME_SKILL_ORDER,
        )
        self.assertEqual(
            (context_dir / "reference" / "Test-ocr.txt").read_bytes(),
            (self.song_dir / "Test-ocr.txt").read_bytes(),
        )


class WritePassageDomainMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.song_dir = self.root / "content" / "Test"
        self.song_dir.mkdir(parents=True)
        self.original_xml = example_score()
        self.source = self.song_dir / "Test.musicxml"
        self.source.write_bytes(self.original_xml)
        self.workspace, self.runtime = make_workspace(self.root)
        self.opened = self.workspace.open("Test")
        self.draft = self.workspace.session(self.opened["session"])
        FakeDriver.reset()

    def tearDown(self):
        self.workspace.jobs.close()
        FakeDriver.reset()
        self.tmp.cleanup()

    def test_write_passage_proposal_apply_undo_and_invalid_coverage(self):
        command = {
            "type": "write-passage",
            "range": {"start": 1, "end": 1, "staves": [[0, 1]]},
            "events": [
                {"measure": 1, "at": 0, "duration": 1, "pitch": "G4", "lyric": "新", "syllabic": "single"},
                {"measure": 1, "at": 1, "duration": 0.5, "pitch": "A4"},
                {"measure": 1, "at": 1.5, "duration": 0.5, "pitch": "B4"},
                {"measure": 1, "at": 2, "duration": 2, "pitch": "C5", "chord": ["E5"]},
            ],
            "spans": [{
                "mark": "slur",
                "from": {"measure": 1, "at": 0},
                "to": {"measure": 1, "at": 2},
            }],
        }
        FakeDriver.runtime = self.runtime
        FakeDriver.behavior = propose_behavior(self.runtime, [command], title="重写片段")
        original_measure = [
            (note["step"], note["octave"], note["duration"])
            for note in self.draft.state()["index"]["parts"][0]["measures"][1]["notes"]
        ]
        self.assertEqual(original_measure, [("F", 4, "1"), ("E", 4, "1"), ("D", 4, "1"), ("C", 4, "1")])
        with patch("app.vendor.shareagent.runtime.runtime.CLIDriver", FakeDriver):
            started = self.runtime.start_run(
                "改写第 2 小节", skills=["rewrite-passage"],
                context={"song": "Test", "session": self.opened["session"],
                         "selected": [], "focusId": None,
                         "passage": {"start": 1, "end": 1, "staves": [[0, 1]]}},
            )
            done = wait_run(self.runtime, started["run"]["id"])
        self.assertEqual(done["status"], "done")
        change_id = FakeDriver.instances[-1].proposed_id
        change = self.runtime.changes.get(change_id)
        self.assertEqual(change["payload"]["types"], ["write-passage"])
        summary_text = "\n".join(change["payload"]["summary"])
        self.assertIn("重写第 1–1 小节", summary_text)
        self.assertIn("4 个事件", summary_text)
        self.assertIn("1 条连线", summary_text)
        self.assertEqual([(n["step"], n["octave"]) for n in self.draft.state()["index"]["parts"][0]["measures"][1]["notes"]],
                         [("F", 4), ("E", 4), ("D", 4), ("C", 4)])
        preview = self.runtime.preview_change(change_id, {"start": "0", "count": "4"})["preview"]
        self.assertIn("<step>G</step>", preview["xml"])
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        applied = self.runtime.apply_change(change_id, {"version": self.opened["version"]})
        self.assertTrue(applied["ok"])
        result = applied["result"]
        self.assertTrue(result["ai_applied"])
        self.assertTrue(result["dirty"])
        notes = result["index"]["parts"][0]["measures"][1]["notes"]
        self.assertEqual([(note["step"], note["octave"], str(note["duration"])) for note in notes], [
            ("G", 4, "1"), ("A", 4, "1/2"), ("B", 4, "1/2"), ("C", 5, "2"), ("E", 5, "2"),
        ])
        self.assertEqual(notes[0]["lyric"], "新")
        self.assertIn("slur", notes[0]["marks"])
        self.assertIn("slur", notes[3]["marks"])
        self.assertTrue(notes[4]["chord"])
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        undone = self.draft.action("undo", {"version": result["version"]})
        self.assertFalse(undone["dirty"])
        restored = undone["index"]["parts"][0]["measures"][1]["notes"]
        self.assertEqual([(note["step"], note["octave"]) for note in restored], [
            ("F", 4), ("E", 4), ("D", 4), ("C", 4),
        ])
        self.assertEqual(self.source.read_bytes(), self.original_xml)

        invalid_command = {
            "type": "write-passage",
            "range": {"start": 1, "end": 1, "staves": [[0, 1]]},
            "events": [{"measure": 1, "at": 0, "duration": 1, "pitch": "G4"}],
        }
        count_before = len(self.runtime.changes.list())
        with self.assertRaises(APIError) as invalid:
            self.runtime.call_tool("score.propose_commands", {"commands": [invalid_command]}, {})
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(invalid.exception.code, "command")
        self.assertIn("小节长度", invalid.exception.message)
        self.assertEqual(len(self.runtime.changes.list()), count_before)
        self.assertEqual(self.draft.state()["revision"], undone["revision"])
        self.assertEqual(self.source.read_bytes(), self.original_xml)

    def test_core_batch_limit_migrated(self):
        xml = example_score()
        commands = [pitch_command("0:0:0", "E") for _ in range(600)]
        output, index = apply_with_index(xml, {"type": "batch", "commands": commands})
        self.assertNotEqual(output, xml)
        self.assertEqual(index["parts"][0]["measures"][0]["notes"][0]["step"], "E")
        with self.assertRaises(ValueError) as limit:
            apply_with_index(xml, {"type": "batch", "commands": commands * 6 + commands[:497]})
        self.assertIn("4096", str(limit.exception))


class QualityWorkflowGuidanceTests(unittest.TestCase):
    def test_skills_and_plugin_require_publish_qa_checklist(self):
        root = Path(__file__).resolve().parents[1]
        audit = (root / "app" / "ai" / "skills" / "audit-score" / "SKILL.md").read_text(encoding="utf-8")
        for term in ("XML 结构与节奏", "歌词与语言", "音素器", "音域与音高",
                     "重叠起音", "渲染状态", "PDF 出版质量", "wash pdf", "quality_audit pdf", "未验证"):
            self.assertIn(term, audit)
        for name in ("clean-score", "rewrite-passage", "transcribe-score"):
            text = (root / "app" / "ai" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("audit-score", text)
        plugin = MuseSheetPlugin(WORKSPACE)
        instructions = plugin.instructions()
        self.assertIn("audit-score", instructions)
        self.assertIn("七类 QA 清单", instructions)
        self.assertIn("未验证", instructions)
        for workflow in plugin.workflows():
            self.assertIn("audit-score", workflow["prompt_template"])


if __name__ == "__main__":
    unittest.main()
