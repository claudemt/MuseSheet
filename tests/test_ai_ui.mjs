import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";
import { contextSummaryText, mountAssistant } from "../app/web/ai-integration.js";

const read = (relative) => readFileSync(new URL(relative, import.meta.url), "utf8");

test("contextSummaryText describes passage, notes and whole-score mode", () => {
  assert.equal(contextSummaryText({passage: {start: 2, end: 4, staves: [[0, 1], [1, 2]]}}), "第 3–5 小节 · 2 个谱表");
  assert.equal(contextSummaryText({passage: {start: 0, end: 0, staves: [[0, 1]], label: "第 1 小节"}}), "第 1 小节 · 1 个谱表");
  assert.equal(contextSummaryText({selectedCount: 4, measureRange: "第 7 小节"}), "已选 4 个音符 · 第 7 小节");
  assert.equal(contextSummaryText({}), "全谱");
});

test("legacy standalone AI assets and references are removed", () => {
  const removed = [
    ["ai", ".js"].join(""),
    ["ai", "chat.js"].join("-"),
    ["ai", "chat.css"].join("-"),
    ["assistant", ".py"].join(""),
    ["claude", ".py"].join(""),
    ["store", ".py"].join(""),
    ["skills", ".py"].join(""),
    ["mcp_server", ".py"].join(""),
  ];
  for (const name of removed.slice(0, 3)) {
    assert.equal(existsSync(new URL(`../app/web/${name}`, import.meta.url)), false, name);
  }
  for (const name of removed.slice(3)) {
    assert.equal(existsSync(new URL(`../app/ai/${name}`, import.meta.url)), false, name);
  }
  const legacy = new RegExp([
    ["WKA", "IChat"].join(""),
    ["WKA", "i"].join(""),
    ["ai", "Chat"].join(""),
    ["create", "Assistant"].join(""),
    ["ai", "chat"].join("-") + "\\.js",
    ["ai", "chat"].join("-") + "\\.css",
    ["ai", "\\."].join("") + "js",
  ].join("|"));
  for (const relative of [
    "../app/web/index.html",
    "../app/web/editor.js",
    "../app/web/ai-integration.js",
    "../app/web/api.js",
    "../app/server.py",
  ]) {
    assert.doesNotMatch(read(relative), legacy, `${relative} should not reference the legacy AI implementation`);
  }
});

test("index.html loads ShareAgent assets and keeps MuseSheet AI mount points", () => {
  const html = read("../app/web/index.html");
  assert.match(html, /<link rel="stylesheet" href="\/vendor\/shareagent\/shareagent\.css">/);
  assert.match(html, /<script src="\/vendor\/shareagent\/shareagent\.js"><\/script>/);
  assert.match(html, /id="ai-button"/);
  assert.match(html, /id="ai-badge"/);
  assert.match(html, /id="ai-panel"[^>]*class="side-content ai-pane"[^>]*hidden/);
  assert.match(html, /id="ai-preview-banner"/);
  assert.match(html, /id="ai-preview-title"/);
  assert.match(html, /id="ai-preview-text"/);
  assert.match(html, /id="ai-preview-state"/);
  assert.match(html, /<script type="module" src="\/editor\.js"><\/script>/);
});

test("MuseSheet integration mounts ShareAgent with preview and apply hooks", () => {
  const integration = read("../app/web/ai-integration.js");
  const editor = read("../app/web/editor.js");
  const html = read("../app/web/index.html");
  const style = read("../app/web/style.css");
  const vendorScript = read("../app/vendor/shareagent/web/shareagent.js");
  const vendorStyle = read("../app/vendor/shareagent/web/shareagent.css");
  assert.match(vendorScript, /global\.ShareAgent\s*=\s*\{/);
  assert.match(vendorStyle, /\.sa-root\s*\{/);
  assert.match(integration, /window\.ShareAgent\.mount\(container/);
  assert.match(integration, /apiBase:\s*"\/api\/ai"/);
  assert.doesNotMatch(integration, /controller\??\.state\b/);
  assert.doesNotMatch(integration, /\.sa-input/);
  assert.doesNotMatch(integration, /\bemptyHtml\b|\bonEvent\b/);
  assert.match(integration, /\.getStatus\?|getStatus\(/);
  assert.match(integration, /getPendingCount/);
  assert.match(integration, /controller\?\.focusInput\?\./);
  assert.match(integration, /\/api\/ai\/changes\/\$\{encodeURIComponent\(change\.id\)\}\/preview\?\$\{params\}/);
  assert.match(integration, /start:\s*String/);
  assert.match(integration, /count:\s*String/);
  assert.doesNotMatch(integration, /\/api\/ai\/run\//);
  for (const hook of [
    "getContext", "onProposed", "onPreview", "onApplied", "onApplyError", "onDiscarded",
    "onUndo", "onSessionLoaded", "onNewSession", "onRunFinished",
    "onWorkflowStarted", "onWorkflowFinished",
  ]) {
    assert.match(integration, new RegExp(`\\b${hook}\\(`), `hook ${hook} is wired`);
  }
  assert.match(editor, /import \{mountAssistant, contextSummaryText\} from "\.\/ai-integration\.js"/);
  assert.match(editor, /assistant = mountAssistant\(/);
  assert.match(editor, /\/api\/ai\/changes\/\$\{encodeURIComponent\(previewId\)\}\/preview\?\$\{params\}/);
  assert.match(editor, /preview_unavailable/);
  assert.match(editor, /ai_conflict/);
  assert.match(editor, /function applyAiError\(change, error\)/);
  assert.match(editor, /clearPreview:/);
  assert.match(editor, /function aiContextInfo\(\)[\s\S]*?song: state\.session\?\.song/);
  assert.match(editor, /\$\("ai-button"\)\.addEventListener\("click"/);
  assert.match(editor, /待确认的 AI 修改/);
  assert.doesNotMatch(editor, /实时预览|实时更新/);
  assert.doesNotMatch(html, /实时预览|实时更新/);
  assert.match(html, /待确认的 AI 修改/);
  assert.doesNotMatch(style, /\.is-live\b|ai-pulse/);
  assert.doesNotMatch(style, /\.ai-pane \.sa-header/);
  assert.match(style, /\.ai-pane\s*\{/);
  assert.match(style, /\.ai-pane > \.sa-root\s*\{[\s\S]*?--sa-bg:/);
  assert.match(style, /\.ai-preview-banner\.is-error/);
});

test("AI docs and plugin do not reference removed MCP bridge, tool or legacy files", () => {
  for (const relative of [
    "../docs/AI_SCORE_WORKFLOW.md",
    "../app/ai/COMMAND_REFERENCE.md",
    "../app/ai/plugin.py",
    "../app/web/editor.js",
    "../app/web/index.html",
  ]) {
    const text = read(relative);
    assert.doesNotMatch(text, /app\/ai\/mcp_server\.py|score\.command_reference/, relative);
    assert.doesNotMatch(text, /commands\.json/, relative);
  }
  for (const name of ["clean-score", "rewrite-passage", "transcribe-score", "audit-score"]) {
    const text = read(`../app/ai/skills/${name}/SKILL.md`);
    assert.match(text, /allowed-tools: Read, Glob, Grep, mcp_list, mcp_get, mcp_call/);
    assert.doesNotMatch(text, /commands\.json|ShareAgent 适配说明|allowed-tools:.*(?:Write|Edit)/);
  }
});

test("mountAssistant handles a missing ShareAgent runtime without throwing", () => {
  const originalDocument = globalThis.document;
  const originalWindow = globalThis.window;
  try {
    globalThis.document = {getElementById: () => null};
    globalThis.window = {};
    const stub = mountAssistant({});
    assert.equal(stub.isLoaded, false);
    stub.onOpen();
    stub.onClose();
    stub.onProjectChanged();
    stub.refreshContext();
    stub.focus();
    stub.destroy();
    return stub.refreshSessions().then((value) => assert.equal(value, undefined));
  } finally {
    globalThis.document = originalDocument;
    globalThis.window = originalWindow;
  }
});

test("mountAssistant flattens context and drives preview/apply/badge hooks", async () => {
  const originalDocument = globalThis.document;
  const originalWindow = globalThis.window;
  const originalFetch = globalThis.fetch;
  let captured = null;
  const refreshCalls = [];
  let status = {connected: true, running: false, streaming: false, pendingCount: 0, workflowRunning: false};
  let pendingCount = 0;
  const controller = {
    getStatus: () => ({...status}),
    getPendingCount: () => pendingCount,
    focusInput: () => { refreshCalls.push("focus"); },
    refresh: async () => { refreshCalls.push("refresh"); },
    destroy() { refreshCalls.push("destroy"); },
  };
  const container = {textContent: "", querySelector: () => null, contains: () => false};
  const badge = {hidden: true, textContent: ""};
  try {
    globalThis.document = {
      getElementById(id) {
        if (id === "ai-panel") return container;
        if (id === "ai-badge") return badge;
        return null;
      },
    };
    globalThis.window = {
      ShareAgent: {
        mount(element, options) {
          captured = {element, options};
          return controller;
        },
      },
    };
    const previews = [];
    const sessions = [];
    const errors = [];
    const cleared = [];
    let panelOpen = false;
    let refreshed = 0;
    const host = {
      getSession: () => ({song: "Test", session: "sess-1", revision: "rev-1", version: 3}),
      getContext: () => ({
        payload: {selected: ["0:0:0"], focusId: "0:0:0", passage: null, song: "Test"},
        label: "已选 1 个音符",
      }),
      getWindow: () => ({start: 4, count: 16}),
      applyPreview: (info) => previews.push(info),
      applySession: (result) => sessions.push(result),
      applyError: (change, error) => errors.push([change.id, error.message, error.code]),
      clearPreview: (id, options) => cleared.push([id, options]),
      refresh: async () => { refreshed += 1; },
      isPanelOpen: () => panelOpen,
    };
    const wrapper = mountAssistant(host);
    assert.equal(wrapper.isLoaded, true);
    status.connected = false;
    assert.equal(wrapper.isLoaded, false);
    status.connected = true;
    assert.equal(captured.element, container);
    assert.equal(captured.options.title, "AI助手");
    assert.equal(captured.options.apiBase, "/api/ai");
    const hooks = captured.options.hooks;
    for (const hook of [
      "getContext", "onPreview", "onApplied", "onApplyError", "onDiscarded",
      "onUndo", "onSessionLoaded", "onNewSession", "onRunFinished", "onWorkflowStarted",
      "onWorkflowFinished",
    ]) {
      assert.equal(typeof hooks[hook], "function", `${hook} hook exists`);
    }

    const context = await hooks.getContext();
    assert.deepEqual(context, {
      selected: ["0:0:0"], focusId: "0:0:0", passage: null,
      song: "Test", session: "sess-1", revision: "rev-1", version: 3, label: "已选 1 个音符",
    });
    assert.equal("payload" in context, false);

    const fetchCalls = [];
    globalThis.fetch = async (url) => {
      fetchCalls.push(String(url));
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          change_id: "chg_1",
          preview: {
            fingerprint: "fp-1", count: 1, types: ["pitch"], summary: ["修改音高 0:0:0 → E4"],
            xml: "<score-partwise/>", spans: [], index: {parts: []},
            base_version: 3, base_revision: "rev-1",
          },
        }),
      };
    };
    await hooks.onPreview({
      id: "chg_1", title: "改音", summary: "改音",
      payload: {summary: ["修改音高 0:0:0 → E4"], fingerprint: "fp-1"},
    });
    assert.deepEqual(fetchCalls, ["/api/ai/changes/chg_1/preview?start=4&count=16"]);
    assert.equal(previews.length, 1);
    assert.equal(previews[0].changeId, "chg_1");
    assert.equal(previews[0].runId, "chg_1");
    assert.equal(previews[0].fingerprint, "fp-1");
    assert.equal(previews[0].count, 1);
    assert.equal("live" in previews[0], false);
    assert.deepEqual(previews[0].summary, ["修改音高 0:0:0 → E4"]);
    assert.equal(previews[0].xml, undefined, "the editor fetches window XML itself");


    const autoBefore = fetchCalls.length;
    await hooks.onProposed({id: "chg_2", kind: "score_commands", status: "proposed", payload: {summary: ["改音"]}});
    assert.equal(fetchCalls.length, autoBefore + 1);
    assert.equal(previews[1].changeId, "chg_2");
    await hooks.onProposed({id: "txt_1", kind: "text_files", status: "proposed"});
    assert.equal(fetchCalls.length, autoBefore + 1);
    globalThis.fetch = async () => { throw new Error("preview not ready"); };
    await hooks.onProposed({id: "chg_3", kind: "score_commands", status: "proposed"});

    await hooks.onApplied({id: "chg_1"}, {session: "sess-1", version: 4, revision: "rev-2", index: {parts: []}});
    assert.deepEqual(cleared[0], ["chg_1", {render: false, controls: false}]);
    assert.equal(sessions.length, 1);
    assert.equal(sessions[0].version, 4);

    await hooks.onApplyError(
      {id: "chg_1"},
      Object.assign(new Error("草稿在 AI 生成后已发生变化"), {
        status: 409,
        data: {code: "ai_conflict", message: "草稿在 AI 生成后已发生变化"},
      }),
    );
    assert.deepEqual(errors[0], ["chg_1", "草稿在 AI 生成后已发生变化", "ai_conflict"]);

    await hooks.onDiscarded({id: "chg_1"});
    assert.deepEqual(cleared[cleared.length - 1], ["chg_1", undefined]);

    await hooks.onUndo();
    assert.deepEqual(cleared[cleared.length - 1], [undefined, undefined]);
    const before = refreshed;
    await hooks.onSessionLoaded();
    await hooks.onNewSession();
    assert.ok(refreshed >= before + 2);

    pendingCount = 1;
    panelOpen = false;
    wrapper.onClose();
    assert.equal(badge.hidden, false);
    assert.equal(badge.textContent, "1");
    panelOpen = true;
    wrapper.onOpen();
    assert.equal(badge.hidden, true);
    assert.ok(refreshCalls.includes("focus"));
    panelOpen = false;
    pendingCount = 0;
    status.running = true;
    wrapper.refreshContext();
    assert.equal(badge.hidden, false);
    assert.equal(badge.textContent, "•");
    status.running = false;
    wrapper.refreshContext();
    assert.equal(badge.hidden, true);
    wrapper.onClose();
    assert.equal(badge.hidden, false);
    await wrapper.refreshSessions();
    assert.ok(refreshCalls.includes("refresh"));
    wrapper.destroy();
    assert.ok(refreshCalls.includes("destroy"));
  } finally {
    globalThis.document = originalDocument;
    globalThis.window = originalWindow;
    globalThis.fetch = originalFetch;
  }
});

const keypadKeys = [
  "Numpad0", "Numpad1", "Numpad2", "Numpad3", "Numpad4", "Numpad5", "Numpad6",
  "Numpad7", "Numpad8", "Numpad9", "NumpadDecimal", "NumpadEnter",
  "NumpadDivide", "NumpadMultiply", "NumpadSubtract", "NumpadAdd",
];

test("keypad panels map every button to a unique physical numpad key", () => {
  const html = readFileSync(new URL("../app/web/index.html", import.meta.url), "utf8");
  const css = readFileSync(new URL("../app/web/style.css", import.meta.url), "utf8");
  const editor = readFileSync(new URL("../app/web/editor.js", import.meta.url), "utf8");
  const layoutNames = ["common", "more", "beams", "marks", "jazz", "accidentals", "lines", "dynamics"];
  const tabs = [...html.matchAll(/data-keypad-tab="([a-z]+)"/g)].map((match) => match[1]);
  assert.deepEqual(tabs, layoutNames);
  const start = html.indexOf('<div class="keypad-panels">');
  const end = html.indexOf('<div class="keypad-resize"', start);
  assert.ok(start > 0 && end > start);
  const panelsSection = html.slice(start, end);
  const chunks = panelsSection.split(/<div class="keypad-panel"/).slice(1);
  assert.equal(chunks.length, layoutNames.length);
  const seen = new Set();
  for (const [index, chunk] of chunks.entries()) {
    const name = chunk.match(/data-keypad-panel="([a-z]+)"/)?.[1];
    assert.equal(name, layoutNames[index]);
    seen.add(name);
    const buttons = [...chunk.matchAll(/<button\b[^>]*>/g)].map((match) => match[0]);
    assert.ok(buttons.length > 0, `${name} should have buttons`);
    const keys = [];
    for (const button of buttons) {
      const key = button.match(/data-keypad-key="([A-Za-z0-9]+)"/)?.[1];
      assert.ok(keypadKeys.includes(key), `${name} button has a valid numpad key: ${button}`);
      assert.match(button, /data-key-label="[^"]+"/, `${name} ${key} shows its keyboard hint`);
      assert.match(button,
        /data-(?:duration|accidental|keypad-action|keypad-mark|keypad-dynamic|keypad-text|keypad-span|keypad-tuplet|keypad-dots)="/,
        `${name} ${key} performs an action`);
      keys.push(key);
    }
    assert.equal(new Set(keys).size, keys.length, `${name} has no duplicate numpad keys`);
    assert.ok(keys.includes("NumpadAdd"), `${name} can cycle with numpad +`);
    assert.match(chunk, new RegExp(`data-keypad-key="NumpadAdd"[^>]*data-keypad-action="cycle"`));
  }
  assert.deepEqual([...seen], layoutNames);
  assert.match(css, /\.keypad-panel\[hidden\]\s*\{\s*display:\s*none;\s*\}/);
  for (const key of keypadKeys) {
    assert.ok(css.includes(`[data-keypad-key="${key}"]`), `CSS places ${key} on the board`);
  }
  assert.ok(!editor.includes("keypadNumpad ="), "obsolete selector map is removed");
  assert.match(editor, /"lines",\s*"dynamics"/);
  assert.match(editor, /button\[data-keypad-key=/);
});

test("Sibelius keypad layouts keep their core key assignments", () => {
  const html = readFileSync(new URL("../app/web/index.html", import.meta.url), "utf8");
  const panel = (name) => {
    const marker = `data-keypad-panel="${name}"`;
    const start = html.indexOf(marker);
    const chunk = html.slice(html.indexOf('<div class="numpad-board"', start));
    return chunk.slice(0, chunk.indexOf("</div>"));
  };
  const mapping = (name) => Object.fromEntries(
    [...panel(name).matchAll(/<button\b[^>]*>/g)].map((match) => {
      const text = match[0];
      const key = text.match(/data-keypad-key="([A-Za-z0-9]+)"/)[1];
      const attr = text.match(/data-(duration|accidental|keypad-action|keypad-mark|keypad-dynamic|keypad-text|keypad-span|keypad-tuplet|keypad-dots)(?:="([^"]*)")?/);
      return [key, `${attr[1]}:${attr[2] ?? ""}`];
    }),
  );
  const common = mapping("common");
  assert.equal(common.NumpadDivide, "keypad-mark:accent");
  assert.equal(common.NumpadMultiply, "keypad-mark:staccato");
  assert.equal(common.NumpadSubtract, "keypad-mark:tenuto");
  assert.equal(common.Numpad7, "accidental:0");
  assert.equal(common.Numpad8, "accidental:1");
  assert.equal(common.Numpad9, "accidental:-1");
  assert.equal(common.Numpad4, "duration:5");
  assert.equal(common.Numpad5, "duration:6");
  assert.equal(common.Numpad6, "duration:7");
  assert.equal(common.Numpad1, "duration:2");
  assert.equal(common.Numpad2, "duration:3");
  assert.equal(common.Numpad3, "duration:4");
  assert.equal(common.Numpad0, "keypad-action:rest");
  assert.equal(common.NumpadDecimal, "keypad-action:dot");
  assert.equal(common.NumpadEnter, "keypad-action:tie");
  assert.equal(common.NumpadAdd, "keypad-action:cycle");
  const marks = mapping("marks");
  assert.equal(marks.Numpad7, "keypad-mark:staccatissimo");
  assert.equal(marks.Numpad9, "keypad-mark:fermata");
  assert.equal(marks.Numpad4, "keypad-mark:trill-mark");
  assert.equal(marks.Numpad0, "keypad-mark:arpeggiate");
  assert.equal(marks.NumpadEnter, "keypad-mark:breath-mark");
  const beams = mapping("beams");
  assert.equal(beams.NumpadDivide, "keypad-span:tremolo");
  assert.equal(beams.Numpad9, "keypad-span:tremolo");
  assert.equal(beams.Numpad1, "keypad-mark:tremolo");
  assert.equal(beams.Numpad7, "keypad-action:rebeam");
  const accidentals = mapping("accidentals");
  assert.equal(accidentals.Numpad2, "accidental:2");
  assert.equal(accidentals.Numpad3, "accidental:-2");
  assert.equal(accidentals.Numpad1, "keypad-action:respell");
  assert.equal(accidentals.NumpadEnter, "keypad-action:parentheses");
  const jazz = mapping("jazz");
  assert.equal(jazz.Numpad4, "keypad-action:repeat-start");
  assert.equal(jazz.Numpad5, "keypad-action:repeat-end");
  assert.equal(jazz.Numpad1, "keypad-action:ending-1");
  const lines = mapping("lines");
  assert.equal(lines.NumpadDivide, "keypad-span:tie");
  assert.equal(lines.NumpadMultiply, "keypad-span:slur");
  assert.equal(lines.Numpad5, "keypad-span:crescendo");
  assert.equal(lines.Numpad1, "keypad-span:pedal");
  const dynamics = mapping("dynamics");
  assert.equal(dynamics.NumpadDivide, "keypad-dynamic:ppp");
  assert.equal(dynamics.Numpad8, "keypad-dynamic:mf");
  assert.equal(dynamics.Numpad1, "keypad-action:tempo");
  assert.equal(dynamics.NumpadEnter, "keypad-text:espress.");
});
