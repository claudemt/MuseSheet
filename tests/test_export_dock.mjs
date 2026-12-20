import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  activeDetail, buildExportDockView, createExportDock, formatEta, handleTextFor,
  progressPercent, taskName, terminalDetail,
} from "../app/web/export-dock.js";

const read = (relative) => readFileSync(new URL(relative, import.meta.url), "utf8");

test("editor page mounts the export dock with styles and controller wiring", () => {
  const html = read("../app/web/index.html");
  const editor = read("../app/web/editor.js");
  const css = read("../app/web/style.css");
  assert.match(html, /id="export-dock"/);
  assert.match(html, /data-export-handle/);
  assert.match(html, /data-export-tasks/);
  assert.match(editor, /createExportDock/);
  assert.match(editor, /exportDock\.update\(state\.jobs/);
  assert.match(css, /\.export-dock\s*\{/);
  assert.match(css, /\.export-dock-handle/);
});

test("dock helpers format progress, counts, eta and terminal text", () => {
  assert.equal(formatEta(12), "12 秒");
  assert.equal(formatEta(125), "2 分 5 秒");
  assert.equal(formatEta(3900), "1 小时 5 分");
  assert.equal(formatEta(0), "");
  assert.equal(progressPercent({status: "running", progress: {percent: 63.14}}), 63);
  assert.equal(progressPercent({status: "succeeded", progress: {percent: 10}}), 100);
  assert.equal(progressPercent({status: "queued"}), 0);
  assert.equal(taskName({song: "Fixture", kind: "pdf+mp3"}), "Fixture · PDF · MP3");
  const detail = activeDetail({
    status: "running", progress: {
      message: "正在渲染分轨", completed: 3, total: 13, unit: "轨", etaSeconds: 12,
    },
  });
  assert.equal(detail, "渲染分轨 · 3/13 轨 · 剩 12 秒");
  const video = activeDetail({
    status: "running", progress: {
      stage: "video", message: "编码谱面视频 12.3/30.0 秒",
      completed: 12.3, total: 30, unit: "秒", etaSeconds: 18,
    },
  });
  assert.equal(video, "编码谱面视频 12.3/30.0 秒 · 剩 18 秒");
  assert.equal(terminalDetail({status: "succeeded"}), "导出完成，产品已更新。");
  assert.equal(terminalDetail({status: "failed", message: "bad"}), "导出失败：bad");
  assert.equal(terminalDetail({status: "cancelled", message: "已取消"}), "已取消");
  assert.equal(handleTextFor("succeeded"), "已完成");
});

test("view lists running and queued jobs with live detail and cancellability", () => {
  const jobs = [
    {id: "r1", song: "Fixture", kind: "mp3", status: "running", cancelable: true, created: "2026-01-01T00:00:00Z",
      progress: {message: "正在渲染分轨 3/13", percent: 42, completed: 3, total: 13, unit: "轨", etaSeconds: 30}},
    {id: "q2", song: "Second", kind: "pdf", status: "queued", cancelable: true, created: "2026-01-01T00:00:02Z",
      progress: {message: "等待导出", percent: 0}},
    {id: "q1", song: "First", kind: "midi", status: "queued", cancelable: true, created: "2026-01-01T00:00:01Z",
      progress: {message: "等待导出", percent: 0}},
  ];
  const view = buildExportDockView(jobs, {open: true});
  assert.equal(view.visible, true);
  assert.equal(view.active, true);
  assert.equal(view.open, true);
  assert.equal(view.handleText, "导出中");
  assert.equal(view.cards.length, 3);
  assert.equal(view.cards[0].id, "r1");
  assert.equal(view.cards[0].percent, 42);
  assert.match(view.cards[0].detail, /渲染分轨 3\/13/);
  assert.equal(view.cards[1].id, "q1");
  assert.equal(view.cards[1].detail, "排队中，前面还有 1 个");
  assert.equal(view.cards[2].id, "q2");
  assert.equal(view.cards[2].detail, "排队中，前面还有 2 个");
  const retry = buildExportDockView(jobs, {retrying: true});
  assert.equal(retry.handleText, "连接中断，正在重试");
  assert.equal(retry.cards[0].detail, "暂时无法确认导出进度，正在重新连接…");
  const nonCancelable = buildExportDockView([
    {id: "p1", song: "Fixture", kind: "pdf", status: "running", cancelable: false, progress: {percent: 50}},
  ]);
  assert.equal(nonCancelable.cards[0].cancelable, false);
});

test("buildExportDockView reports terminal states and hides when idle", () => {
  assert.equal(buildExportDockView([]).visible, false);
  const done = buildExportDockView([
    {id: "d1", song: "Fixture", kind: "mp4", status: "succeeded", message: "导出完成",
      progress: {percent: 100, active: false}},
  ]);
  assert.equal(done.active, false);
  assert.equal(done.terminalStatus, "done");
  assert.equal(done.handleText, "已完成");
  assert.equal(done.cards[0].percent, 100);
  assert.equal(done.cards[0].detail, "导出完成，产品已更新。");
  const failed = buildExportDockView([
    {id: "f1", song: "Fixture", kind: "mp3", status: "failed", message: "渲染失败",
      progress: {percent: 40, active: false}},
  ]);
  assert.equal(failed.terminalStatus, "error");
  assert.equal(failed.handleText, "导出失败");
  assert.equal(failed.cards[0].detail, "导出失败：渲染失败");
});

function fakeDocument() {
  function element(tag) {
    const classSet = new Set();
    return {
      tag, children: [], dataset: {}, style: {}, listeners: {}, textContent: "", title: "",
      disabled: false, type: "", hidden: false,
      classList: {
        toggle(name, value) { if (value) classSet.add(name); else classSet.delete(name); },
        contains(name) { return classSet.has(name); },
      },
      append(...nodes) { this.children.push(...nodes); },
      addEventListener(type, handler) { this.listeners[type] = handler; },
      setAttribute(name, value) { this.attributes = {...(this.attributes || {}), [name]: value}; },
      getAttribute(name) { return name === "data-export-cancel" ? this.dataset.exportCancel : null; },
    };
  }
  return {createElement: element};
}

function fakeRoot() {
  const classes = new Set();
  const handle = {
    textContent: "", attrs: {}, listeners: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    addEventListener(type, handler) { this.listeners[type] = handler; },
  };
  const tasks = {
    children: [], listeners: {},
    replaceChildren(...nodes) { this.children = nodes; },
    addEventListener(type, handler) { this.listeners[type] = handler; },
  };
  return {
    root: {
      hidden: true, handle, tasks, classList: {
        toggle(name, value) { if (value) classes.add(name); else classes.delete(name); },
      },
      querySelector(selector) {
        if (selector.includes("handle")) return handle;
        if (selector.includes("tasks")) return tasks;
        return null;
      },
    },
    handle, tasks,
  };
}

test("controller toggles the dock, notifies cancel and dismisses completed jobs", async () => {
  const {root, handle, tasks} = fakeRoot();
  const cancelled = [];
  const dock = createExportDock({
    root, documentRef: fakeDocument(),
    onCancel: async (id) => { cancelled.push(id); },
  });
  dock.bind();
  const running = {
    id: "r1", song: "Fixture", kind: "mp3", status: "running", cancelable: true,
    created: "2026-01-01T00:00:00Z",
    progress: {message: "正在渲染分轨 1/4", percent: 25, completed: 1, total: 4, unit: "轨"},
  };
  dock.update([running]);
  assert.equal(root.hidden, false);
  assert.equal(handle.textContent, "导出中");
  assert.equal(tasks.children.length, 1);
  assert.equal(tasks.children[0].className, "export-dock-task running");
  handle.listeners.click();
  assert.equal(dock.getView().open, true);
  assert.equal(handle.attrs["aria-expanded"], "true");
  const cancelButton = tasks.children[0].children[0].children[1];
  assert.equal(cancelButton.textContent, "取消");
  tasks.listeners.click({
    target: {closest: (selector) => selector === "[data-export-cancel]" ? cancelButton : null},
  });
  await Promise.resolve();
  assert.deepEqual(cancelled, ["r1"]);
  assert.equal(tasks.children[0].children[0].children[1].textContent, "取消中…");
  const done = {...running, status: "succeeded", message: "导出完成", cancelable: false,
    progress: {percent: 100, active: false}};
  dock.update([done]);
  assert.equal(handle.textContent, "已完成");
  assert.equal(dock.getView().terminalStatus, "done");
  handle.listeners.click();
  assert.equal(root.hidden, true);
});

test("controller ignores old terminal jobs on first load and shows retry text", () => {
  const {root, handle} = fakeRoot();
  const dock = createExportDock({root, documentRef: fakeDocument()});
  dock.update([{id: "old", song: "Old", kind: "pdf", status: "succeeded", progress: {percent: 100}}]);
  assert.equal(root.hidden, true);
  dock.update([{
    id: "live", song: "Fixture", kind: "mp3", status: "running", cancelable: true,
    progress: {message: "正在混音", percent: 80},
  }]);
  assert.equal(root.hidden, false);
  dock.setRetrying(true);
  assert.equal(handle.textContent, "连接中断，正在重试");
  const detail = dock.getView().cards[0].detail;
  assert.equal(detail, "暂时无法确认导出进度，正在重新连接…");
});
