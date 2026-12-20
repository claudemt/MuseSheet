import {api, request} from "./api.js";
import {mountAssistant, contextSummaryText} from "./ai-integration.js";
import {drawScorePages, indexNotes, scoreWindow} from "./score-pages.js";
import {createPlayer} from "./playback.js";
import {keySignatureName, quarters, transposeDeltaForKey} from "./score-utils.js";
import {createExportDock} from "./export-dock.js";

const $ = (id) => document.getElementById(id);
const sign = { "-2": "𝄫", "-1": "♭", "0": "", "1": "♯", "2": "𝄪" };
const letters = ["C", "D", "E", "F", "G", "A", "B"];
const semitones = [0, 2, 4, 5, 7, 9, 11];
const chromatic = [
  ["C", 0], ["C", 1], ["D", 0], ["E", -1], ["E", 0], ["F", 0],
  ["F", 1], ["G", 0], ["A", -1], ["A", 0], ["B", -1], ["B", 0],
];
const durationValues = ["", "1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8"];
const durationTypes = [null, "64th", "32nd", "16th", "eighth", "quarter", "half", "whole", "breve"];
const keypadLayouts = ["common", "more", "beams", "marks", "jazz", "accidentals", "lines", "dynamics"];
const keypadLayoutKeys = {f7: "common", f8: "more", f9: "beams", f10: "marks", f11: "jazz", f12: "accidentals"};
const entryArticulations = new Set([
  "staccato", "staccatissimo", "accent", "strong-accent", "tenuto", "detached-legato",
  "spiccato", "breath-mark", "caesura", "falloff", "doit",
]);
const ornamentMarks = new Set([
  "trill-mark", "mordent", "inverted-mordent", "turn", "inverted-turn", "delayed-turn", "tremolo",
]);
const noteMarkSet = new Set(["fermata", "arpeggiate", "non-arpeggiate"]);
const entryNoteMarks = new Set([...entryArticulations, ...ornamentMarks, ...noteMarkSet]);
const jazzMarkSet = new Set(["falloff", "doit", "caesura", "spiccato", "detached-legato"]);
const dynamicMarks = new Set([
  "pppp", "ppp", "pp", "p", "mp", "mf", "f", "ff", "fff", "ffff",
  "sfz", "sfp", "sfpp", "fp", "sf", "fz", "rfz", "sffz", "pf", "sfzp",
]);
const textMarks = new Set(["rit.", "a tempo", "accel.", "dolce", "espress.", "cantabile", "legato",
  "marcato", "a piacere", "dim."]);
function entryMarkKey(mark, attrs = {}) {
  return mark === "tremolo" ? `tremolo:${Number(attrs.strokes) || 3}` : mark;
}
const keypadStorageKey = "musesheet.keypad.v4";
const keypadPrefs = (() => {
  try {
    const value = JSON.parse(localStorage.getItem(keypadStorageKey) || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
})();
let keypadLayout = keypadLayouts.includes(keypadPrefs.layout) ? keypadPrefs.layout : "common";
let keypadGeometry = keypadPrefs.geometry && typeof keypadPrefs.geometry === "object" ? keypadPrefs.geometry : null;
let keypadOpen = keypadPrefs.open !== false;

function saveKeypadPrefs(patch = {}) {
  Object.assign(keypadPrefs, patch);
  try { localStorage.setItem(keypadStorageKey, JSON.stringify(keypadPrefs)); } catch {}
}
const accidentalValues = {flat: -1, natural: 0, sharp: 1, "flat-flat": -2, "double-flat": -2, "double-sharp": 2, "sharp-sharp": 2};
const artifactLabels = {pdf: "PDF", midi: "MIDI", mp3: "MP3", mp4: "MP4", musicxml: "MusicXML"};
const jobLabels = {
  queued: "排队中", running: "运行中", succeeded: "完成",
  failed: "失败", cancelled: "已取消", stale: "源谱已更新",
};
const LIVE_JOBS = new Set(["queued", "running"]);
const ATTRS = ["time", "key", "clef"];
const SCORE_ZOOMS = [0.2, 0.25, 0.33, 0.4, 0.5, 0.6, 0.67, 0.75, 0.85, 1, 1.25, 1.5, 1.75, 2];
const state = {
  songs: [], session: null, visibleStaves: null, draftKey: "", xml: "", notes: new Map(), tracks: new Map(),
  selection: new Set(), anchor: null, focus: null, candidates: [], start: 0, count: 64, enterAtLastPage: false,
  rendering: null, renderToken: 0, renderTimer: null, renderAbort: null, editable: false, panel: null,
  scoreZoom: 1, fitScore: false,
  dragging: null, entryGhost: null, span: null, entry: false, duration: 5,
  dots: 0, accidental: null, entryMarks: new Set(), clipboard: null,
  entryPitch: null, chordAnchor: null, passage: null, selectedAccidental: null, inlineLyric: null,
  repeatChord: null,
  lyricGroup: null, lyricVerse: "1", lyricRendered: null, lyricShownFocus: null, lyricFocusAfterRender: null,
  spanData: [], activeSpan: null, marquee: null, spanDrag: null, pointed: null,
  audit: null, auditTimer: null, auditAbort: null, engraving: [], findings: new Map(), reviewFocus: null,
  preview: null, aiPreview: null, enabledTracks: null, cursor: null, playerState: "stopped", playToken: 0,
  playFrom: null, prefetchTimer: null, followedSystem: null,
  jobs: [], jobId: null, jobTimer: null, task: Promise.resolve(), toastTimer: null, pendingDelete: null,
  mixBySong: new Map(), mixSaveTimer: null, mixDirty: false, mixSaving: Promise.resolve(), mixSequence: 0,
  previewStale: false,
};

const exportDock = createExportDock({
  root: document.getElementById("export-dock"),
  documentRef: document,
  onCancel: async (id) => {
    try {
      await api(`/api/job/${encodeURIComponent(id)}/cancel`, {});
    } catch (error) {
      report(error);
      throw error;
    }
    await loadJobs();
  },
});
exportDock.bind();

let playheadLine = null;
let assistant = null;
const geometryIds = new WeakMap();
let nextGeometryId = 1;

const player = createPlayer({
  onCursor(cursor) {
    const measureChanged = state.cursor?.measure !== cursor.measure;
    state.cursor = cursor;
    if (cursor.measure < state.start || cursor.measure >= state.start + state.count) {
      setWindow(cursor.measure, {keepSelection: true});
    } else {
      refreshMarks();
      if (measureChanged || state.followedSystem == null) scrollToPlayingMeasure();
    }
  },
  onState(next) {
    state.playerState = next;
    const play = $("play-button");
    play.textContent = next === "playing" ? "Ⅱ" : "▶";
    play.title = next === "playing" ? "暂停 (空格 / P)" : "播放 (空格 / P)";
    play.setAttribute("aria-label", play.title);
    if (next === "stopped") {
      state.cursor = null;
      state.followedSystem = null;
      $("viewport").removeAttribute("data-follow");
      refreshMarks();
    } else {
      $("viewport").dataset.follow = "true";
      if (next === "playing") state.followedSystem = null;
    }
  },
  onError(error) { report(error); },
});

function notify(message, kind = "info") {
  clearTimeout(state.toastTimer);
  const toast = $("toast");
  toast.textContent = message;
  toast.dataset.kind = kind;
  toast.hidden = false;
  state.toastTimer = setTimeout(() => { toast.hidden = true; }, kind === "error" ? 8500 : 3600);
}

function report(error) {
  const message = error?.message || String(error);
  notify(/failed to fetch|networkerror|load failed/i.test(message) ? "连接中断，重启 start.bat。" : message, "error");
}

function sessionPath(suffix) {
  return `/api/session/${encodeURIComponent(state.session.session)}/${suffix}`;
}

function queue(operation) {
  state.task = state.task.catch(() => {}).then(operation).catch(report);
  return state.task;
}

function focused() { return state.notes.get(state.focus); }
function staffPixels() { return state.rendering?.staffPixels ?? 6.2; }

function staffKey(part, staff) { return `${part}:${staff}`; }

function isVisible(note) {
  return !state.visibleStaves || (note && state.visibleStaves.has(staffKey(note.partIndex, note.staff)));
}

function staffRows() {
  return state.session.index.parts.flatMap((part, index) => {
    const name = part.name || part.id;
    return Array.from({length: part.staves}, (_, row) => ({
      part, index, staff: row + 1,
      label: part.staves === 1 ? name : `${name} · 谱表 ${row + 1}`,
    }));
  });
}

function renderStaffChoices() {
  const list = $("staff-options");
  const rows = staffRows();
  const all = $("all-staves");
  all.checked = !state.visibleStaves;
  all.indeterminate = Boolean(state.visibleStaves?.size);
  if (list.children.length === rows.length) {
    for (const {firstChild: input} of list.children) {
      input.checked = !state.visibleStaves || state.visibleStaves.has(input.value);
    }
    return;
  }
  list.replaceChildren(...rows.map(({index, staff, label}) => {
    const row = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = staffKey(index, staff);
    input.checked = !state.visibleStaves || state.visibleStaves.has(input.value);
    row.append(input, label);
    return row;
  }));
}

function filterStaves(keys) {
  state.visibleStaves = keys.length === scoreStaves().length ? null : new Set(keys);
  state.passage = state.span = state.pointed = state.selectedAccidental = null;
  for (const id of state.selection) if (!isVisible(state.notes.get(id))) state.selection.delete(id);
  if (state.focus && !state.selection.has(state.focus)) state.focus = state.selection.values().next().value ?? null;
  state.anchor = state.focus;
  state.count = pageSize();
  state.start = Math.floor(state.start / state.count) * state.count;
  renderStaffChoices();
  refreshControls();
  renderLyricReview();
  scheduleRender();
}

function maxMeasure() {
  return Math.max(0, ...(state.session?.index.parts || []).map((part) => part.measures.length));
}

function measureNumber(index) {
  const part = state.session?.index.parts[focused()?.partIndex ?? 0];
  return part?.measures[index]?.number ?? String(index + 1);
}

function identify(note) {
  if (!note) return "";
  if (note.rest) return "休止";
  if (note.step == null) return "无固定音高";
  return `${note.step}${sign[note.alter] ?? note.alter ?? ""}${note.octave}`;
}

function choosePitch(key, explicitOctave, alteration = state.accidental) {
  const note = focused();
  const seed = state.entry && state.entryPitch != null ? state.entryPitch : note?.step == null
    ? 60 : (note.octave + 1) * 12 + semitones[letters.indexOf(note.step)] + note.alter;
  const offset = semitones[letters.indexOf(key)];
  const keyAccidental = alteration == null
    ? (note?.keyAlterations?.[key] ?? defaultAccidental(note?.fifths ?? note?.keyFifths, key))
    : alteration;
  const octave = explicitOctave ?? Math.round((seed - offset - keyAccidental) / 12) - 1;
  return {step: key, alter: keyAccidental, octave: Math.max(0, Math.min(9, octave))};
}

function defaultAccidental(fifths, step) {
  const key = Number(fifths || 0);
  const ordering = key < 0 ? "BEADGCF" : "FCGDAEB";
  const i = ordering.indexOf(step);
  return i >= 0 && i < Math.abs(key) ? Math.sign(key) : 0;
}

function fromMidi(midi) {
  const [step, alter] = chromatic[midi % 12];
  return {step, alter, octave: Math.floor(midi / 12) - 1};
}

function fromMidiForNote(midi, note = focused()) {
  if (!note?.step || note.midi == null) return fromMidi(midi);
  const adjusted = midi + writtenMidi(note) - note.midi;
  return fromMidi(Math.max(12, Math.min(119, adjusted)));
}

function currentDuration(index = state.duration, dots = state.dots) {
  const value = durationValues[index];
  if (!dots) return value;
  const [numerator, denominator = "1"] = value.split("/");
  const scale = 2 ** dots;
  return `${Number(numerator) * (2 * scale - 1)}/${Number(denominator) * scale}`;
}

function reindex(index) {
  state.notes = indexNotes(index, 0, maxMeasure());
  state.tracks = new Map();
  for (const note of state.notes.values()) {
    if (!state.tracks.has(note.group)) state.tracks.set(note.group, []);
    state.tracks.get(note.group).push(note);
  }
  for (const notes of state.tracks.values()) {
    notes.sort((a, b) => a.measure - b.measure || quarters(a.onset) - quarters(b.onset));
  }
}

function updateSession(session, {reset = false} = {}) {
  const changed = !state.session || state.session.version !== session.version ||
    state.session.session !== session.session;
  const index = session.index;
  state.session = index ? session : {...session, index: state.session?.index};
  if (index && (changed || reset)) reindex(index);
  $("score-title").textContent = state.session.index?.header?.title ||
    state.songs.find((song) => song.id === session.song)?.title || session.song;
  updateLibraryTitle();
  if (changed || reset) state.activeSpan = null;
  if (reset) {
    state.selection.clear();
    state.focus = null;
    state.anchor = null;
    state.visibleStaves = null;
    state.start = 0;
    state.enterAtLastPage = false;
    state.span = null;
    state.candidates = [];
    state.entry = false;
    state.entryMarks.clear();
    state.accidental = null;
    state.repeatChord = null;
    state.duration = 5;
    state.dots = 0;
    state.chordAnchor = null;
    state.passage = null;
    state.playFrom = null;
    state.pointed = null;
    state.selectedAccidental = null;
    state.lyricGroup = null;
    state.lyricVerse = "1";
    state.lyricRendered = null;
    state.lyricShownFocus = null;
    state.lyricFocusAfterRender = null;
    closeInlineLyric();
    $("notation").removeAttribute("data-entry");
    state.count = pageSize();
    state.enabledTracks = null;
    $("staff-menu").open = false;
    $("staff-options").replaceChildren();
    renderStaffChoices();
  } else {
    state.selection = new Set([...state.selection].filter((id) => state.notes.has(id)));
    if (!state.notes.has(state.focus)) state.focus = null;
    if (!state.notes.has(state.anchor)) state.anchor = state.focus;
  }
  if (changed || reset) clearPreview();
  $("toolbars").inert = false;
  $("transport").inert = false;
  syncKeypadChrome();
  $("undo-button").disabled = !session.can_undo;
  $("redo-button").disabled = !session.can_redo;
  $("save-button").disabled = !session.dirty;
  $("original-button").disabled = !state.songs.find((song) => song.id === session.song)?.original;
  $("export-menu").querySelector("summary").setAttribute("aria-disabled", "false");
  const pending = Boolean(session.conflict || session.dirty);
  $("save-state").textContent = session.conflict ? "源谱已变更" : session.dirty ? "未保存草稿" : "";
  $("save-state").hidden = !pending;
  $("save-state").classList.toggle("dirty", pending);
  refreshControls();
  syncTransposeMenu();
  if (changed || reset) {
    state.audit = null;
    state.engraving = [];
    state.findings.clear();
    if (state.panel === "audit") renderAudit();
    scheduleAudit(reset ? 120 : 550);
  }
  if ((changed && index) || reset) scheduleRender(reset ? 0 : 80);
  if (state.start >= maxMeasure() && maxMeasure()) setWindow(maxMeasure() - 1, {keepSelection: true});
}

function pageSize() {
  return scoreWindow(state.session.index);
}

function setWindow(measure, {keepSelection = false} = {}) {
  if (!state.session || !maxMeasure()) return;
  const value = Math.max(0, Math.min(maxMeasure() - 1, measure));
  const start = Math.floor(value / state.count) * state.count;
  if (start === state.start && state.rendering) return;
  state.start = start;
  if (!keepSelection) {
    state.selection.clear();
    state.focus = null;
    state.anchor = null;
  }
  $("viewport").scrollTop = 0;
  refreshControls();
  scheduleRender();
}

function updateLocation() {
  const pages = state.rendering?.pages || [];
  $("prev-page").disabled = !state.editable || !neighborPage(pages, -1) && state.start <= 0;
  $("next-page").disabled = !state.editable ||
    !neighborPage(pages, 1) && state.start + state.count >= maxMeasure();
}

function currentPage(pages) {
  if (!pages.length) return undefined;
  const viewport = $("viewport");
  const lastTop = pages.at(-1).getBoundingClientRect().top;
  if (viewport.scrollHeight > viewport.clientHeight + 2 &&
      viewport.scrollTop >= viewport.scrollHeight - viewport.clientHeight - 2) {
    return pages.find((page) => Math.abs(page.getBoundingClientRect().top - lastTop) <= 1);
  }
  const top = viewport.getBoundingClientRect().top + parseFloat(getComputedStyle(viewport).paddingTop) + 2;
  let current = pages[0];
  for (const page of pages) {
    const y = page.getBoundingClientRect().top;
    if (y > top) break;
    if (y > current.getBoundingClientRect().top + 1) current = page;
  }
  return current;
}

function neighborPage(pages, direction) {
  const top = currentPage(pages)?.getBoundingClientRect().top;
  if (top === undefined) return null;
  return direction > 0 ? pages.find((page) => page.getBoundingClientRect().top > top + 1)
    : pages.findLast((page) => page.getBoundingClientRect().top < top - 1);
}

function scrollToPage(page, offset = 0) {
  const viewport = $("viewport");
  viewport.scrollTop += page.getBoundingClientRect().top - viewport.getBoundingClientRect().top -
    parseFloat(getComputedStyle(viewport).paddingTop) + offset;
}

function turnPage(direction) {
  const pages = state.rendering?.pages || [];
  const target = neighborPage(pages, direction);
  if (target) {
    scrollToPage(target);
    return;
  }
  state.enterAtLastPage = direction < 0;
  setWindow(state.start + direction * state.count, {keepSelection: Boolean(state.span)});
}

function setScoreZoom(zoom, fit = false) {
  const viewport = $("viewport");
  const pages = state.rendering?.pages || [];
  const anchor = currentPage(pages);
  const {paddingTop, paddingBottom, paddingLeft, paddingRight} = getComputedStyle(viewport);
  if (fit) {
    const millimeter = 96 / 25.4;
    const width = viewport.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight) - 2;
    const height = viewport.clientHeight - parseFloat(paddingTop) - parseFloat(paddingBottom) - 2;
    zoom = Math.min(width / (210 * millimeter), height / (297 * millimeter), SCORE_ZOOMS.at(-1));
    zoom = Math.max(0.05, Math.floor(zoom * 100) / 100);
  }
  const previous = state.scoreZoom;
  const offset = anchor ? viewport.getBoundingClientRect().top + parseFloat(paddingTop)
    - anchor.getBoundingClientRect().top : 0;
  const same = previous === zoom && fit === state.fitScore;
  state.scoreZoom = zoom;
  state.fitScore = fit;
  $("notation").style.setProperty("--score-zoom", zoom);
  $("zoom-reset").textContent = `${Math.round(zoom * 100)}%`;
  $("zoom-out").disabled = zoom <= SCORE_ZOOMS[0];
  $("zoom-in").disabled = zoom >= SCORE_ZOOMS.at(-1);
  $("zoom-fit").setAttribute("aria-pressed", String(fit));
  if (anchor && !same) scrollToPage(anchor, fit ? 0 : Math.max(0, offset) * zoom / previous);
  positionInlineLyric();
  updateLocation();
}

function stepScoreZoom(direction) {
  const next = direction > 0 ? SCORE_ZOOMS.find((zoom) => zoom > state.scoreZoom + 1e-6)
    : SCORE_ZOOMS.findLast((zoom) => zoom < state.scoreZoom - 1e-6);
  if (next !== undefined) setScoreZoom(next);
}

function updateAiPreviewBanner() {
  const banner = $("ai-preview-banner");
  if (!banner) return;
  const preview = state.aiPreview;
  banner.hidden = !preview;
  if (!preview) return;
  banner.classList.toggle("is-error", Boolean(preview.error));
  const summary = (preview.summary || []).join("；");
  const title = $("ai-preview-title");
  const text = $("ai-preview-text");
  const stateLabel = $("ai-preview-state");
  if (title) {
    title.textContent = preview.error
      ? (preview.errorCode === "ai_conflict" ? "AI 修改已过期" : "无法应用 AI 修改")
      : "待确认的 AI 修改";
  }
  if (text) text.textContent = preview.error || summary || `${preview.count || 1} 项改动`;
  if (stateLabel) {
    stateLabel.textContent = preview.error
      ? (preview.errorCode === "ai_conflict" ? "草稿已变更" : "应用失败")
      : "尚未应用";
  }
  banner.dataset.fingerprint = preview.fingerprint || "";
}

function applyAiPreview(info) {
  if (!info || !(info.changeId || info.runId) || !state.session) return;
  const changeId = info.changeId || info.runId;
  const prev = state.aiPreview;
  if (prev && (prev.changeId || prev.runId) === changeId && prev.fingerprint === info.fingerprint) {
    prev.count = Number(info.count) || prev.count;
    prev.types = Array.isArray(info.types) ? info.types : prev.types;
    prev.summary = Array.isArray(info.summary) ? info.summary : prev.summary;
    prev.error = "";
    prev.errorCode = "";
    updateAiPreviewBanner();
    refreshControls();
    return;
  }
  if (state.playerState !== "stopped") stopPlayback();
  state.aiPreview = {
    runId: changeId,
    changeId,
    chatId: info.chatId || "",
    fingerprint: info.fingerprint || "",
    count: Number(info.count) || 0,
    types: Array.isArray(info.types) ? info.types : [],
    summary: Array.isArray(info.summary) ? info.summary : [],
    error: "",
    errorCode: "",
    baseVersion: info.base_version ?? null,
    baseRevision: info.base_revision ?? null,
    renderKey: "", xml: "", spans: [], index: null, notes: new Map(),
  };
  updateAiPreviewBanner();
  scheduleRender(0);
  refreshControls();
}

function applyAiError(change, error) {
  const preview = state.aiPreview;
  if (!preview || !change?.id) return;
  if ((preview.changeId || preview.runId) !== change.id) return;
  preview.error = error?.message || error?.data?.message || String(error || "应用失败");
  preview.errorCode = error?.code || error?.data?.code || "apply";
  updateAiPreviewBanner();
}

function clearAiPreview({render = true, controls = true} = {}) {
  if (!state.aiPreview) return;
  state.aiPreview = null;
  updateAiPreviewBanner();
  if (render) scheduleRender(0);
  if (controls) refreshControls();
}

function scheduleRender(delay = 0) {
  clearTimeout(state.renderTimer);
  state.renderAbort?.abort();
  state.renderAbort = new AbortController();
  const token = ++state.renderToken;
  const signal = state.renderAbort.signal;
  state.editable = false;
  updateLocation();
  state.renderTimer = setTimeout(() => displayScore(token, signal).catch((error) => {
    if (token !== state.renderToken || error.name === "AbortError") return;
    $("score-message").replaceChildren(Object.assign(document.createElement("p"), {textContent: error.message}));
    $("score-message").hidden = false;
    $("paper").hidden = true;
    report(error);
  }), delay);
}

async function displayScore(token, signal) {
  if (!state.session) return;
  if (state.visibleStaves?.size === 0) {
    state.rendering = null;
    state.engraving = [];
    renderLayoutReview();
    $("notation").replaceChildren();
    $("score-message").textContent = "未选择声部";
    $("score-message").hidden = false;
    $("paper").hidden = true;
    return;
  }
  const version = state.session.version;
  const preview = state.aiPreview;
  let xml;
  let spans;
  let notes;
  let index;
  if (preview) {
    const previewId = preview.changeId || preview.runId;
    const previewKey = `${previewId}:${preview.fingerprint}:${state.start}:${state.count}`;
    if (preview.renderKey !== previewKey) {
      const params = new URLSearchParams({start: state.start, count: state.count});
      let data;
      try {
        data = await api(`/api/ai/changes/${encodeURIComponent(previewId)}/preview?${params}`, undefined, {signal});
      } catch (error) {
        if (error?.name === "AbortError") throw error;
        if (["preview_unavailable", "change_missing"].includes(error?.code)) {
          if (state.aiPreview === preview) clearAiPreview();
          return;
        }
        throw error;
      }
      if (token !== state.renderToken || state.aiPreview !== preview) return;
      const payload = data.preview || {};
      const nextIndex = payload.index || state.session.index;
      const measures = Math.max(0, ...(nextIndex.parts || []).map((part) => part.measures.length));
      preview.xml = payload.xml || "";
      preview.spans = payload.spans || [];
      preview.index = nextIndex;
      preview.notes = indexNotes(nextIndex, 0, measures);
      preview.renderKey = previewKey;
    }
    xml = preview.xml;
    spans = preview.spans;
    notes = preview.notes;
    index = preview.index;
  } else {
    const key = `${state.session.session}:${version}:${state.start}:${state.count}`;
    if (key !== state.draftKey) {
      const params = new URLSearchParams({version, start: state.start, count: state.count});
      const [result, spanPayload] = await Promise.all([
        request(`${sessionPath("score.xml")}?${params}`, {signal}),
        api(`${sessionPath("spans")}?${params}`, undefined, {signal}),
      ]);
      const loaded = await result.text();
      if (token !== state.renderToken) return;
      state.spanData = spanPayload.spans ?? [];
      state.xml = loaded;
      state.draftKey = key;
    }
    xml = state.xml;
    spans = state.spanData;
    notes = state.notes;
    index = state.session.index;
  }
  const target = $("notation");
  const sheet = document.createElement("div");
  sheet.className = "engraved-score";
  sheet.style.visibility = "hidden";
  sheet.style.position = "absolute";
  $("paper").hidden = false;
  $("score-message").hidden = true;
  target.append(sheet);
  let result;
  try {
    await document.fonts.ready;
    result = await drawScorePages(sheet, {
      xml, index, spans,
      notes, visibleStaves: state.visibleStaves, start: state.start, count: state.count,
      title: $("score-title").textContent,
    });
  } catch (error) {
    sheet.remove();
    throw error;
  }
  if (token !== state.renderToken) { sheet.remove(); return; }
  state.engraving = result.audit();
  sheet.style.removeProperty("position");
  sheet.style.removeProperty("visibility");
  sheet.classList.add("score-view");
  if (state.aiPreview) sheet.classList.add("is-ai-preview");
  target.replaceChildren(sheet);
  target.dataset.windowStart = state.start;
  target.dataset.scoreVersion = version;
  if (state.aiPreview) target.dataset.aiPreview = state.aiPreview.fingerprint || "1";
  else delete target.dataset.aiPreview;
  state.rendering = result;
  state.editable = !state.aiPreview;
  if (state.fitScore) setScoreZoom(state.scoreZoom, true);
  if (state.enterAtLastPage) {
    state.enterAtLastPage = false;
    scrollToPage(result.pages.at(-1));
  }
  updateLocation();
  refreshMarks();
  if (state.reviewFocus) {
    const hit = result.targets.get(state.reviewFocus)?.[0];
    if (hit) hit.rect.scrollIntoView({block: "center", inline: "nearest"});
    state.reviewFocus = null;
  } else if (state.cursor) scrollToPlayingMeasure({force: true});
  renderLyricReview();
  renderLayoutReview();
  renderLyricPanel();
  if (state.lyricFocusAfterRender) {
    const pending = state.lyricFocusAfterRender;
    state.lyricFocusAfterRender = null;
    requestAnimationFrame(() => focusLyricInput(pending));
  }
  schedulePrefetch();
}

function select(id, {extend = false, toggle = false, sound = true, keepObject = false} = {}) {
  const note = state.notes.get(id);
  if (!note) return;
  state.chordAnchor = null;
  if (!keepObject) {
    state.pointed = null;
    state.passage = null;
    state.selectedAccidental = null;
    state.activeSpan = null;
  }
  if (state.span) {
    if (!state.span.anchor) {
      state.span.anchor = id;
      notify("选择终点音符");
    } else if (state.span.anchor !== id) {
      const pending = state.span;
      state.span = null;
      queue(() => apply({type: "span", id: pending.anchor, end: id, mark: pending.mark,
        ...(pending.attrs || {})}));
    }
  }
  if (extend && state.anchor) {
    const anchor = state.notes.get(state.anchor);
    const matching = state.tracks.get(anchor.group);
    const from = matching.findIndex((item) => item.id === anchor.id);
    const to = matching.findIndex((item) => item.id === id);
    if (to !== -1) {
      state.selection = new Set(matching.slice(Math.min(from, to), Math.max(from, to) + 1).map((item) => item.id));
    } else {
      state.selection = new Set([anchor.id, id]);
    }
  } else if (toggle) {
    if (state.selection.has(id)) state.selection.delete(id);
    else state.selection.add(id);
    state.anchor = id;
  } else {
    state.selection = new Set([id]);
    state.anchor = id;
  }
  state.focus = id;
  state.playFrom = {measure: note.measure, onset: quarters(note.onset)};
  if (note.measure < state.start || note.measure >= state.start + state.count) {
    setWindow(note.measure, {keepSelection: true});
  }
  if (sound && state.playerState !== "playing") audition(null, note);
  refreshControls();
}

function clearSelection() {
  state.chordAnchor = null;
  state.passage = null;
  state.selectedAccidental = null;
  state.activeSpan = null;
  state.pointed = null;
  state.candidates = [];
  state.selection.clear();
  state.focus = state.anchor = null;
  $("score-actions").hidden = true;
  refreshControls();
}

function move(offset, extend = false) {
  const previous = focused();
  if (!previous) {
    const note = [...state.notes.values()].find((item) => item.measure >= state.start && isVisible(item));
    if (note) select(note.id);
    return;
  }
  const row = state.tracks.get(previous.group);
  const index = row.findIndex((note) => note.id === previous.id);
  const next = state.entry && offset > 0
    ? row.slice(index + 1).find((note) => !note.chord && !note.grace)
    : row[index + offset];
  if (next) select(next.id, {extend});
}

function updateSelectionDetails() {
  const note = focused();
  const description = note
    ? `${note.partName} · 第 ${note.number} 小节 · 谱表 ${note.staff}／声部 ${note.voice} · ${identify(note)}`
    : "";
  $("note-description").textContent = note
    ? `${description} · 拍点 ${note.onset} · 时值 ${note.duration} 拍`
    : "";
  if (document.activeElement !== $("pitch-name")) $("pitch-name").value = note?.step == null ? "" :
    `${note.step}${(note.alter > 0 ? "#" : "b").repeat(Math.abs(note.alter))}${note.octave}`;
  if (!$("lyric-form").contains(document.activeElement)) setLyricFields(note);
  $("selection-candidates").replaceChildren(...state.candidates.map((id) => {
    const candidate = state.notes.get(id);
    if (!candidate) return document.createDocumentFragment();
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${identify(candidate)} · ${candidate.voice}`;
    button.setAttribute("aria-pressed", String(id === state.focus));
    button.addEventListener("click", () => select(id));
    return button;
  }));
  syncLyricPanelSelection();
}

function setLyricFields(note) {
  const verse = $("verse-input").value || "1";
  const lyric = note?.lyrics?.find?.((item) => String(item.verse ?? item.number ?? 1) === verse);
  const segments = lyric?.segments;
  $("lyric-input").value = segments?.length > 1 ? segments.join(" / ") :
    lyric?.text ?? (verse === "1" ? note?.lyric : "") ?? "";
  $("lyric-elision").checked = segments?.length > 1;
  $("syllabic-input").value = lyric?.syllabic || "single";
  $("lyric-extend").value = lyric?.extendType || (lyric?.extend ? "plain" : "");
}

function refreshMarks() {
  if (!state.rendering) return;
  const active = new Set();
  const cursor = state.cursor;
  if (cursor) {
    const bar = state.preview?.data.bars.find((item) => item.measure === cursor.measure &&
      item.tick <= cursor.tick && cursor.tick < item.endTick);
    const beat = bar ? (cursor.tick - bar.tick) / state.preview.data.ppq : 0;
    for (const [id] of state.rendering.targets) {
      const note = state.notes.get(id);
      if (note?.measure === cursor.measure && quarters(note.onset) <= beat &&
          beat < quarters(note.onset) + quarters(note.duration)) active.add(id);
    }
  }
  state.rendering.marks(state.passage ? new Set() : state.selection, active, state.passage,
    state.selectedAccidental, state.entry ? state.focus : null, state.activeSpan, state.findings);
  updatePlayhead();
  positionInlineLyric();
}

function geometryId(object) {
  if (!geometryIds.has(object)) geometryIds.set(object, nextGeometryId++);
  return geometryIds.get(object);
}

function activeSystem(measure) {
  if (measure == null || !state.rendering) return null;
  const groups = new Map();
  for (const entry of state.rendering.measures.values()) {
    if (entry.note.measure !== measure) continue;
    const svg = entry.rect.ownerSVGElement;
    if (!svg) continue;
    const system = entry.system || entry.staffLine || svg;
    const key = `${geometryId(svg)}:${geometryId(system)}`;
    if (!groups.has(key)) groups.set(key, {key, svg, system, entries: []});
    groups.get(key).entries.push(entry);
  }
  const candidates = [...groups.values()];
  if (!candidates.length) return null;
  const active = state.rendering.targets.get(state.focus)?.find((hit) => hit.note.measure === measure);
  if (active?.svg) {
    const match = candidates.find((group) => group.svg === active.svg);
    if (match) return match;
  }
  return candidates.sort((left, right) =>
    Math.min(...left.entries.map((entry) => Number(entry.rect.getAttribute("y")))) -
    Math.min(...right.entries.map((entry) => Number(entry.rect.getAttribute("y")))))[0];
}

function updatePlayhead() {
  const cursor = state.cursor;
  const geometry = cursor && activeSystem(cursor.measure);
  if (!geometry) {
    if (playheadLine) playheadLine.remove();
    playheadLine = null;
    return;
  }
  const entries = geometry.entries;
  const xValues = entries.map((entry) => Number(entry.rect.getAttribute("x")));
  const widths = entries.map((entry) => Number(entry.rect.getAttribute("width")));
  const yValues = entries.map((entry) => Number(entry.rect.getAttribute("y")));
  const heights = entries.map((entry) => Number(entry.rect.getAttribute("height")));
  const left = Math.min(...xValues);
  const right = Math.max(...xValues.map((x, index) => x + widths[index]));
  const top = Math.min(...yValues);
  const bottom = Math.max(...yValues.map((y, index) => y + heights[index]));
  const bars = state.preview?.data.bars || [];
  const bar = bars.find((item) => item.measure === cursor.measure && item.tick <= cursor.tick &&
    cursor.tick < item.endTick) || bars.find((item) => item.measure === cursor.measure);
  const progress = bar && bar.endTick > bar.tick
    ? Math.max(0, Math.min(1, (cursor.tick - bar.tick) / (bar.endTick - bar.tick))) : 0;
  const x = left + progress * (right - left);
  let layer = entries[0].rect.parentNode;
  if (!playheadLine || !playheadLine.isConnected || playheadLine.parentNode !== layer ||
      playheadLine.ownerSVGElement !== geometry.svg) {
    playheadLine?.remove();
    playheadLine = document.createElementNS("http://www.w3.org/2000/svg", "line");
    playheadLine.setAttribute("class", "playhead-line");
    playheadLine.setAttribute("aria-hidden", "true");
    layer.append(playheadLine);
  }
  playheadLine.setAttribute("x1", x);
  playheadLine.setAttribute("x2", x);
  playheadLine.setAttribute("y1", top - 8);
  playheadLine.setAttribute("y2", bottom + 8);
}

function scrollToPlayingMeasure({force = false} = {}) {
  const measure = state.cursor?.measure;
  const geometry = activeSystem(measure);
  if (!geometry) return;
  if (!force && state.followedSystem === geometry.key) return;
  state.followedSystem = geometry.key;
  const viewport = $("viewport");
  const top = Math.min(...geometry.entries.map((entry) => entry.rect.getBoundingClientRect().top));
  const target = viewport.getBoundingClientRect().top + 8;
  const delta = top - target;
  if (Math.abs(delta) > 1) viewport.scrollTop += delta;
}

function refreshControls() {
  updateLocation();
  updateSelectionDetails();
  refreshMarks();
  $("entry-toggle").setAttribute("aria-pressed", String(state.entry));
  const note = focused();
  const shownDuration = state.entry || !note?.type ? state.duration : durationTypes.indexOf(note.type);
  const shownAccidental = state.entry ? state.accidental : accidentalValues[note?.accidental];
  const shownDots = state.entry || !note?.type ? state.dots : note.dots || 0;
  const dotPressed = String(shownDots === 1);
  for (const button of document.querySelectorAll('[data-keypad-action="dot"]')) {
    button.setAttribute("aria-pressed", dotPressed);
  }
  const restPressed = String(!state.entry && Boolean(note?.rest));
  for (const button of document.querySelectorAll('[data-keypad-action="rest"]')) {
    button.setAttribute("aria-pressed", restPressed);
  }
  const tiePressed = String(!state.entry && Boolean(note?.marks?.includes("tied")));
  for (const button of document.querySelectorAll('[data-keypad-action="tie"]')) {
    button.setAttribute("aria-pressed", tiePressed);
  }
  for (const button of document.querySelectorAll("[data-duration]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.duration) === shownDuration));
  }
  for (const button of document.querySelectorAll("[data-accidental]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.accidental) === shownAccidental));
  }
  const directions = state.entry ? [] : noteDirections(note);
  for (const button of document.querySelectorAll("[data-keypad-mark]")) {
    const mark = button.dataset.keypadMark;
    const target = note && (note.grace ? note : atSlot(rhythmicSlot(note)) || note);
    const attrs = button.dataset.keypadStrokes ? {strokes: Number(button.dataset.keypadStrokes)} : {};
    const strokes = mark === "tremolo" && attrs.strokes ? attrs.strokes : null;
    const pressed = state.entry
      ? state.entryMarks.has(entryMarkKey(mark, attrs))
      : Boolean(target?.marks?.includes(mark)) &&
        (strokes == null || target?.tremoloStrokes === strokes);
    button.setAttribute("aria-pressed", String(pressed));
  }
  for (const button of document.querySelectorAll("[data-keypad-dynamic]")) {
    const value = button.dataset.keypadDynamic;
    const pressed = state.entry
      ? state.entryMarks.has(`dynamic:${value}`)
      : directions.some((item) => item.type === "dynamics" && item.label.split(/\s+/).includes(value));
    button.setAttribute("aria-pressed", String(pressed));
  }
  for (const button of document.querySelectorAll("[data-keypad-text]")) {
    const value = button.dataset.keypadText;
    const pressed = state.entry
      ? state.entryMarks.has(`text:${value}`)
      : directions.some((item) => item.type === "words" && item.label.trim() === value);
    button.setAttribute("aria-pressed", String(pressed));
  }
  for (const button of document.querySelectorAll("[data-keypad-dots]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.keypadDots) === shownDots));
  }
  for (const button of document.querySelectorAll('[data-keypad-action="cautionary"]')) {
    button.setAttribute("aria-pressed", String(!state.entry && Boolean(note?.accidentalCautionary)));
  }
  for (const button of document.querySelectorAll('[data-keypad-action="parentheses"]')) {
    button.setAttribute("aria-pressed", String(!state.entry && Boolean(note?.accidentalParentheses)));
  }
  const undo = $("keypad").querySelector('[data-keypad-action="undo"]');
  const redo = $("keypad").querySelector('[data-keypad-action="redo"]');
  if (undo) undo.disabled = !state.session?.can_undo;
  if (redo) redo.disabled = !state.session?.can_redo;
  assistant?.refreshContext();
  renderKeypadLayout();
}

async function refreshCatalog() {
  const catalog = await api("/api/catalog");
  state.songs = catalog.songs;
  updateLibraryTitle();
  if ($("library-dialog").open) renderLibrary();
}

function renderLibrary() {
  const songs = state.songs || [];
  $("library-list").replaceChildren(...songs.map((song) => {
    const button = Object.assign(document.createElement("button"), {type: "button", className: "library-item"});
    const text = document.createElement("span");
    text.className = "library-item-text";
    const title = document.createElement("strong");
    title.textContent = song.title || song.id;
    text.append(title);
    const detail = [song.composer, song.id !== song.title && song.id].filter(Boolean).join(" · ");
    if (detail) text.append(Object.assign(document.createElement("small"), {textContent: detail}));
    button.append(text);
    button.addEventListener("click", () => {
      $("library-dialog").close();
      if (song.has_score) queue(() => openSong(song.id));
      else if (song.original?.url) {
        const url = song.original.kind === "pdf"
          ? pdfViewerUrl(song.original.url, song.title || song.id)
          : song.original.url;
        window.open(url, "_blank", "noopener");
      }
    });
    const row = document.createElement("li");
    row.append(button);
    return row;
  }));
  $("library-empty").hidden = songs.length > 0;
}

function openLibrary() {
  if (!$("library-dialog").open) $("library-dialog").showModal();
  $("library-import-status").dataset.kind = "";
  $("library-import-status").textContent = "";
  renderLibrary();
  refreshCatalog().then(() => { if ($("library-dialog").open) renderLibrary(); }).catch(report);
}

async function leaveCurrentForImport() {
  if (!state.session?.dirty) return true;
  const decision = await showDialog("switch-dialog");
  if (decision === "cancel" || !decision) return false;
  if (decision === "save") await save();
  if (decision === "discard") await mutate("discard");
  return true;
}

async function importMusicXml(file) {
  if (!file) return;
  const status = $("library-import-status");
  const button = $("library-import-button");
  if (!/\.(musicxml|mxl|xml)$/i.test(file.name)) {
    status.dataset.kind = "error";
    status.textContent = "仅支持 .musicxml / .xml / .mxl";
    notify("仅支持 .musicxml / .xml / .mxl", "error");
    return;
  }
  if (!await leaveCurrentForImport()) return;
  button.disabled = true;
  status.dataset.kind = "busy";
  status.textContent = `正在导入 ${file.name}…`;
  try {
    const response = await request("/api/import", {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-MuseSheet-Filename": encodeURIComponent(file.name),
      },
      body: file,
    });
    const result = await response.json();
    status.dataset.kind = "";
    status.textContent = "";
    await refreshCatalog();
    $("library-dialog").close();
    await openSong(result.song);
    notify(`已导入「${result.title || result.song}」`);
  } catch (error) {
    status.dataset.kind = "error";
    status.textContent = error.message || "导入失败";
    report(error);
  } finally {
    button.disabled = false;
    $("library-import-input").value = "";
  }
}

function updateLibraryTitle() {
  const current = state.session?.song;
  let title = state.session?.index?.header?.title || state.songs.find((song) => song.id === current)?.title || current;
  const nameKey = (name) => name.replace(/\s+/g, "").toLowerCase();
  if (current && title && nameKey(title) === nameKey(current)) title = current;
  $("library-title").textContent = title || "曲库";
  $("library-button").setAttribute("aria-label", title ? `曲库，当前 ${title}` : "曲库");
}

async function openSong(song, {reload = false} = {}) {
  if (!song) return;
  if (state.session?.song === song && !reload) return;
  clearAiPreview({render: false, controls: false});
  if (state.session?.dirty) {
    const decision = await showDialog("switch-dialog");
    if (decision === "cancel" || !decision) return;
    if (decision === "save") await save();
    if (decision === "discard") await mutate("discard");
  }
  stopPlayback();
  closePanel();
  const next = await api("/api/open", {song});
  state.session = next;
  state.count = pageSize();
  state.draftKey = "";
  state.rendering = null;
  $("notation").replaceChildren();
  delete $("notation").dataset.windowStart;
  delete $("notation").dataset.scoreVersion;
  $("score-message").replaceChildren(Object.assign(document.createElement("p"), {textContent: "正在加载曲谱…"}));
  $("score-message").hidden = false;
  $("paper").hidden = true;
  state.candidates = [];
  $("viewport").scrollTop = 0;
  updateSession(next, {reset: true});
  assistant?.onProjectChanged?.();
  toggleKeypad(keypadOpen);
  $("viewport").focus({preventScroll: true});
  if (next.conflict) notify("源谱已更新");
  else if (next.dirty) notify("草稿已恢复");
}

async function mutate(route, extra = {}, options = {}) {
  if (!state.session) return;
  if (state.aiPreview) {
    notify("有待确认修改，先应用或丢弃。", "error");
    return null;
  }
  const next = await api(sessionPath(route), {version: state.session.version, ...extra});
  updateSession(next, options);
  if (route === "undo" || route === "redo") state.chordAnchor = null;
  return next;
}

function orderedSelection() {
  return [...state.selection].map((id) => state.notes.get(id)).filter(Boolean).sort((a, b) =>
    a.measure - b.measure || quarters(a.onset) - quarters(b.onset) || a.staff - b.staff ||
    Number(a.id.split(":").at(-1)) - Number(b.id.split(":").at(-1)));
}

function requireNote() {
  const note = focused();
  if (!note) throw new Error("未选中音符");
  return note;
}

async function apply(command, {advance = false, sound = false} = {}) {
  const origin = focused();
  const target = command.id ? state.notes.get(command.id) : null;
  const oldSession = state.session;
  const next = await mutate("apply", {command});
  if (!next) return;
  if (oldSession.version === next.version) {
    if (sound) audition(null, origin);
    if (advance) move(1);
    return;
  }
  const at = target ?? origin;
  if (at && ["insert", "rhythm", "rest", "tuplet", "paste"].includes(command.type)) {
    const row = (state.tracks.get(at.group) || []).filter((note) => note.measure >= at.measure);
    const same = row.find((note) => note.measure === at.measure && quarters(note.onset) === quarters(at.onset));
    if (same) select(same.id, {sound: false});
  }
  if (sound && focused()) audition(null, focused());
  if (advance) move(1, false);
}

async function save() {
  if (!state.session || !state.session.dirty) return;
  await mutate("save", {include_index: false});
  await refreshCatalog();
}

function chordMidis(note) {
  if (!note || note.rest || note.midi == null) return [];
  if (note.grace) return [note.midi];
  const pitches = new Set([note.midi]);
  for (const item of state.tracks.get(note.group) || []) {
    if (item.rest || item.grace || item.midi == null) continue;
    if (item.measure !== note.measure || quarters(item.onset) !== quarters(note.onset)) continue;
    pitches.add(item.midi);
  }
  return [...pitches].sort((left, right) => left - right);
}

function audition(midi, note = focused()) {
  const pitches = Array.isArray(midi) ? midi : midi == null ? chordMidis(note) : [midi];
  if (!pitches.length) return;
  const part = state.session?.index.parts[note?.partIndex];
  const program = part?.staffPrograms?.[note?.staff] ?? part?.program;
  const voices = {"voice-male": 53, "voice-female": 52};
  Promise.resolve(player.audition(pitches, {duration: 0.21, program: voices[program] ?? program})).catch(report);
}

function scheduleAudit(delay) {
  clearTimeout(state.auditTimer);
  state.auditAbort?.abort();
  state.auditTimer = setTimeout(() => loadAudit().catch(report), delay);
}

async function loadAudit() {
  const {session, version} = state.session;
  const controller = new AbortController();
  state.auditAbort = controller;
  try {
    const data = await api(`${sessionPath("audit")}?version=${version}`, undefined, {signal: controller.signal});
    if (controller.signal.aborted || session !== state.session?.session || version !== state.session?.version) return;
    state.audit = data.issues;
    state.findings.clear();
    for (const issue of data.issues) {
      for (const bar of issue.bars) {
        const key = `${issue.part}:${bar}`;
        if (state.findings.get(key) !== "error") state.findings.set(key, issue.severity);
      }
    }
    refreshMarks();
    renderAudit();
  } catch (error) {
    if (controller.signal.aborted) return;
    $("audit-summary").textContent = "审查未完成";
    throw error;
  }
}

function currentKeyFifths() {
  const first = state.notes?.values().next().value;
  return Number.isInteger(first?.fifths) ? first.fifths : 0;
}

function syncTransposeMenu() {
  const select = $("transpose-key");
  const current = currentKeyFifths();
  if (select && current >= -7 && current <= 7) select.value = String(current);
}

function transposeAmount() {
  const value = Number($("transpose-delta").value);
  if (!Number.isInteger(value) || value < 1 || value > 12) throw new Error("半音数须为 1–12 的整数");
  return value;
}

async function transposeScore(delta, fifths = null) {
  if (!Number.isInteger(delta) || delta === 0) throw new Error("半音数须为非零整数");
  const command = {type: "transpose_score", delta};
  if (fifths != null) command.fifths = fifths;
  await apply(command, {sound: false});
  clearTimeout(state.auditTimer);
  await loadAudit();
  const warnings = (state.audit || []).filter((issue) => issue.severity === "warning" &&
    ["part_octave_suspect", "missing_8vb_suspect", "isolated_octave"].includes(issue.code));
  if (warnings.length) notify(`已移调，但${warnings[0].label}（${warnings.length} 条音域告警，请查看审查）`, "error");
  else notify(`已整曲移调 ${delta > 0 ? "+" : ""}${delta} 半音`);
  $("transpose-menu").open = false;
}

async function transposeToKey() {
  const target = Number($("transpose-key").value);
  if (!Number.isInteger(target) || target < -7 || target > 7) throw new Error("请选择目标调");
  const current = currentKeyFifths();
  if (target === current) throw new Error(`当前已是 ${keySignatureName(current)} 调`);
  await transposeScore(transposeDeltaForKey(current, target), target);
}


function locateNote(note) {
  if (!note) return;
  if (!isVisible(note)) {
    filterStaves([...state.visibleStaves, staffKey(note.partIndex, note.staff)]);
  }
  setWindow(note.measure, {keepSelection: true});
  select(note.id, {sound: false});
  const hit = state.rendering?.targets.get(note.id)?.[0];
  if (hit) hit.rect.scrollIntoView({block: "center", inline: "nearest"});
  else state.reviewFocus = note.id;
}

function renderAudit() {
  const issues = state.audit || [];
  const errors = issues.filter((issue) => issue.severity === "error").length;
  const audit = $("audit-button");
  const badge = $("audit-count");
  audit.title = errors ? `审查 · ${errors} 项错误` : "审查";
  audit.setAttribute("aria-label", audit.title);
  badge.hidden = !errors;
  badge.textContent = errors > 99 ? "99+" : String(errors);
  $("audit-summary").textContent = !state.audit ? "正在审查…" :
    issues.length ? `${errors} 项错误 · ${issues.length - errors} 项待核对` : "当前草稿通过检查";
  const list = $("audit-list");
  list.replaceChildren();
  renderLayoutReview();
  for (const issue of issues) {
    const indices = issue.bars.length ? issue.bars : [null];
    for (const bar of indices) {
      const part = state.session.index.parts.find((item) => item.id === issue.part);
      const scoreBar = part?.measures[bar];
      const caption = [issue.partName, scoreBar && `第 ${scoreBar.number} 小节`, issue.label].filter(Boolean).join(" · ");
      const button = Object.assign(document.createElement("button"), {type: "button", textContent: caption, title: issue.detail});
      button.toggleAttribute("data-error", issue.severity === "error");
      button.addEventListener("click", () => {
        const id = scoreBar?.notes[0]?.id ?? part?.measures[0]?.notes[0]?.id;
        if (id) locateNote(state.notes.get(id));
      });
      list.append(button);
    }
  }
}

function layoutResults() {
  return state.engraving.map((issue) => {
    const labels = {text_collision: issue.type === "lyrics" ? "歌词重叠" : "文字标记重叠",
      short_engraved_wedge: "渐强渐弱线过短", system_right_edge: "系统右侧未对齐",
      ink_outside_page: "谱面超出页边", voice_onset_mismatch: "声部起拍与 MusicXML 不一致",
      mark_overlap: "记号遮挡", slur_crossing_staff: "连音线越过相邻谱表"};
    const label = labels[issue.kind];
    const note = state.notes.get(issue.noteId);
    const number = note?.number ?? issue.measure ?? (issue.first != null ? measureNumber(issue.first) : null);
    const detail = [number != null && `第 ${number} 小节`, issue.firstText && `${issue.firstText} / ${issue.secondText}`]
      .filter(Boolean).join(" · ");
    return {label, detail, kind: "排版", keys: ["审查", "warning", "待核"],
      run() {
        if (note) locateNote(note);
        else if (issue.first != null) {
          const hit = [...(state.rendering?.measures.values() || [])].find(({note}) =>
            note.measure === issue.first && (issue.part == null || note.part === issue.part && note.staff === issue.staff));
          if (hit) hit.rect.scrollIntoView({block: "center", inline: "nearest"});
        } else if (issue.page) scrollToPage(state.rendering?.pages[issue.page - 1]);
      }};
  });
}

function renderLayoutReview() {
  const rows = layoutResults();
  $("layout-review").hidden = !rows.length;
  $("layout-list").replaceChildren(...rows.map(({label, detail, run}) => {
    const button = Object.assign(document.createElement("button"), {type: "button", textContent: [label, detail].filter(Boolean).join(" · ")});
    button.addEventListener("click", run);
    return button;
  }));
}

function renderLyricReview() {
  const list = $("lyric-review");
  if (list.hidden || !state.session || state.panel !== "original") return;
  const visibleParts = staffRows().filter(({index, staff}) =>
    !state.visibleStaves || state.visibleStaves.has(staffKey(index, staff))).map(({part}) => part);
  const part = visibleParts.find((item) => item.id === focused()?.part) || visibleParts.find((item) => item.measures
    .slice(state.start, state.start + state.count).some((bar) => bar.notes.some((note) => note.lyric))) || visibleParts[0];
  list.replaceChildren();
  if (!part) return;
  let displayed = false;
  for (const bar of part.measures.slice(state.start, state.start + state.count)) {
    const words = bar.notes.filter((note) => isVisible(state.notes.get(note.id)))
      .flatMap((note) => (note.lyrics || []).filter((lyric) => lyric.text).map((lyric) => ({note, lyric})));
    if (!words.length) continue;
    displayed = true;
    const row = document.createElement("div");
    const label = document.createElement("strong");
    label.textContent = `${bar.number}  `;
    row.append(label);
    for (const {note, lyric} of words) {
      const button = Object.assign(document.createElement("button"), {
        type: "button", textContent: lyric.text, title: `第 ${lyric.verse} 段歌词`,
      });
      button.addEventListener("click", () => locateNote(state.notes.get(note.id)));
      row.append(button);
    }
    list.append(row);
  }
  if (!displayed) list.textContent = "当前谱段没有歌词";
}

function lyricVerse() { return String(state.lyricVerse || "1"); }

function lyricForNote(note, verse = lyricVerse()) {
  return note?.lyrics?.find?.((item) => String(item.verse ?? item.number ?? 1) === verse) || null;
}

function lyricText(note, verse = lyricVerse()) {
  const lyric = lyricForNote(note, verse);
  if (!lyric) return "";
  return lyric.segments?.length > 1 ? lyric.segments.join(" / ") : lyric.text ?? "";
}

function lyricEligible(note) {
  return Boolean(note && !note.rest && !note.grace && !note.chord);
}

function lyricTrackNotes(group) {
  return (state.tracks.get(group) || []).filter(lyricEligible);
}

function lyricGroups() {
  const voices = new Map();
  const groups = [];
  for (const [group, notes] of state.tracks) {
    const first = notes.find(lyricEligible) || notes[0];
    if (!first) continue;
    const staff = `${first.partIndex}:${first.staff}`;
    if (!voices.has(staff)) voices.set(staff, new Set());
    voices.get(staff).add(first.voice);
    groups.push({group, first});
  }
  groups.sort((a, b) => a.first.partIndex - b.first.partIndex || a.first.staff - b.first.staff ||
    Number(a.first.voice) - Number(b.first.voice));
  return groups.map(({group, first}) => {
    const part = state.session.index.parts[first.partIndex];
    let label = part?.name || first.partName || first.part || group;
    if ((part?.staves || 1) > 1) label += ` · 谱表 ${first.staff}`;
    if ((voices.get(`${first.partIndex}:${first.staff}`)?.size || 1) > 1) label += ` · 声部 ${first.voice}`;
    return {group, label, first};
  });
}

function chooseLyricGroup(preferFocus = false) {
  const groups = lyricGroups();
  if (!groups.length) return null;
  const keys = new Set(groups.map(({group}) => group));
  if (!preferFocus && state.lyricGroup && keys.has(state.lyricGroup)) return state.lyricGroup;
  const focus = focused();
  if (focus?.group && keys.has(focus.group)) return focus.group;
  const end = state.start + state.count;
  const withWords = groups.find(({group}) => lyricTrackNotes(group)
    .some((note) => note.measure >= state.start && note.measure < end && lyricText(note)));
  return withWords?.group || groups[0].group;
}

function rebuildLyricVerseOptions() {
  const select = $("lyric-verse");
  if (!select.options.length) {
    for (let verse = 1; verse <= 8; verse++) select.add(new Option(`第 ${verse} 段`, String(verse)));
  }
  const value = lyricVerse();
  if (![...select.options].some((option) => option.value === value)) {
    select.add(new Option(`第 ${value} 段`, value));
  }
  select.value = value;
}

function sizeLyricInput(input, value = input.value) {
  const width = Array.from(String(value)).reduce((total, ch) =>
    total + (/[\u2e80-\u9fff\uf900-\ufaff]/.test(ch) ? 1.35 : 0.82), 0);
  input.style.width = `${Math.min(11, Math.max(2.2, width + 1.15))}em`;
}

function findLyricInput(noteId) {
  return [...$("lyric-rows").querySelectorAll(".lyric-cell-input")]
    .find((input) => input.dataset.noteId === noteId) || null;
}

function setLyricCellDisplay(cell, note) {
  const lyric = lyricForNote(note);
  cell.dataset.extend = String(Boolean(lyric?.extend));
  cell.dataset.selected = String(note.id === state.focus);
  const input = cell.querySelector(".lyric-cell-input");
  if (!input) return;
  const extension = lyric?.extend ? " · 延续" : "";
  input.title = `第 ${note.number} 小节 · 拍点 ${note.onset}${extension}`;
}

function syncLyricPanelCells({force = false} = {}) {
  if (state.panel !== "lyrics" || !state.session) return;
  for (const cell of $("lyric-rows").querySelectorAll(".lyric-cell")) {
    const note = state.notes.get(cell.dataset.noteId);
    if (!note) continue;
    const input = cell.querySelector(".lyric-cell-input");
    const lyric = lyricForNote(note);
    if (input) {
      if (force || document.activeElement !== input) {
        const value = lyricText(note);
        if (input.value !== value) input.value = value;
      }
      const placeholder = lyric?.extend ? "–" : "";
      if (input.placeholder !== placeholder) input.placeholder = placeholder;
      sizeLyricInput(input, input.value);
    }
    setLyricCellDisplay(cell, note);
  }
}

function activeLyricNote() {
  const note = focused();
  return lyricEligible(note) && note.group === state.lyricGroup ? note : null;
}

function updateLyricActiveControls() {
  if (state.panel !== "lyrics") return;
  const note = activeLyricNote();
  const lyric = note ? lyricForNote(note) : null;
  $("lyric-cell-syllabic").value = lyric?.syllabic || "single";
  $("lyric-cell-syllabic").disabled = !lyric?.text;
  $("lyric-cell-extend").value = lyric?.extendType || (lyric?.extend ? "plain" : "");
  $("lyric-cell-extend").disabled = !note;
  $("lyric-cell-clear").disabled = !lyric;
}

function lyricBatchPlan() {
  const group = state.lyricGroup;
  if (!group) return {targets: [], start: 0, available: 0};
  const all = lyricTrackNotes(group);
  const verse = lyricVerse();
  const skip = $("lyric-batch-skip").checked;
  const targets = skip ? all.filter((note) => {
    const lyric = lyricForNote(note, verse);
    return !(lyric && !lyric.text && !lyric.segments?.length && lyric.extend);
  }) : [...all];
  const focus = focused();
  let allIndex = all.findIndex((note) => note.measure >= state.start);
  if (allIndex < 0) allIndex = 0;
  if (focus?.group === group) {
    const located = all.findIndex((note) => note.measure > focus.measure ||
      (note.measure === focus.measure && quarters(note.onset) >= quarters(focus.onset) - 1e-9));
    allIndex = located < 0 ? all.length : located;
  }
  const order = new Map(all.map((note, index) => [note.id, index]));
  const start = targets.findIndex((note) => order.get(note.id) >= allIndex);
  if (start < 0) return {targets, start: targets.length, available: 0};
  return {targets, start, available: targets.length - start};
}

function updateLyricBatchStatus() {
  if (state.panel !== "lyrics") return;
  const status = $("lyric-batch-status");
  const tokens = lyricTokens($("lyric-batch-input").value);
  if (!tokens.length) {
    status.textContent = "";
    status.dataset.over = "false";
    return;
  }
  const {available} = lyricBatchPlan();
  status.dataset.over = String(tokens.length > available);
  status.textContent = `${tokens.length} 个词位 · 可用 ${available} 个音符`;
}

function renderLyricPanel({force = false} = {}) {
  if (state.panel !== "lyrics" || !state.session?.index) return;
  const rows = $("lyric-rows");
  const groups = lyricGroups();
  if (!groups.length) {
    $("lyric-track").replaceChildren();
    rows.replaceChildren(Object.assign(document.createElement("p"),
      {className: "lyric-rows-empty", textContent: "当前乐谱没有可填歌词的音符"}));
    state.lyricRendered = null;
    return;
  }
  if (!state.lyricGroup || !groups.some(({group}) => group === state.lyricGroup)) {
    state.lyricGroup = chooseLyricGroup();
  }
  const trackSelect = $("lyric-track");
  const signature = groups.map(({group, label}) => `${group}\u0000${label}`).join("\u001f");
  if (trackSelect.dataset.signature !== signature) {
    trackSelect.replaceChildren(...groups.map(({group, label}) => new Option(label, group)));
    trackSelect.dataset.signature = signature;
  }
  trackSelect.value = state.lyricGroup;
  rebuildLyricVerseOptions();
  const rendered = `${state.session.session}|${state.lyricGroup}|${lyricVerse()}|${state.start}|${state.count}`;
  if (!force && state.lyricRendered === rendered && rows.childElementCount) {
    syncLyricPanelCells();
    syncLyricPanelSelection();
    updateLyricBatchStatus();
    return;
  }
  state.lyricRendered = rendered;
  state.lyricShownFocus = null;
  const verse = lyricVerse();
  const visible = lyricTrackNotes(state.lyricGroup)
    .filter((note) => note.measure >= state.start && note.measure < state.start + state.count);
  rows.replaceChildren();
  if (!visible.length) {
    rows.append(Object.assign(document.createElement("p"),
      {className: "lyric-rows-empty", textContent: "当前页没有可填歌词的音符"}));
  } else {
    let currentMeasure = null;
    let cells = null;
    for (const note of visible) {
      if (note.measure !== currentMeasure) {
        currentMeasure = note.measure;
        const row = document.createElement("div");
        row.className = "lyric-row";
        row.dataset.measure = String(note.measure);
        const bar = Object.assign(document.createElement("span"), {
          className: "lyric-bar", textContent: note.number ?? String(note.measure + 1),
        });
        cells = document.createElement("div");
        cells.className = "lyric-cells";
        row.append(bar, cells);
        rows.append(row);
      }
      const cell = document.createElement("span");
      cell.className = "lyric-cell";
      cell.dataset.noteId = note.id;
      cell.dataset.measure = String(note.measure);
      const input = document.createElement("input");
      input.type = "text";
      input.className = "lyric-cell-input";
      input.autocomplete = "off";
      input.spellcheck = false;
      input.dataset.noteId = note.id;
      input.value = lyricText(note, verse);
      input.placeholder = lyricForNote(note, verse)?.extend ? "–" : "";
      input.setAttribute("aria-label", `第 ${note.number} 小节歌词`);
      sizeLyricInput(input);
      cell.append(input);
      setLyricCellDisplay(cell, note);
      cells.append(cell);
    }
  }
  syncLyricPanelCells();
  syncLyricPanelSelection();
  updateLyricBatchStatus();
}

function syncLyricPanelSelection() {
  if (state.panel !== "lyrics" || !state.session?.index) return;
  const focus = focused();
  if (focus?.group && state.tracks.has(focus.group) && focus.group !== state.lyricGroup) {
    state.lyricGroup = focus.group;
    renderLyricPanel({force: true});
    return;
  }
  for (const cell of $("lyric-rows").querySelectorAll(".lyric-cell")) {
    cell.dataset.selected = String(cell.dataset.noteId === state.focus);
  }
  if (focus && state.lyricShownFocus !== focus.id) {
    state.lyricShownFocus = focus.id;
    const input = findLyricInput(focus.id);
    if (input) input.scrollIntoView({block: "nearest"});
  }
  updateLyricActiveControls();
  const tokens = lyricTokens($("lyric-batch-input").value);
  if (tokens.length) updateLyricBatchStatus();
}

function focusLyricInput(noteId, {selectText = true} = {}) {
  const input = findLyricInput(noteId);
  if (!input) {
    state.lyricFocusAfterRender = noteId;
    return false;
  }
  input.focus({preventScroll: true});
  if (selectText) input.select();
  input.scrollIntoView({block: "nearest"});
  return true;
}

function moveLyricFocus(noteId, step) {
  if (!state.lyricGroup) return;
  const notes = lyricTrackNotes(state.lyricGroup);
  const index = notes.findIndex((note) => note.id === noteId);
  if (index < 0) return;
  const next = notes[index + step];
  if (!next) return;
  if (!focusLyricInput(next.id)) {
    state.lyricFocusAfterRender = next.id;
    select(next.id, {sound: false});
  }
}

function onLyricCellFocus(input) {
  const note = state.notes.get(input.dataset.noteId);
  if (!note) return;
  if (state.focus !== note.id || state.selection.size !== 1) select(note.id, {sound: false});
  updateLyricActiveControls();
}

async function commitLyricCell(input) {
  const note = state.notes.get(input.dataset.noteId);
  if (!note) return {ok: false};
  const verse = lyricVerse();
  const existing = lyricForNote(note, verse);
  let value = input.value.trim();
  const trailingHyphen = /-$/.test(value);
  if (trailingHyphen) value = value.replace(/-+$/, "").trim();
  let segments = null;
  if (value.includes(" / ")) {
    segments = value.split(" / ").map((part) => part.trim());
    if (segments.length < 2 || segments.some((part) => !part)) {
      input.value = lyricText(note, verse);
      sizeLyricInput(input);
      notify("同音分字需要至少两段非空歌词", "error");
      return {ok: false};
    }
  }
  if (!value) {
    input.value = "";
    sizeLyricInput(input);
    if (!existing) return {ok: true};
    try {
      await apply({type: "lyric", id: note.id, verse, text: "", extend: false});
    } catch (error) {
      input.value = lyricText(state.notes.get(note.id) || note, verse);
      sizeLyricInput(input);
      notify(error.message, "error");
      return {ok: false};
    }
    syncLyricPanelCells();
    updateLyricActiveControls();
    updateLyricBatchStatus();
    return {ok: true};
  }
  const notes = lyricTrackNotes(state.lyricGroup);
  const index = notes.findIndex((item) => item.id === note.id);
  const previous = index > 0 ? lyricForNote(notes[index - 1], verse) : null;
  const incoming = !existing?.text && ["begin", "middle"].includes(previous?.syllabic);
  const syllabic = trailingHyphen ? (incoming ? "middle" : "begin")
    : incoming ? "end" : existing?.syllabic || "single";
  input.value = value;
  sizeLyricInput(input);
  const sameSegments = !segments || (existing?.segments?.length === segments.length &&
    existing.segments.every((part, position) => part === segments[position]));
  if (existing && lyricText(note, verse) === value && sameSegments &&
      (existing.syllabic || "single") === syllabic) {
    updateLyricActiveControls();
    updateLyricBatchStatus();
    return {ok: true};
  }
  const command = {type: "lyric", id: note.id, verse, text: value, syllabic};
  if (segments) command.elision = segments;
  try {
    await apply(command);
  } catch (error) {
    input.value = lyricText(state.notes.get(note.id) || note, verse);
    sizeLyricInput(input);
    notify(error.message, "error");
    return {ok: false};
  }
  syncLyricPanelCells();
  updateLyricActiveControls();
  updateLyricBatchStatus();
  return {ok: true};
}

function handleLyricCellKeydown(event, input) {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Escape") {
    event.preventDefault();
    input.value = lyricText(state.notes.get(input.dataset.noteId), lyricVerse());
    sizeLyricInput(input);
    input.blur();
    $("viewport").focus({preventScroll: true});
    return;
  }
  if (event.key !== "Enter" || event.altKey || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  const id = input.dataset.noteId;
  const step = event.shiftKey ? -1 : 1;
  queue(async () => {
    const result = await commitLyricCell(input);
    if (result.ok) moveLyricFocus(id, step);
  });
}

async function setActiveLyricField(field, value) {
  const note = activeLyricNote();
  if (!note) {
    updateLyricActiveControls();
    throw new Error("未选中音符");
  }
  const existing = lyricForNote(note);
  if (!existing && field === "syllabic") {
    updateLyricActiveControls();
    throw new Error("歌词为空");
  }
  const command = {type: "lyric", id: note.id, verse: lyricVerse(), text: existing ? lyricText(note) : ""};
  if (existing?.segments?.length > 1) command.elision = existing.segments;
  if (existing?.syllabic) command.syllabic = existing.syllabic;
  if (field === "syllabic") command.syllabic = value;
  else command.extend = value === "" ? false : value === "plain" ? true : value;
  await apply(command);
  const input = findLyricInput(note.id);
  if (input && document.activeElement === input) {
    input.value = lyricText(state.notes.get(note.id) || note);
    sizeLyricInput(input);
  }
  syncLyricPanelCells();
  updateLyricActiveControls();
  updateLyricBatchStatus();
}

async function clearActiveLyric() {
  const note = activeLyricNote();
  if (!note || !lyricForNote(note)) return;
  await apply({type: "lyric", id: note.id, verse: lyricVerse(), text: "", extend: false});
  const input = findLyricInput(note.id);
  if (input) {
    input.value = "";
    input.placeholder = "";
    sizeLyricInput(input);
  }
  syncLyricPanelCells();
  updateLyricActiveControls();
  updateLyricBatchStatus();
}

function lyricTokens(raw) {
  const cjk = /[\u3400-\u9fff\uf900-\ufaff]/u;
  const close = /[，。！？；：、,.!?;:）”’】》〉…]/u;
  const open = /[（“‘【《〈]/u;
  const out = [];
  for (const line of String(raw).replace(/\r/g, "").split(/\n+/)) {
    for (const chunk of line.trim().split(/\s+/).filter(Boolean)) {
      let latin = [];
      let prefix = "";
      const emitLatin = () => {
        if (!latin.length) return;
        const word = latin.join("");
        latin = [];
        const pieces = word.split("-").filter(Boolean);
        pieces.forEach((piece, index) => {
          const syllabic = pieces.length === 1 ? "single"
            : index === 0 ? "begin" : index === pieces.length - 1 ? "end" : "middle";
          out.push({text: (index === 0 ? prefix : "") + piece, syllabic});
          if (index === 0) prefix = "";
        });
        if (prefix) {
          if (out.length) out[out.length - 1].text += prefix;
          prefix = "";
        }
      };
      for (const ch of chunk) {
        if (cjk.test(ch)) {
          emitLatin();
          out.push({text: prefix + ch, syllabic: "single"});
          prefix = "";
        } else if (close.test(ch)) {
          if (latin.length) latin.push(ch);
          else if (out.length) out[out.length - 1].text += ch;
          else prefix += ch;
        } else if (open.test(ch)) {
          emitLatin();
          prefix += ch;
        } else {
          latin.push(ch);
        }
      }
      emitLatin();
      if (prefix) {
        if (out.length) out[out.length - 1].text += prefix;
        else out.push({text: prefix, syllabic: "single"});
      }
    }
  }
  return out;
}

async function fillLyricBatch() {
  const tokens = lyricTokens($("lyric-batch-input").value);
  if (!tokens.length) throw new Error("歌词为空");
  if (tokens.length > 512) throw new Error("一次最多填入 512 个词位");
  const plan = lyricBatchPlan();
  if (!plan.available) throw new Error("当前声部后面没有可填歌词的音符");
  if (tokens.length > plan.available) {
    throw new Error(`后面只有 ${plan.available} 个可填音符，无法填入 ${tokens.length} 个词位`);
  }
  const verse = lyricVerse();
  const targets = plan.targets.slice(plan.start, plan.start + tokens.length);
  const commands = tokens.map((token, index) => {
    const note = targets[index];
    const existing = lyricForNote(note, verse);
    const command = {type: "lyric", id: note.id, verse, text: token.text, syllabic: token.syllabic};
    if (existing && !existing.text && !existing.segments?.length && existing.extend) command.extend = false;
    return command;
  });
  await apply({type: "batch", commands});
  select(targets[0].id, {sound: false});
  $("lyric-batch-input").value = "";
  syncLyricPanelCells({force: true});
  updateLyricActiveControls();
  updateLyricBatchStatus();
  notify(`已填入 ${tokens.length} 个词位`);
}

function openLyricsPanel() {
  if (!state.session) return;
  state.lyricGroup = chooseLyricGroup(true);
  openPanel("lyrics");
  const notes = lyricTrackNotes(state.lyricGroup);
  const target = focused();
  const visible = notes.find((note) => note.measure >= state.start && note.measure < state.start + state.count) || notes[0];
  const chosen = target && lyricEligible(target) && target.group === state.lyricGroup && findLyricInput(target.id)
    ? target : visible;
  if (chosen && chosen.id !== state.focus) select(chosen.id, {sound: false});
  if (chosen && !focusLyricInput(chosen.id)) {
    if (!findLyricInput(chosen.id)) state.lyricFocusAfterRender = chosen.id;
  } else if (!chosen) {
    $("lyric-track").focus({preventScroll: true});
  }
}

async function showInstruments() {
  const catalog = await api("/api/instruments");
  const rows = $("instrument-rows");
  rows.replaceChildren();
  for (const {part, staff, label: name} of staffRows()) {
    const label = document.createElement("label");
    const select = document.createElement("select");
    label.append(name, select);
    select.dataset.part = part.id;
    if (part.staves > 1) select.dataset.staff = staff;
    select.add(new Option("自动识别", ""));
    select.add(new Option("人声", "voice"));
    for (const [patch, label] of Object.entries(catalog.voices)) select.add(new Option(label, patch));
    for (const [number, name] of Object.entries(catalog.programs)) select.add(new Option(name, number));
    select.value = (part.staves > 1 ? part.staffProgramOverrides?.[staff] : part.programOverride) ?? "";
    select.dataset.original = select.value;
    rows.append(label);
  }
  $("instrument-status").hidden = catalog.ready;
  $("instruments-dialog").showModal();
}

function setEntry(on) {
  clearEntryGhost();
  state.entry = on;
  $("notation").toggleAttribute("data-entry", on);
  state.entryPitch = null;
  state.chordAnchor = null;
  state.span = null;
  if (!on) {
    state.accidental = null;
    state.entryMarks.clear();
  }
  if (on && !state.focus) move(1);
  refreshControls();
}

function clamp(value, low, high) {
  return Math.min(high, Math.max(low, value));
}

function keypadParent() {
  return $("keypad")?.offsetParent || document.querySelector(".editor-zone");
}

function keypadPropertyTabs(note) {
  const tabs = new Set();
  if (!note) return tabs;
  tabs.add("common");
  const durationIndex = durationTypes.indexOf(note.type);
  if (note.grace || note.cue || note.dots > 1 || durationIndex === 1 || durationIndex >= 8) tabs.add("more");
  const noteMarks = note.marks || [];
  if (noteMarks.includes("tremolo")) tabs.add("beams");
  if (noteMarks.some((mark) => entryNoteMarks.has(mark))) tabs.add("marks");
  if (noteMarks.some((mark) => jazzMarkSet.has(mark))) tabs.add("jazz");
  if (noteDirections(note).some((item) => item.type === "dynamics" || textMarks.has(item.label.trim()))) {
    tabs.add("dynamics");
  }
  if (Math.abs(accidentalValues[note.accidental] ?? 0) >= 2 || note.accidentalCautionary || note.accidentalParentheses) {
    tabs.add("accidentals");
  }
  return tabs;
}

function entryPropertyTabs() {
  const tabs = new Set(["common"]);
  for (const key of state.entryMarks) {
    if (key.startsWith("dynamic:") || key.startsWith("text:")) {
      tabs.add("dynamics");
      continue;
    }
    if (key.startsWith("tremolo:")) {
      tabs.add("beams");
      continue;
    }
    if (entryNoteMarks.has(key)) tabs.add("marks");
    if (jazzMarkSet.has(key)) tabs.add("jazz");
  }
  return tabs;
}

function keypadNumpadButton(code) {
  if (!code) return null;
  return $("keypad")?.querySelector(
    `[data-keypad-panel="${keypadLayout}"] button[data-keypad-key="${code}"]`) || null;
}

function renderKeypadLayout() {
  const keypad = $("keypad");
  if (!keypad) return;
  const tabs = state.entry ? entryPropertyTabs() : keypadPropertyTabs(focused());
  for (const tab of keypad.querySelectorAll("[data-keypad-tab]")) {
    const selected = tab.dataset.keypadTab === keypadLayout;
    tab.setAttribute("aria-selected", String(selected));
    tab.classList.toggle("has-property", !selected && tabs.has(tab.dataset.keypadTab));
  }
  for (const panel of keypad.querySelectorAll("[data-keypad-panel]")) {
    panel.hidden = panel.dataset.keypadPanel !== keypadLayout;
  }
  keypad.dataset.layout = keypadLayout;
}

function applyKeypadGeometry() {
  const keypad = $("keypad");
  if (!keypad || keypad.hidden) return;
  const parent = keypadParent();
  if (!parent) return;
  const bounds = parent.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const maxWidth = Math.max(236, bounds.width - 16);
  const maxHeight = Math.max(180, bounds.height - 16);
  const geometry = keypadGeometry;
  if (geometry && Number.isFinite(Number(geometry.width))) {
    keypad.style.width = `${clamp(Number(geometry.width), Math.min(236, maxWidth), maxWidth)}px`;
  } else {
    keypad.style.removeProperty("width");
  }
  if (geometry && Number.isFinite(Number(geometry.height))) {
    keypad.style.height = `${clamp(Number(geometry.height), Math.min(266, maxHeight), maxHeight)}px`;
    keypad.style.maxHeight = "none";
    keypad.dataset.keypadResized = "1";
  } else {
    keypad.style.removeProperty("height");
    keypad.style.removeProperty("max-height");
    delete keypad.dataset.keypadResized;
  }
  if (geometry && Number.isFinite(Number(geometry.left)) && Number.isFinite(Number(geometry.top))) {
    const width = keypad.offsetWidth || 254;
    const height = keypad.offsetHeight || 286;
    keypad.style.left = `${clamp(Number(geometry.left), 8, Math.max(8, bounds.width - width - 8))}px`;
    keypad.style.top = `${clamp(Number(geometry.top), 8, Math.max(8, bounds.height - height - 8))}px`;
    keypad.style.right = "auto";
    keypad.style.bottom = "auto";
  } else {
    for (const property of ["left", "top", "right", "bottom"]) keypad.style.removeProperty(property);
  }
}

function clampKeypadToParent() {
  const keypad = $("keypad");
  if (!keypad || keypad.hidden) return;
  const parent = keypadParent();
  if (!parent) return;
  const bounds = parent.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const maxWidth = Math.max(236, bounds.width - 16);
  const maxHeight = Math.max(180, bounds.height - 16);
  const rect = keypad.getBoundingClientRect();
  if (rect.width > maxWidth) keypad.style.width = `${maxWidth}px`;
  if ((keypad.dataset.keypadResized || keypad.style.height) && rect.height > maxHeight) {
    keypad.style.height = `${maxHeight}px`;
    keypad.style.maxHeight = "none";
  }
  if (keypad.style.left || keypad.style.top || keypad.style.width || keypad.dataset.keypadResized) {
    const width = keypad.offsetWidth || rect.width;
    const height = keypad.offsetHeight || rect.height;
    const left = clamp(rect.left - bounds.left, 8, Math.max(8, bounds.width - width - 8));
    const top = clamp(rect.top - bounds.top, 8, Math.max(8, bounds.height - height - 8));
    keypad.style.left = `${left}px`;
    keypad.style.top = `${top}px`;
    keypad.style.right = "auto";
    keypad.style.bottom = "auto";
  }
}

function installKeypadGeometry() {
  const keypad = $("keypad");
  const header = $("keypad-header");
  const handle = $("keypad-resize");
  if (!keypad || !header || !handle) return;
  let drag = null;
  header.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest("button")) return;
    const parent = keypadParent();
    if (!parent) return;
    const rect = keypad.getBoundingClientRect();
    const bounds = parent.getBoundingClientRect();
    drag = {mode: "move", startX: event.clientX, startY: event.clientY,
      left: rect.left - bounds.left, top: rect.top - bounds.top, width: rect.width, height: rect.height};
    keypad.classList.add("is-dragging");
    header.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  });
  handle.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    const rect = keypad.getBoundingClientRect();
    drag = {mode: "resize", startX: event.clientX, startY: event.clientY, width: rect.width, height: rect.height};
    keypad.classList.add("is-resizing");
    handle.setPointerCapture?.(event.pointerId);
    event.preventDefault();
    event.stopPropagation();
  });
  keypad.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const parent = keypadParent();
    if (!parent) return;
    const bounds = parent.getBoundingClientRect();
    if (drag.mode === "move") {
      const left = clamp(drag.left + event.clientX - drag.startX, 8,
        Math.max(8, bounds.width - drag.width - 8));
      const top = clamp(drag.top + event.clientY - drag.startY, 8,
        Math.max(8, bounds.height - drag.height - 8));
      keypad.style.width = `${drag.width}px`;
      keypad.style.left = `${left}px`;
      keypad.style.top = `${top}px`;
      keypad.style.right = "auto";
      keypad.style.bottom = "auto";
    } else {
      const maxWidth = Math.max(236, bounds.width - 16);
      const top = keypad.getBoundingClientRect().top - bounds.top;
      const maxHeight = Math.max(180, bounds.height - top - 8);
      const width = clamp(drag.width + event.clientX - drag.startX, Math.min(236, maxWidth), maxWidth);
      const height = clamp(drag.height + event.clientY - drag.startY, Math.min(266, maxHeight), maxHeight);
      keypad.style.width = `${width}px`;
      keypad.style.height = `${height}px`;
      keypad.style.maxHeight = "none";
      keypad.dataset.keypadResized = "1";
    }
  });
  const finish = () => {
    if (!drag) return;
    const mode = drag.mode;
    drag = null;
    keypad.classList.remove("is-dragging", "is-resizing");
    const parent = keypadParent();
    if (!parent) return;
    const bounds = parent.getBoundingClientRect();
    const rect = keypad.getBoundingClientRect();
    keypadGeometry = {
      left: Math.round(rect.left - bounds.left), top: Math.round(rect.top - bounds.top),
      width: Math.round(rect.width),
    };
    if (mode === "resize" || keypad.dataset.keypadResized) keypadGeometry.height = Math.round(rect.height);
    saveKeypadPrefs({geometry: keypadGeometry});
  };
  keypad.addEventListener("pointerup", finish);
  keypad.addEventListener("pointercancel", finish);
}

function showKeypadTab(name, {open = true} = {}) {
  if (!keypadLayouts.includes(name)) return;
  keypadLayout = name;
  saveKeypadPrefs({layout: name});
  renderKeypadLayout();
  if (open) toggleKeypad(true);
}

function syncKeypadChrome() {
  const keypad = $("keypad");
  const fab = $("keypad-fab");
  if (!keypad || !fab) return;
  const visible = !keypad.hidden && Boolean(state.session);
  $("keypad-button").setAttribute("aria-pressed", String(visible));
  fab.hidden = visible || !state.session;
}

function toggleKeypad(show = $("keypad").hidden) {
  const keypad = $("keypad");
  show = Boolean(show);
  if (show && !state.session) return;
  keypad.hidden = !show;
  keypadOpen = show;
  saveKeypadPrefs({open: show});
  if (show) {
    renderKeypadLayout();
    applyKeypadGeometry();
  }
  syncKeypadChrome();
  if (show) $("viewport").focus({preventScroll: true});
  else if (keypad.contains(document.activeElement)) $("viewport").focus({preventScroll: true});
}

function entryMarkCommand() {
  const articulations = [];
  const marks = [];
  let dynamic = null;
  let text = null;
  for (const key of state.entryMarks) {
    if (key.startsWith("dynamic:")) dynamic = key.slice(8);
    else if (key.startsWith("text:")) text = key.slice(5);
    else if (key.startsWith("tremolo:")) marks.push({mark: "tremolo", strokes: Number(key.split(":")[1])});
    else if (entryArticulations.has(key)) articulations.push(key);
    else if (entryNoteMarks.has(key)) marks.push({mark: key});
  }
  return {articulations, marks, ...(dynamic ? {dynamic} : {}), ...(text ? {text} : {})};
}

function noteDirections(note) {
  if (!note?.directions?.length) return [];
  return note.directions.filter((item) =>
    String(item.staff ?? "1") === String(note.staff) &&
    (!item.voice || String(item.voice) === String(note.voice)) &&
    Math.abs(quarters(item.at) - quarters(note.onset)) < 1e-8);
}

async function keypadArticulation(mark, attrs = {}) {
  if (state.entry) {
    if (!entryNoteMarks.has(mark)) throw new Error("暂不支持在录入模式预置该记号");
    const key = entryMarkKey(mark, attrs);
    if (state.entryMarks.has(key)) {
      state.entryMarks.delete(key);
    } else {
      if (entryArticulations.has(mark) &&
          [...state.entryMarks].filter((item) => entryArticulations.has(item)).length >= 4) {
        throw new Error("录入模式最多预置 4 个发音记号");
      }
      if (mark === "tremolo") {
        for (const existing of [...state.entryMarks]) {
          if (existing.startsWith("tremolo:")) state.entryMarks.delete(existing);
        }
      }
      state.entryMarks.add(key);
    }
    refreshControls();
    return;
  }
  const strokes = mark === "tremolo" && attrs.strokes ? Number(attrs.strokes) : null;
  const hasMark = (note) => note.marks.includes(mark) &&
    (strokes == null || note.tremoloStrokes === strokes);
  const targets = new Map();
  for (const note of orderedSelection()) {
    if (!note.step && mark !== "fermata") continue;
    const target = note.grace ? note : atSlot(rhythmicSlot(note)) || note;
    targets.set(target.id, target);
  }
  if (!targets.size) throw new Error("未选中音符");
  const remove = [...targets.values()].every(hasMark);
  const commands = [...targets.values()].filter((note) => remove || !hasMark(note))
    .map((note) => ({type: "mark", id: note.id, mark, ...attrs, remove}));
  return apply(commands.length === 1 ? commands[0] : {type: "batch", commands});
}

function keypadTie() {
  const selected = orderedSelection();
  if (!state.entry && selected.length === 2) {
    return apply({type: "span", id: selected[0].id, end: selected[1].id, mark: "tie"});
  }
  const note = state.entry && state.chordAnchor ? chordTarget() : requireNote();
  const bars = state.session.index.parts[note.partIndex].measures;
  const position = (item) => quarters(bars[item.measure].start) + quarters(item.onset);
  const expected = position(note) + quarters(note.duration);
  const next = note.step && state.tracks.get(note.group)?.find((item) =>
    item.step === note.step && item.alter === note.alter && item.octave === note.octave && !item.grace &&
      Math.abs(position(item) - expected) < 1e-8);
  if (!next) throw new Error("下一音需同音且紧邻");
  return apply({type: "span", id: note.id, end: next.id, mark: "tie"});
}

async function rebeamSelection(fill) {
  const ids = orderedSelection().map((note) => note.id);
  if (!state.passage && !ids.length) throw new Error("未选中音符或小节");
  const version = state.session.version;
  await apply({type: "rebeam", mode: fill ? "fill" : "reset", ...(state.passage ? {range: passageRange()} : {ids})});
  if (fill) notify(state.session.version === version ? "无可补符梁" : "已补齐选区符梁");
}

function rhythmicSlot(note) {
  return {group: note.group, measure: note.measure, onset: note.onset};
}

function atSlot(slot, match = (item) => !item.grace && !item.chord) {
  if (!slot) return null;
  return state.tracks.get(slot.group)?.find((item) =>
    item.measure === slot.measure && quarters(item.onset) === quarters(slot.onset) && match(item));
}

function chordTarget() {
  const anchor = atSlot(state.chordAnchor);
  return state.entry && anchor?.step ? anchor : requireNote();
}

function writtenMidi({step, alter, octave}) {
  return (octave + 1) * 12 + semitones[letters.indexOf(step)] + alter;
}

function slotChord(slot) {
  if (!slot) return [];
  return (state.tracks.get(slot.group) || []).filter((item) => !item.rest && !item.grace && item.step &&
    item.measure === slot.measure && quarters(item.onset) === quarters(slot.onset))
    .map(({step, alter, octave}) => ({step, alter, octave}))
    .sort((a, b) => writtenMidi(a) - writtenMidi(b));
}

async function addChordTone(pitch, note = chordTarget()) {
  if (!note.step || note.grace) throw new Error("未选中和弦音");
  const caret = focused();
  const slot = rhythmicSlot(note);
  await mutate("apply", {command: {type: "insert", id: note.id, ...pitch, chord: true,
    ...(state.accidental != null ? {explicit: true} : {})}});
  state.accidental = null;
  if (caret) {
    const same = atSlot(rhythmicSlot(caret), (item) => item.step === caret.step && item.octave === caret.octave &&
      item.alter === caret.alter && item.chord === caret.chord && item.grace === caret.grace);
    if (same) select(same.id, {sound: false});
  }
  if (state.entry) state.chordAnchor = slot;
  const chord = slotChord(slot);
  if (chord.length) state.repeatChord = chord;
  audition(null, state.notes.get(note.id) || note);
  refreshControls();
}

function addChordInterval(interval, below) {
  const note = chordTarget();
  if (!note.step) throw new Error("未选中和弦音");
  const degree = note.octave * 7 + letters.indexOf(note.step) + (below ? -1 : 1) * (interval - 1);
  const octave = Math.floor(degree / 7);
  if (octave < 0 || octave > 9) throw new Error("音高超出范围");
  const step = letters[degree - octave * 7];
  const alter = state.accidental ?? note.keyAlterations?.[step] ??
    defaultAccidental(note.fifths ?? note.keyFifths, step);
  return addChordTone({step, alter, octave}, note);
}

function addChordLetter(step) {
  const note = chordTarget();
  if (!note.step) throw new Error("未选中和弦音");
  const octave = note.octave + Number(letters.indexOf(step) < letters.indexOf(note.step));
  if (octave > 9) throw new Error("音高超出范围");
  const alter = state.accidental ?? note.keyAlterations?.[step] ??
    defaultAccidental(note.fifths ?? note.keyFifths, step);
  return addChordTone({step, alter, octave}, note);
}

async function enterPitch(pitch, {add = false} = {}) {
  const note = requireNote();
  if (add) return addChordTone(pitch, note);
  if (!state.entry) {
    await apply({type: "pitch", id: note.id, ...pitch}, {sound: true});
    return;
  }
  const slot = rhythmicSlot(note);
  const explicit = state.accidental != null;
  await apply({
    type: "insert", id: note.id, ...pitch,
    ...(explicit ? {explicit: true} : {}),
    duration: currentDuration(), overwrite: true, ...entryMarkCommand(),
  }, {advance: true, sound: true});
  state.accidental = null;
  state.entryPitch = writtenMidi(pitch);
  state.chordAnchor = slot;
  const chord = slotChord(slot);
  if (chord.length) state.repeatChord = chord;
  refreshControls();
}

async function repeatChord() {
  if (!state.entry || !state.repeatChord?.length) throw new Error("没有可重复的音符");
  const pitches = state.repeatChord.map((pitch) => ({...pitch}));
  if (state.accidental != null) pitches[pitches.length - 1].alter = state.accidental;
  const [first, ...rest] = pitches;
  await enterPitch(first);
  for (const pitch of rest) await addChordTone(pitch);
}

async function chooseDuration(index, dots = state.entry ? state.dots : focused()?.dots ?? state.dots) {
  state.duration = index;
  state.dots = dots;
  refreshControls();
  if (focused() && !state.entry) await apply({type: "rhythm", id: focused().id, duration: currentDuration()});
}

async function setAccidental(alter) {
  if (state.entry) state.accidental = state.accidental === alter ? null : alter;
  refreshControls();
  const note = focused();
  if (state.entry || !note?.step) return;
  const current = accidentalValues[note.accidental];
  await apply(current === alter ? {type: "clear-accidental", id: note.id}
    : {type: "accidental", id: note.id, step: note.step, alter, octave: note.octave}, {sound: true});
}

async function movePitch(delta) {
  const notes = orderedSelection().filter((note) => note.step);
  if (!notes.length) throw new Error("未选中带音高音符");
  await apply(notes.length === 1 ? {type: "pitch", id: notes[0].id, delta}
    : {type: "transpose", ids: notes.map((note) => note.id), delta}, {sound: true});
}

async function setRest() {
  const note = requireNote();
  const duration = state.entry ? currentDuration() : null;
  await apply({type: "rest", id: note.id, wholeChord: true, ...(duration ? {duration} : {})}, {advance: state.entry});
}

function toggleDot() {
  const note = focused();
  if (!state.entry && note?.type) {
    const index = durationTypes.indexOf(note.type);
    if (index <= 0) throw new Error("该时值不可用小键盘加附点");
    return chooseDuration(index, note.dots ? 0 : 1);
  }
  return chooseDuration(state.duration, state.dots ? 0 : 1);
}

async function setDots(count) {
  const dots = clamp(Math.round(Number(count) || 0), 0, 3);
  const note = focused();
  if (!state.entry && note?.type) {
    const index = durationTypes.indexOf(note.type);
    if (index <= 0) throw new Error("该时值不可用小键盘加附点");
    return chooseDuration(index, dots);
  }
  return chooseDuration(state.duration, dots);
}

async function respellSelection() {
  const notes = (state.passage ? [requireNote()] : orderedSelection()).filter((note) => note.step).slice(0, 512);
  if (!notes.length) throw new Error("未选中带音高音符");
  const commands = notes.map((note) => ({type: "respell", id: note.id}));
  await apply(commands.length === 1 ? commands[0] : {type: "batch", commands}, {sound: true});
}

async function toggleStem() {
  const note = requireNote();
  if (!note.step) throw new Error("未选中音符");
  await apply({type: "stem", id: note.id});
}

async function toggleAccidentalStyle(style) {
  const note = requireNote();
  if (!note.step) throw new Error("未选中带音高音符");
  const pressed = style === "cautionary" ? note.accidentalCautionary : note.accidentalParentheses;
  await apply({type: "accidental-style", id: note.id, style, value: pressed ? "no" : "yes"}, {sound: true});
}

async function clearFocusedAccidental() {
  const note = requireNote();
  if (!note.step) throw new Error("未选中带音高音符");
  await apply({type: "clear-accidental", id: note.id}, {sound: true});
}

function moveMeasure(direction) {
  const note = focused() || [...state.notes.values()].find((item) =>
    item.measure >= state.start && item.measure < state.start + state.count && isVisible(item));
  if (!note) return;
  const target = note.measure + direction;
  if (target < 0 || target >= maxMeasure()) return;
  const row = state.tracks.get(note.group) || [];
  const destination = row.find((item) => item.measure === target && !item.grace) ||
    row.find((item) => item.measure === target);
  if (destination) select(destination.id, {sound: false});
  else setWindow(target);
}

function selectBar(id, {extend = false, system = false, x} = {}) {
  const note = state.notes.get(id);
  if (!note) return;
  const old = extend ? state.passage : null;
  const anchor = old?.anchor ?? note.measure;
  const part = old?.part ?? note.part;
  const staff = old?.staff ?? note.staff;
  const start = Math.min(anchor, note.measure);
  const end = Math.max(anchor, note.measure);
  const all = system || old?.system || false;
  const staves = all ? scoreStaves() : [[old?.staves?.[0]?.[0] ?? note.partIndex, staff]];
  const range = {anchor, start, end, part, staff, staves, system: all};
  setPassage(range);
  if (!extend && !system && Number.isFinite(x)) state.pointed = state.rendering?.noteAt(id, x) || id;
}

function scoreStaves() {
  return state.session.index.parts.flatMap((part, index) =>
    Array.from({length: part.staves}, (_, staff) => [index, staff + 1]));
}

function setPassage(range) {
  state.pointed = null;
  state.passage = range;
  state.selectedAccidental = state.activeSpan = null;
  const selected = new Set(range.staves.map(([part, staff]) => `${part}:${staff}`));
  state.selection = new Set([...state.notes.values()].filter((item) =>
    item.measure >= range.start && item.measure <= range.end && selected.has(`${item.partIndex}:${item.staff}`))
    .map((item) => item.id));
  state.focus = state.anchor = [...state.selection].sort((a, b) => {
    const left = state.notes.get(a), right = state.notes.get(b);
    return left.partIndex - right.partIndex || left.staff - right.staff || left.measure - right.measure ||
      quarters(left.onset) - quarters(right.onset);
  })[0] ?? null;
  state.playFrom = {measure: range.start, onset: 0};
  refreshControls();
}

function passageRange() {
  const {start, end, staves} = state.passage;
  return {start, end, staves};
}

async function deleteSelection(removeBars = false) {
  const note = focused();
  if (!note) return;
  if (state.selectedAccidental && !removeBars) {
    await apply({type: "clear-accidental", id: state.selectedAccidental}, {sound: true});
    state.selectedAccidental = null;
  } else if (removeBars) {
    await changeBars("delete");
  } else if (state.passage) {
    const passage = state.passage;
    await apply({type: "clear-passage", range: passageRange()});
    if (state.passage === passage) setPassage(passage);
  } else if (state.selection.size > 1) {
    await apply({type: "clear", id: note.id, ids: [...state.selection]});
  } else {
    await apply({type: "delete", id: note.id});
  }
  refreshControls();
}

async function changeBars(action, selection = orderedSelection(), passage = state.passage) {
  const note = selection[0] || requireNote();
  const first = action === "delete" ? note : requireNote();
  const last = action === "delete" ? selection.at(-1) || note : note;
  await apply({type: "measure", id: first.id, end: last.id, action});
  if (state.passage !== passage) return;
  state.passage = null;
  state.selection.clear();
  state.focus = state.anchor = null;
  refreshControls();
}

function deletePassageKey() {
  const passage = state.passage;
  if (state.pendingDelete?.passage === passage) {
    state.pendingDelete.finish(true);
    return;
  }
  state.pendingDelete?.finish(false);
  const range = passageRange();
  const selection = orderedSelection();
  if (!selection.length) return;
  const session = state.session.session;
  const pending = {passage, finish: null};
  const choice = new Promise((resolve) => {
    const timeout = setTimeout(() => pending.finish(false), 400);
    pending.finish = (remove) => {
      clearTimeout(timeout);
      state.pendingDelete = null;
      resolve(remove);
    };
  });
  state.pendingDelete = pending;
  queue(async () => {
    const remove = await choice;
    if (state.session.session !== session) return;
    if (remove) await changeBars("delete", selection, passage);
    else {
      await apply({type: "clear-passage", range});
      if (state.passage === passage) setPassage(passage);
    }
  });
}

function changeStructure(mark) {
  const note = requireNote();
  const bars = orderedSelection().map((item) => item.measure);
  const start = state.passage?.start ?? Math.min(note.measure, ...bars);
  const end = state.passage?.end ?? Math.max(note.measure, ...bars);
  return apply({type: "structure", mark, start, end});
}

async function setMark(mark, attrs = {}) {
  if (state.entry && (dynamicMarks.has(mark) || textMarks.has(mark))) {
    const prefix = dynamicMarks.has(mark) ? "dynamic:" : "text:";
    const key = `${prefix}${mark}`;
    if (state.entryMarks.has(key)) {
      state.entryMarks.delete(key);
    } else {
      for (const existing of [...state.entryMarks]) {
        if (existing.startsWith(prefix)) state.entryMarks.delete(existing);
      }
      state.entryMarks.add(key);
    }
    refreshControls();
    return;
  }
  const note = state.notes.get(state.pointed) || requireNote();
  const directions = noteDirections(note);
  if (textMarks.has(mark)) {
    if (directions.some((item) => item.type === "words" && item.label.trim() === mark)) {
      await apply({type: "mark", id: note.id, mark: "words", text: mark, oldText: mark, remove: true});
      return;
    }
    const replace = directions.find((item) => item.type === "words" && textMarks.has(item.label.trim()));
    await apply({type: "mark", id: note.id, mark: "words", text: mark,
      ...(replace ? {oldText: replace.label.trim()} : {})});
    return;
  }
  if (dynamicMarks.has(mark) &&
      directions.some((item) => item.type === "dynamics" && item.label.split(/\s+/).includes(mark))) {
    await apply({type: "mark", id: note.id, mark, remove: true});
    return;
  }
  await apply({type: "mark", id: note.id, mark, ...attrs});
}

function startSpan(mark, attrs = {}) {
  const remap = {"octave-up": "8va", "octave-down": "8vb"};
  const pointed = state.notes.get(state.pointed);
  const selection = pointed ? [pointed] : orderedSelection();
  const code = remap[mark] || mark;
  if (selection.length > 1) {
    queue(() => apply({type: "span", id: selection[0].id, end: selection.at(-1).id, mark: code, ...attrs}));
  } else {
    state.span = {mark: code, anchor: selection[0]?.id ?? focused()?.id ?? null, attrs};
    notify(state.span.anchor ? "选择记号终点" : "选择记号起点");
  }
}

function tuplet(actual, normal) {
  const selection = orderedSelection().filter((note) => !note.grace);
  if (!selection.length) throw new Error("未选中音符或休止");
  const end = selection.length > 1 ? selection.at(-1).id : undefined;
  return apply({type: "tuplet", id: selection[0].id, ...(end ? {end} : {}), actual, normal});
}

async function customTuplet() {
  if (await showDialog("tuplet-dialog") === "apply") {
    await tuplet(Number($("tuplet-actual").value), Number($("tuplet-normal").value));
  }
}

function copySelection() {
  if (state.passage) {
    state.clipboard = {song: state.session.song, revision: state.session.revision, range: passageRange()};
    $("paste-button").disabled = false;
    return;
  }
  const notes = orderedSelection();
  if (!notes.length) throw new Error("未选中音符");
  if (notes.some((note) => note.group !== notes[0].group)) throw new Error("只能复制同声部音符");
  state.clipboard = {song: state.session.song, revision: state.session.revision, first: notes[0].id, last: notes.at(-1).id};
  $("paste-button").disabled = false;
}

async function pasteSelection() {
  if (!state.clipboard) throw new Error("复制区为空");
  const note = requireNote();
  if (state.clipboard.song !== state.session.song) throw new Error("剪贴段落来自另一首曲目");
  if (state.clipboard.range) {
    const range = state.clipboard.range;
    const staves = scoreStaves();
    const origin = staves.findIndex(([part, staff]) => part === range.staves[0][0] && staff === range.staves[0][1]);
    const dest = staves.findIndex(([part, staff]) => part === note.partIndex && staff === note.staff);
    await apply({type: "paste-passage", id: note.id, range, sourceRevision: state.clipboard.revision});
    setPassage({start: note.measure, end: note.measure + range.end - range.start,
      staves: range.staves.map(([p, s]) => staves[dest - origin +
        staves.findIndex(([part, staff]) => part === p && staff === s)]).filter(Boolean)});
    return;
  }
  await apply({type: "paste", id: note.id, source: state.clipboard.first,
    sourceEnd: state.clipboard.last, sourceRevision: state.clipboard.revision});
}

async function cutSelection() {
  copySelection();
  if (state.clipboard.range) {
    const range = state.clipboard.range;
    await apply({type: "clear-passage", range});
    setPassage(range);
  } else {
    await deleteSelection();
  }
}

function openPanel(name) {
  state.panel = name;
  $("side-panel").hidden = false;
  $("side-panel").classList.toggle("ai-open", name === "ai");
  for (const panel of $("side-panel").querySelectorAll(".side-content")) {
    panel.hidden = panel.id !== `${name}-panel`;
  }
  $("original-button").setAttribute("aria-pressed", String(name === "original"));
  $("lyrics-button").setAttribute("aria-pressed", String(name === "lyrics"));
  $("audit-button").setAttribute("aria-pressed", String(name === "audit"));
  $("ai-button").setAttribute("aria-pressed", String(name === "ai"));
  if (name === "lyrics") {
    if (!state.lyricGroup || !state.tracks.has(state.lyricGroup)) state.lyricGroup = chooseLyricGroup(true);
    renderLyricPanel({force: true});
  }
  if (name === "original") { loadOriginal(); renderLyricReview(); }
  if (name === "audit") {
    renderAudit();
    if (!state.audit) scheduleAudit(0);
  }
  if (name === "jobs") renderJob();
  if (name === "ai") assistant?.onOpen();
}

function closePanel() {
  state.panel = null;
  $("side-panel").hidden = true;
  $("side-panel").classList.remove("ai-open");
  $("original-button").setAttribute("aria-pressed", "false");
  $("lyrics-button").setAttribute("aria-pressed", "false");
  $("audit-button").setAttribute("aria-pressed", "false");
  $("ai-button").setAttribute("aria-pressed", "false");
  state.lyricFocusAfterRender = null;
  assistant?.onClose();
}

function showProperties() {
  const note = requireNote();
  const measure = state.session.index.parts[note.partIndex]?.measures[note.measure];
  const clef = measure?.clefs?.[note.staff];
  const clefCode = clef ? `${clef.sign}${clef.line}${clef.octave === -1 ? "-8" : ""}` : "";
  $("beats-input").value = measure?.meter?.beats || 4;
  $("beat-type").value = String(measure?.meter?.beatType || 4);
  $("key-input").value = note.keyFifths || 0;
  $("voice-number").value = note.voice || 1;
  $("tie-detach").checked = false;
  if ([...$("clef-input").options].some((item) => item.value === clefCode)) $("clef-input").value = clefCode;
  updateSelectionDetails();
  const dialog = $("properties-dialog");
  if (!dialog.open) dialog.showModal();
}

function pdfViewerUrl(url, title = "PDF") {
  return `/pdf-viewer.html?${new URLSearchParams({src: url, title})}`;
}

function loadOriginal() {
  const song = state.songs.find((item) => item.id === state.session?.song);
  const source = song?.original;
  const title = song?.title ?? "原谱";
  const wrap = $("source-content");
  const link = $("open-original");
  $("source-title").textContent = title;
  link.hidden = !source?.url;
  if (source?.url) link.href = source.kind === "pdf" ? pdfViewerUrl(source.url, title) : source.url;
  if (wrap.dataset.url === (source?.url ?? "") && wrap.children.length) return;
  wrap.dataset.url = source?.url ?? "";
  if (source?.kind === "pdf") {
    const frame = document.createElement("iframe");
    frame.src = pdfViewerUrl(source.url, title);
    frame.title = `${title}原谱 PDF`;
    wrap.replaceChildren(frame);
  } else if (source?.kind === "png") {
    const image = new Image();
    image.src = source.url;
    image.alt = `${title}原谱`;
    wrap.replaceChildren(image);
  } else {
    const paragraph = document.createElement("p");
    const fileName = source?.kind === "midi" ? "MIDI" : source?.kind === "sib" ? "Sibelius 工程文件（.sib）" : "";
    paragraph.textContent = fileName ? `这首曲目的原件为 ${fileName}。` : "未找到此曲目的原谱文件。";
    wrap.replaceChildren(paragraph);
    link.textContent = fileName ? "下载原件" : "新标签页";
  }
  if (source?.kind === "pdf" || source?.kind === "png") link.textContent = "新标签页";
}

function showDialog(id) {
  return new Promise((resolve) => {
    const dialog = $(id);
    dialog.returnValue = "";
    dialog.addEventListener("close", () => resolve(dialog.returnValue), {once: true});
    dialog.showModal();
  });
}

function quickEdit(kind, mark = null) {
  const session = state.session;
  if (!session) return;
  const selected = state.notes.get(mark?.anchorId || state.pointed) || focused() ||
    [...state.notes.values()].find((item) => item.measure === state.start && isVisible(item));
  if (kind !== "metadata" && !selected) { notify("未选中编辑小节", "error"); return; }
  const first = kind === "time" && !mark ? state.passage?.start ?? selected?.measure : selected?.measure;
  const last = kind === "time" && !mark ? state.passage?.end ?? first : first;
  const part = session.index.parts[selected?.partIndex];
  const bar = part?.measures[first];
  const anchor = kind === "time" ? state.notes.get(bar?.notes.find((item) => item.staff === selected.staff)?.id) || selected : selected;
  const at = mark?.at ?? selected?.onset ?? "0";
  const labels = {metadata: "标题", clef: "谱号", tempo: "速度", time: "拍号"};
  const scope = last === first ? `第 ${measureNumber(first)} 小节` : `选区内 ${last - first + 1} 个小节`;
  $("quick-edit-title").textContent = kind === "metadata" ? labels[kind] :
    `${labels[kind]} · ${kind === "time" ? scope : `第 ${selected.number} 小节 · ${asBeatLabel(at)}`}`;
  for (const fields of document.querySelectorAll("[data-quick-fields]")) {
    fields.hidden = fields.dataset.quickFields !== kind;
    for (const field of fields.querySelectorAll("input, select, textarea")) field.disabled = fields.hidden;
  }
  const header = session.index.header || {};
  if (kind === "metadata") {
    $("quick-work-title").value = header.title || $("score-title").textContent;
    $("quick-subtitle").value = header.subtitle || "";
    $("quick-composer").value = header.composer || "";
    $("quick-credits").value = (header.credits || []).join("\n");
    $("quick-opening").value = header.openingWords || "";
  } else if (kind === "clef") {
    const clef = bar?.clefEvents?.findLast((item) => item.staff === selected.staff && quarters(item.at) <= quarters(at)) ||
      bar?.clefs?.[selected.staff] || {sign: "G", line: 2, octave: 0};
    const select = $("quick-clef");
    select.querySelector("[data-current]")?.remove();
    const value = `${clef.sign}:${clef.line}:${clef.octave}`;
    if (![...select.options].some((option) => option.value === value)) {
      const current = new Option(`当前谱号 (${clef.sign}${clef.line})`, value);
      current.dataset.current = "";
      select.add(current);
    }
    select.value = value;
  } else if (kind === "tempo") {
    const tempo = session.index.tempos?.find((item) => item.measure === selected.measure &&
      item.at === at) || session.index.tempos?.findLast((item) => item.measure < selected.measure ||
      item.measure === selected.measure && quarters(item.at) <= quarters(at));
    const source = mark?.perMinute ? mark : tempo;
    const units = [...$("quick-tempo-unit").options].map((option) => option.value);
    const unit = source?.beatUnit || source?.unit || "quarter";
    $("quick-tempo-unit").value = units.includes(unit) ? unit : "quarter";
    $("quick-tempo-dot").checked = Number(source?.dots ?? (source?.dotted ? 1 : 0)) > 0;
    const printed = String(source?.perMinute ?? "").match(/\d+(?:\.\d+)?/)?.[0];
    $("quick-bpm").value = printed !== undefined ? Number(printed)
      : Math.round(Number(mark?.bpm ?? tempo?.bpm ?? 90));
  } else {
    $("quick-beats").value = bar?.meter?.beats || 4;
    $("quick-beat-type").value = bar?.meter?.beatType || 4;
  }
  showDialog("quick-edit-dialog").then((action) => {
    if (action !== "apply" || state.session?.session !== session.session) return;
    const [sign, line, octave] = $("quick-clef").value.split(":");
    const commands = {
      metadata: {type: "metadata", title: $("quick-work-title").value, subtitle: $("quick-subtitle").value,
        composer: $("quick-composer").value, credits: $("quick-credits").value, openingWords: $("quick-opening").value},
      clef: {type: "attribute", mark: "clef", at, sign, line: Number(line), octaveChange: Number(octave), preservePitch: true},
      tempo: {type: "mark", mark: "tempo", at, bpm: Number($("quick-bpm").value),
        beatUnit: $("quick-tempo-unit").value, dots: $("quick-tempo-dot").checked ? 1 : 0},
      time: {type: "attribute", mark: "time", beats: $("quick-beats").value, beatType: Number($("quick-beat-type").value),
        scope: "selection", endMeasure: last},
    };
    queue(() => apply({...commands[kind], ...(kind === "metadata" ? {} : {id: anchor.id})}));
  });
  $("quick-edit-dialog").querySelector(".quick-fields:not([hidden]) :is(input, select)")?.focus();
}

function asBeatLabel(at) {
  const beat = quarters(at) + 1;
  return Number.isInteger(beat) ? `第 ${beat} 拍` : `${at} 拍偏移`;
}

function editingText(event) {
  return event.isComposing || event.keyCode === 229 ||
    event.target.closest?.("input, textarea, select, [contenteditable=true], dialog[open]");
}

function pointerDown(event) {
  if (!state.editable || event.button !== 0 || state.playerState === "playing") return;
  if (event.target.closest("[data-lyric-id], .score-mark-target, .opening-expression, .opening-composer, .score-subtitle")) return;
  const grip = event.target.closest(".span-grip");
  const line = event.target.closest(".span-target");
  if (!state.entry && (grip || line)) {
    event.preventDefault();
    $("viewport").focus({preventScroll: true});
    state.passage = state.selectedAccidental = null;
    state.selection.clear();
    state.focus = state.anchor = null;
    state.activeSpan = (grip || line).dataset.spanId;
    if (grip) {
      const {span} = state.rendering.spanEdits.get(state.activeSpan);
      state.spanDrag = {span, side: grip.dataset.spanSide, pointer: event.pointerId,
        version: state.session.version, target: null, grip,
        origin: [grip.getAttribute("cx"), grip.getAttribute("cy")], x: event.clientX, y: event.clientY};
      grip.setPointerCapture(event.pointerId);
    }
    refreshControls();
    return;
  }
  const accidental = event.target.closest("[data-accidental-id]");
  if (accidental && !state.entry) {
    event.preventDefault();
    select(accidental.dataset.accidentalId, {sound: false});
    state.selectedAccidental = accidental.dataset.accidentalId;
    $("viewport").focus({preventScroll: true});
    refreshMarks();
    return;
  }
  const element = event.target.closest(".note-target");
  if (state.entry && !state.span && !event.ctrlKey && !event.metaKey) {
    const candidate = placementAt(event);
    if (candidate) {
      event.preventDefault();
      clearEntryGhost();
      $("viewport").focus({preventScroll: true});
      select(candidate.note.id, {sound: false});
      queue(() => enterPitch(candidate.pitch, {add: event.shiftKey}));
    } else if (element) {
      select(element.dataset.noteId, {sound: false});
    } else {
      clearSelection();
    }
    return;
  }
  if (!element) {
    const measure = event.target.closest("[data-measure-id]");
    if (!measure && !event.target.closest("svg")) {
      event.preventDefault();
      $("viewport").focus({preventScroll: true});
      clearSelection();
      return;
    }
    event.preventDefault();
    $("viewport").focus({preventScroll: true});
    if (event.shiftKey || event.ctrlKey || event.metaKey) {
      if (measure) selectBar(measure.dataset.measureId, {extend: event.shiftKey, system: event.ctrlKey || event.metaKey});
    } else {
      beginMarquee(event, measure?.dataset.measureId);
    }
    return;
  }
  if (event.altKey) {
    event.preventDefault();
    $("viewport").focus({preventScroll: true});
    beginMarquee(event, null);
    return;
  }
  const all = [...new Set(document.elementsFromPoint(event.clientX, event.clientY)
    .filter((candidate) => candidate.classList.contains("note-target"))
    .map((candidate) => candidate.dataset.noteId))];
  const id = all.includes(state.focus) ? state.focus : element.dataset.noteId;
  const hit = state.rendering.targets.get(id)?.find((candidate) =>
    candidate.rect === element || all.includes(candidate.rect.dataset.noteId));
  if (!hit) return;
  state.candidates = all.length > 1 ? all : [];
  state.dragging = {id, hit, pointer: event.pointerId, x: event.clientX, y: event.clientY,
    version: state.session?.version, moved: false, steps: 0};
  $("viewport").focus({preventScroll: true});
  select(id, {extend: event.shiftKey, toggle: event.ctrlKey || event.metaKey});
}

function beginMarquee(event, bar) {
  state.marquee = {x: event.clientX, y: event.clientY, bar, pointer: event.pointerId, moved: false};
  $("notation").setPointerCapture(event.pointerId);
}

function updateMarquee(event) {
  const drag = state.marquee;
  if (drag.pointer !== event.pointerId) return;
  const end = {x: event.clientX, y: event.clientY};
  if (!drag.moved && Math.hypot(end.x - drag.x, end.y - drag.y) < 5) return;
  drag.moved = true;
  const box = $("marquee");
  box.hidden = false;
  box.style.left = `${Math.min(drag.x, end.x)}px`;
  box.style.top = `${Math.min(drag.y, end.y)}px`;
  box.style.width = `${Math.abs(end.x - drag.x)}px`;
  box.style.height = `${Math.abs(end.y - drag.y)}px`;
  const picked = state.rendering.rectangle(drag, end);
  if (!picked.length) return;
  const staves = scoreStaves();
  const rows = picked.map((note) => staves.findIndex(([part, staff]) =>
    part === note.partIndex && staff === note.staff));
  const bars = picked.map((note) => note.measure);
  setPassage({start: Math.min(...bars), end: Math.max(...bars),
    staves: staves.slice(Math.min(...rows), Math.max(...rows) + 1)});
}

function updateSpanDrag(event) {
  const drag = state.spanDrag;
  if (drag.pointer !== event.pointerId) return;
  const svg = drag.grip.ownerSVGElement;
  const from = state.rendering.localPoint(svg, drag.x, drag.y);
  const to = state.rendering.localPoint(svg, event.clientX, event.clientY);
  drag.grip.setAttribute("cx", Number(drag.origin[0]) + to.x - from.x);
  drag.grip.setAttribute("cy", Number(drag.origin[1]) + to.y - from.y);
  const end = drag.span[drag.side];
  const fixed = drag.span[drag.side === "start" ? "end" : "start"];
  let closest = null;
  let distance = 65 ** 2;
  for (const [id, hits] of state.rendering.targets) {
    const note = state.notes.get(id);
    if (!note || note.partIndex !== drag.span.part || note.staff !== end.staff ||
        (end.voice && end.voice !== note.voice) || note.grace || drag.span.kind === "slur" && !note.step) continue;
    const difference = note.measure - fixed.bar || quarters(note.onset) - quarters(fixed.at);
    if (drag.side === "start" ? difference >= 0 : difference <= 0) continue;
    for (const {rect} of hits) {
      const bounds = rect.getBoundingClientRect();
      const dx = event.clientX - (bounds.left + bounds.right) / 2;
      const dy = event.clientY - (bounds.top + bounds.bottom) / 2;
      const cost = dx * dx + dy * dy;
      if (cost < distance) {
        distance = cost;
        closest = {id, rect};
      }
    }
  }
  drag.target?.rect.removeAttribute("data-span-drop");
  drag.target = closest;
  closest?.rect.setAttribute("data-span-drop", "");
}

function dragPitch(note, steps, alteration = null) {
  const raw = note.octave * 7 + letters.indexOf(note.step) + steps;
  const step = letters[(raw % 7 + 7) % 7];
  const alter = alteration ?? defaultAccidental(note.fifths, step);
  return choosePitch(step, Math.max(0, Math.min(9, Math.floor(raw / 7))), alter);
}

function placementAt(event) {
  const svg = event.target.closest("svg");
  if (!svg || !state.rendering || !svg.getScreenCTM()) return null;
  const position = state.rendering.localPoint(svg, event.clientX, event.clientY);
  const focusedNote = focused();
  const direct = state.notes.get(event.target.closest(".note-target")?.dataset.noteId);
  const clickedBar = state.notes.get(event.target.closest("[data-measure-id]")?.dataset.measureId);
  const preferred = direct || focusedNote;
  const candidates = [];
  for (const [id, hits] of state.rendering.targets) {
    const note = state.notes.get(id);
    if (!note || note.grace || (preferred && note.group !== preferred.group)) continue;
    for (const hit of hits) {
      if (hit.svg !== svg) continue;
      const dx = Math.abs(hit.box.x + hit.box.width / 2 - position.x);
      const dy = Math.abs(hit.box.y + hit.box.height / 2 - position.y);
      const insideStaff = clickedBar && note.measure === clickedBar.measure &&
        note.part === clickedBar.part && note.staff === clickedBar.staff &&
        Number.isFinite(hit.staffBottom) && position.y >= hit.staffBottom - 5.5 * staffPixels() &&
        position.y <= hit.staffBottom + 2.2 * staffPixels();
      if (insideStaff || dx <= 2.1 * staffPixels() && dy <= 3.5 * staffPixels()) candidates.push({hit, note, dx, dy});
    }
  }
  candidates.sort((a, b) => (a.dx + a.dy / 2) - (b.dx + b.dy / 2));
  const chosen = (direct && candidates.find(({note}) => note.id === direct.id)) || candidates[0];
  if (!chosen) return null;
  let reference = chosen;
  if (!chosen.note.step) {
    reference = null;
    for (const [id, hits] of state.rendering.targets) {
      const note = state.notes.get(id);
      if (!note?.step || note.grace || note.group !== chosen.note.group || note.measure !== chosen.note.measure) continue;
      if (note.clef?.sign !== chosen.note.clef?.sign || note.clef?.line !== chosen.note.clef?.line) continue;
      const hit = hits.find((item) => item.svg === svg && item.staffLine === chosen.hit.staffLine);
      if (!hit) continue;
      const distance = Math.abs(hit.box.x + hit.box.width / 2 - position.x);
      if (!reference || distance < reference.distance) reference = {note, hit, distance};
    }
  }
  const scale = staffPixels() / 2;
  if (!reference) {
    const clefs = {treble: ["E", 4], bass: ["G", 2], alto: ["F", 3], tenor: ["D", 3]};
    const signature = `${chosen.note.clef?.sign}${chosen.note.clef?.line}`;
    const fallback = {G2: "treble", F4: "bass", C3: "alto", C4: "tenor"}[signature];
    const spelling = clefs[fallback || chosen.hit.clef];
    if (!spelling || !Number.isFinite(chosen.hit.staffBottom)) return null;
    const note = {...chosen.note, step: spelling[0], octave: spelling[1]};
    const steps = Math.round((chosen.hit.staffBottom - position.y) / scale);
    const pitch = dragPitch(note, steps, state.accidental);
    return {...chosen, pitch, steps: (chosen.hit.box.y + chosen.hit.box.height / 2 -
      chosen.hit.staffBottom) / scale + steps};
  }
  const origin = reference.hit.box.y + reference.hit.box.height / 2;
  const stepCount = Math.round((origin - position.y) / scale);
  const pitch = dragPitch(reference.note, stepCount, state.accidental);
  const steps = (chosen.hit.box.y + chosen.hit.box.height / 2 - origin) / scale + stepCount;
  return {...chosen, pitch, steps};
}

function clearEntryGhost() {
  if (state.entryGhost) state.rendering?.drawDrag(state.entryGhost, null);
  state.entryGhost = null;
}

function pointerMove(event) {
  if (state.marquee) return updateMarquee(event);
  if (state.spanDrag) return updateSpanDrag(event);
  const drag = state.dragging;
  if (!drag && state.entry && state.editable && !state.span) {
    const candidate = placementAt(event);
    if (!candidate) { clearEntryGhost(); return; }
    if (state.entryGhost && state.entryGhost.layer !== candidate.hit.layer) clearEntryGhost();
    state.entryGhost = candidate.hit;
    state.rendering.drawDrag(candidate.hit, candidate.steps, identify(candidate.pitch));
    return;
  }
  if (!drag || drag.pointer !== event.pointerId || drag.version !== state.session?.version) return;
  const note = state.notes.get(drag.id);
  if (!note?.step) return;
  const distance = drag.y - event.clientY;
  if (!drag.moved && Math.abs(distance) < 5) return;
  if (!drag.moved) drag.hit.rect.setPointerCapture?.(event.pointerId);
  drag.moved = true;
  const a = state.rendering.localPoint(drag.hit.svg, drag.x, drag.y);
  const b = state.rendering.localPoint(drag.hit.svg, event.clientX, event.clientY);
  drag.steps = Math.round((a.y - b.y) / (staffPixels() / 2));
  const pitch = dragPitch(note, drag.steps);
  state.rendering.drawDrag(drag.hit, drag.steps, identify(pitch));
}

function pointerFinish(event, cancel = false) {
  const marquee = state.marquee;
  if (marquee && (!event || marquee.pointer === event.pointerId)) {
    state.marquee = null;
    $("marquee").hidden = true;
    if (!cancel && !marquee.moved) {
      if (marquee.bar) selectBar(marquee.bar, {x: marquee.x});
      else clearSelection();
    }
    return;
  }
  const spanDrag = state.spanDrag;
  if (spanDrag && (!event || spanDrag.pointer === event.pointerId)) {
    state.spanDrag = null;
    spanDrag.grip.setAttribute("cx", spanDrag.origin[0]);
    spanDrag.grip.setAttribute("cy", spanDrag.origin[1]);
    spanDrag.target?.rect.removeAttribute("data-span-drop");
    if (!cancel && spanDrag.target && spanDrag.version === state.session.version) {
      queue(() => apply({type: "move-span", id: spanDrag.target.id, span: spanDrag.span.id, side: spanDrag.side}));
    }
    return;
  }
  const drag = state.dragging;
  if (!drag || (event && drag.pointer !== event.pointerId)) return;
  state.dragging = null;
  state.rendering?.drawDrag(drag.hit, null);
  if (cancel || !drag.steps || drag.version !== state.session?.version) return;
  const note = state.notes.get(drag.id);
  if (!note?.step) return;
  const pitch = dragPitch(note, drag.steps);
  queue(() => apply({type: "pitch", id: drag.id, ...pitch}, {sound: true}));
}

function positionInlineLyric() {
  const current = state.inlineLyric;
  if (!current) return;
  const hit = state.rendering?.targets.get(current.id)?.[0];
  if (!hit) return;
  const label = [...state.rendering.lyricTargets].find((node) =>
    node.dataset.lyricId === current.id && node.dataset.verse === current.verse);
  const input = $("inline-lyric");
  const noteBox = hit.rect.getBoundingClientRect();
  const labelBox = label?.getBoundingClientRect();
  const viewport = $("viewport").getBoundingClientRect();
  const top = labelBox?.top ?? noteBox.bottom + 14;
  const width = Math.max(52, Math.min(220, input.value.length * 15 + 22));
  input.style.width = `${width}px`;
  input.style.left = `${Math.max(viewport.left + 4, Math.min(viewport.right - width - 4,
    (labelBox?.left ?? noteBox.left) - 4))}px`;
  input.style.top = `${Math.max(viewport.top + 3, Math.min(viewport.bottom - 30, top - 4))}px`;
}

function closeInlineLyric() {
  state.inlineLyric = null;
  $("inline-lyric").hidden = true;
}

function openLyrics(verse = "1", continuation = false) {
  const note = requireNote();
  if (note.rest || note.grace) return;
  const existing = note.lyrics?.find((lyric) => lyric.verse === verse);
  const text = existing?.segments?.join(" / ") ?? existing?.text ?? "";
  state.inlineLyric = {id: note.id, verse, text, existing, continuation};
  const input = $("inline-lyric");
  input.value = text;
  input.hidden = false;
  positionInlineLyric();
  input.focus({preventScroll: true});
  input.select();
}

function commitInlineLyric(next = 0, hyphen = false) {
  const current = state.inlineLyric;
  if (!current) return;
  const text = $("inline-lyric").value.trim();
  closeInlineLyric();
  if (next) $("viewport").focus({preventScroll: true});
  queue(async () => {
    if (text !== current.text || hyphen || current.continuation && text) {
      const segments = text.includes(" / ") ? text.split(" / ").filter(Boolean) : null;
      const syllabic = hyphen ? (current.continuation ? "middle" : "begin")
        : current.continuation ? "end" : current.existing?.syllabic;
      await apply({type: "lyric", id: current.id, verse: current.verse, text,
        ...(segments?.length > 1 ? {elision: segments} : {}),
        ...(syllabic ? {syllabic} : {})});
    }
    if (!next || ![1, -1].includes(next)) return;
    const note = state.notes.get(current.id);
    const row = state.tracks.get(note?.group) || [];
    const index = row.findIndex((item) => item.id === current.id);
    for (let position = index + next; position >= 0 && position < row.length; position += next) {
      if (row[position].rest || row[position].grace || row[position].chord) continue;
      select(row[position].id, {sound: false});
      requestAnimationFrame(() => openLyrics(current.verse, hyphen));
      break;
    }
  });
}

function handleKeys(event) {
  if (editingText(event) || event.defaultPrevented) return;
  const numpadDigit = /^Numpad[0-9]$/.test(event.code) ? event.code.at(-1) : null;
  const mainDigit = /^Digit[0-9]$/.test(event.code) ? event.code.at(-1) : null;
  const key = numpadDigit ?? event.key.toLowerCase();
  const ctrl = event.ctrlKey || event.metaKey;
  const handled = (operation) => { event.preventDefault(); queue(operation); };
  if (ctrl && !event.shiftKey && !event.altKey && key === "o") {
    event.preventDefault();
    state.pendingDelete?.finish(false);
    if (!event.repeat) openLibrary();
    return;
  }
  if (!state.session) return;
  if (ctrl && event.altKey && !event.shiftKey && key === "k") {
    event.preventDefault();
    if (!event.repeat) toggleKeypad();
    return;
  }
  if (ctrl && !event.altKey && ["+", "=", "-", "0"].includes(key)) {
    event.preventDefault();
    if (key === "0") setScoreZoom(1);
    else stepScoreZoom(key === "-" ? -1 : 1);
    return;
  }
  if ((key === "contextmenu" || key === "f10" && event.shiftKey) && focused()) {
    return handled(showProperties);
  }
  if (Object.hasOwn(keypadLayoutKeys, key) && !ctrl && !event.altKey && !event.shiftKey) {
    event.preventDefault();
    if (!event.repeat) showKeypadTab(keypadLayoutKeys[key]);
    return;
  }
  if (event.code === "NumpadAdd" && !ctrl && !event.altKey) {
    event.preventDefault();
    if (event.repeat) return;
    if (event.shiftKey) showKeypadTab("common");
    else showKeypadTab(keypadLayouts[(keypadLayouts.indexOf(keypadLayout) + 1) % keypadLayouts.length]);
    return;
  }
  if (key === "delete" && !ctrl && !event.altKey && state.passage) {
    event.preventDefault();
    if (!event.repeat) deletePassageKey();
    return;
  }
  if (key === "delete" && event.repeat) { event.preventDefault(); return; }
  if (!["control", "shift", "meta", "alt"].includes(key)) state.pendingDelete?.finish(false);
  if (event.altKey && event.shiftKey && !ctrl && ["arrowup", "arrowdown"].includes(key)) {
    return handled(() => transposeScore(key === "arrowup" ? 1 : -1));
  }
  if (event.altKey && !ctrl && ["c", "t", "m"].includes(key)) {
    return handled(() => quickEdit({c: "clef", t: "tempo", m: "time"}[key]));
  }
  if (event.altKey && !ctrl && /^Digit[1-9]$/.test(event.code)) {
    return handled(() => addChordInterval(Number(event.code.at(-1)), event.shiftKey));
  }
  if (ctrl && key === "s") return handled(save);
  if (ctrl && key === "p") return handled(() => exportScore(["pdf"]));
  if (ctrl && key === "z") return handled(() => mutate(event.shiftKey ? "redo" : "undo"));
  if (ctrl && key === "y") return handled(() => mutate("redo"));
  if (ctrl && key === "c") return handled(copySelection);
  if (ctrl && key === "v") return handled(pasteSelection);
  if (ctrl && key === "l") return handled(openLyricsPanel);
  if (ctrl && (key === "backspace" || key === "delete")) {
    return handled(() => deleteSelection(true));
  }
  if (ctrl && key === "x") return handled(cutSelection);
  if (ctrl && key === "b") return handled(async () => {
    const end = [...state.notes.values()].find((note) => note.measure === maxMeasure() - 1);
    if (end) {
      select(end.id, {sound: false});
      await changeBars("insert-after");
      setWindow(maxMeasure() - 1);
    }
  });
  if (ctrl && (key === "arrowleft" || key === "arrowright")) {
    return handled(() => moveMeasure(key === "arrowleft" ? -1 : 1));
  }
  if (key === "arrowleft" || key === "arrowright") return handled(() => move(key === "arrowleft" ? -1 : 1, event.shiftKey));
  if (key === "arrowup" || key === "arrowdown") return handled(() => movePitch((key === "arrowup" ? 1 : -1) * (ctrl ? 12 : 1)));
  if (ctrl || event.altKey) return;
  if (key === "escape") {
    event.preventDefault();
    if (state.playerState !== "stopped") {
      stopPlayback();
      return;
    }
    pointerFinish(null, true);
    setEntry(false);
    state.passage = state.selectedAccidental = null;
    state.selection.clear();
    state.focus = state.anchor = null;
    $("score-actions").hidden = true;
    refreshControls();
    return;
  }
  if (key === "n") return handled(() => setEntry(!state.entry));
  if (key === "l") return handled(() => openLyrics());
  if (key === "s") return handled(() => startSpan("slur"));
  if (key === "h") return handled(() => startSpan(event.shiftKey ? "diminuendo" : "crescendo"));
  if (key === "x") return handled(toggleStem);
  if (key === "t") return handled(() => quickEdit("time"));
  if (key === "r" && !event.shiftKey) return handled(() => (state.entry ? repeatChord() : undefined));
  if (key === "j" || (key === "enter" && event.code !== "NumpadEnter")) return handled(respellSelection);
  if (key === "?" || key === "f1") return handled(() => { $("help-dialog").showModal(); });
  if ((key === " " && !event.target.closest("button, summary, a")) || (key === "p" && !event.shiftKey)) {
    event.preventDefault();
    if (event.repeat) return;
    const ready = player.activate();
    queue(async () => { await ready; await togglePlayback(); });
    return;
  }
  if (key === "home") {
    event.preventDefault();
    if (event.repeat) return;
    const ready = player.activate();
    queue(async () => { await ready; await startPlayback({fromBeginning: true}); });
    return;
  }
  if (!event.shiftKey && !ctrl && !event.altKey &&
      /^Numpad(?:[0-9]|Decimal|Enter|Divide|Multiply|Subtract)$/.test(event.code)) {
    event.preventDefault();
    if (event.repeat) return;
    keypadNumpadButton(event.code)?.click();
    return;
  }
  if (mainDigit && mainDigit !== "0") {
    return handled(() => addChordInterval(Number(mainDigit), event.shiftKey));
  }
  if (key === "delete" || key === "backspace") return handled(() => deleteSelection());
  if (/^[a-g]$/.test(key)) return handled(() => {
    if (event.shiftKey && focused()) return addChordLetter(key.toUpperCase());
    if (!state.entry) {
      const note = requireNote();
      if (!note.step) throw new Error("未选中带音高音符");
      return enterPitch(choosePitch(key.toUpperCase()));
    }
    if (focused()) return enterPitch(choosePitch(key.toUpperCase()));
  });
}

function mixSettingsFromRows(rows) {
  return new Map(rows.map((row) => [row.id, {
    gainDb: Number.isFinite(Number(row.gainDb)) ? Number(row.gainDb) : 0,
    lyrics: row.lyrics !== false,
    include: row.muted !== true,
  }]));
}

function mixSavePayload(settings) {
  const tracks = [];
  const muted = [];
  for (const [id, row] of settings) {
    tracks.push({id, gainDb: row.gainDb, lyrics: row.lyrics});
    if (row.include === false) muted.push(id);
  }
  return {tracks, muted};
}

function currentMixSettings() {
  return state.session ? state.mixBySong.get(state.session.song) : undefined;
}

async function saveMixSettings() {
  if (!state.session) return null;
  clearTimeout(state.mixSaveTimer);
  state.mixSaveTimer = null;
  const {song, version} = state.session;
  const sequence = state.mixSequence;
  const settings = currentMixSettings() || new Map();
  const response = await api(sessionPath("mix"), {version, ...mixSavePayload(settings)});
  if (state.session?.song === song && sequence === state.mixSequence) {
    state.mixBySong.set(song, mixSettingsFromRows(response.tracks));
    state.mixDirty = false;
    state.previewStale = true;
  }
  return response.tracks;
}

function queueMixSave(delay = 450) {
  state.mixDirty = true;
  clearTimeout(state.mixSaveTimer);
  state.mixSaveTimer = setTimeout(() => {
    state.mixSaving = state.mixSaving.then(async () => {
      if (!state.mixDirty) return;
      try {
        await saveMixSettings();
      } catch (error) {
        report(error);
      }
    });
  }, delay);
  return state.mixSaving;
}

async function flushMixSave() {
  if (state.mixSaveTimer) {
    clearTimeout(state.mixSaveTimer);
    state.mixSaveTimer = null;
  }
  await state.mixSaving;
  if (state.mixDirty) {
    state.mixSaving = state.mixSaving.then(async () => {
      if (!state.mixDirty) return;
      try {
        await saveMixSettings();
      } catch (error) {
        report(error);
      }
    });
    await state.mixSaving;
  }
}

function trackGainFor(preview, trackId) {
  const lanes = preview.trackLanes?.[trackId] ?? [];
  const settings = currentMixSettings();
  const lane = lanes.find((id) => settings?.has(id)) ?? lanes[0];
  return settings?.get(lane)?.gainDb ?? 0;
}

function playbackGains(preview) {
  const gains = {};
  for (const track of player.listTracks(preview)) {
    gains[track.id] = 10 ** (trackGainFor(preview, track.id) / 20);
  }
  return gains;
}

function clearPreview() {
  clearTimeout(state.prefetchTimer);
  state.prefetchTimer = null;
  state.preview = null;
  state.previewStale = false;
  state.playToken++;
  if (state.playerState !== "stopped") player.stop();
  $("track-list").textContent = "播放后可选择试听声部";
}

function schedulePrefetch(delay = 650) {
  clearTimeout(state.prefetchTimer);
  if (!state.session) return;
  const version = state.session.version;
  state.prefetchTimer = setTimeout(() => {
    if (!state.session || state.session.version !== version || state.playerState !== "stopped") return;
    loadPreview().catch(() => {});
  }, delay);
}

function stopPlayback() {
  state.playToken++;
  player.stop();
}

async function loadPreview() {
  if (!state.session) throw new Error("未打开乐谱");
  const version = state.session.version;
  if (!state.previewStale && state.preview?.version === version) return state.preview.data;
  const preview = await api(`${sessionPath("preview")}?version=${encodeURIComponent(version)}`);
  if (state.session.version !== version) throw new Error("乐谱已更新，重播");
  state.preview = {version, data: preview};
  state.previewStale = false;
  if (Array.isArray(preview.mix)) {
    state.mixBySong.set(state.session.song, mixSettingsFromRows(preview.mix));
    const muted = new Set(preview.mix.filter((row) => row.muted).map((row) => row.id));
    const tracks = player.listTracks(preview);
    state.enabledTracks = new Set(tracks
      .filter((track) => !(track.lanes?.length && track.lanes.every((id) => muted.has(id))))
      .map((track) => track.id));
  }
  renderTracks(preview);
  player.preload(preview);
  return preview;
}

function renderTracks(preview) {
  const tracks = player.listTracks(preview);
  const list = $("track-list");
  const settings = currentMixSettings() || new Map();
  if (state.enabledTracks == null ||
      ![...state.enabledTracks].every((id) => tracks.some((track) => track.id === id))) {
    state.enabledTracks = new Set(tracks.map((track) => track.id));
  }
  const all = document.createElement("button");
  all.textContent = "播放全部声部";
  all.type = "button";
  all.addEventListener("click", () => {
    state.enabledTracks = new Set(tracks.map((track) => track.id));
    renderTracks(preview);
    queue(replyTrackChange);
  });
  list.replaceChildren(all, ...tracks.map((track) => {
    const row = document.createElement("div");
    const input = Object.assign(document.createElement("input"), {
      type: "checkbox", checked: state.enabledTracks.has(track.id), id: `track-${track.id}`,
    });
    const label = Object.assign(document.createElement("label"), {
      textContent: track.name || `音轨 ${track.id}`, htmlFor: input.id,
    });
    const solo = Object.assign(document.createElement("button"), {type: "button", textContent: "独听"});
    const lanes = track.lanes ?? [];
    const lane = lanes.find((id) => settings.has(id)) ?? lanes[0];
    const fader = Object.assign(document.createElement("input"), {
      type: "range", min: "-24", max: "12", step: "1",
      value: String(settings.get(lane)?.gainDb ?? 0),
      "aria-label": `${label.textContent} 电平`,
      title: "该声部全局音量",
    });
    fader.value = fader.getAttribute("value");
    const reading = document.createElement("output");
    const showGain = () => {
      const value = Number(fader.value);
      reading.textContent = `${value > 0 ? "+" : ""}${value} dB`;
    };
    showGain();
    fader.addEventListener("input", () => {
      const value = Number(fader.value);
      showGain();
      const current = currentMixSettings() || new Map();
      for (const id of lanes) {
        const existing = current.get(id) ?? {lyrics: true, include: true};
        current.set(id, {...existing, gainDb: value});
      }
      if (!state.mixBySong.has(state.session.song)) state.mixBySong.set(state.session.song, current);
      state.mixSequence++;
      player.setGain(track.id, 10 ** (value / 20));
      queueMixSave();
    });
    row.className = "track-row";
    input.addEventListener("change", () => {
      if (input.checked) state.enabledTracks.add(track.id);
      else state.enabledTracks.delete(track.id);
      queue(replyTrackChange);
    });
    solo.addEventListener("click", () => {
      state.enabledTracks = new Set([track.id]);
      renderTracks(preview);
      queue(replyTrackChange);
    });
    row.append(input, label, fader, reading, solo);
    return row;
  }));
}

async function replyTrackChange() {
  if (state.playerState !== "playing") return;
  const cursor = state.cursor;
  await startPlayback({
    at: cursor ? {measure: cursor.measure, tick: cursor.tick} : null,
  });
}

function playbackAnchor() {
  if (state.playFrom) return state.playFrom;
  if (state.passage) return {measure: state.passage.start, onset: 0};
  const note = focused() || orderedSelection()[0];
  if (note) return {measure: note.measure, onset: quarters(note.onset)};
  return {measure: 0, onset: 0};
}

async function startPlayback({fromBeginning = false, at = null} = {}) {
  if (state.aiPreview) {
    stopPlayback();
    notify("有待确认修改，先应用或丢弃。", "error");
    return;
  }
  const token = ++state.playToken;
  if (state.enabledTracks?.size === 0) { stopPlayback(); notify("未选择试听声部"); return; }
  const preview = await loadPreview();
  if (token !== state.playToken) return;
  const anchor = fromBeginning ? {measure: 0, onset: 0} : (at || playbackAnchor());
  const bars = (preview.bars || []).filter((item) => Number.isInteger(item.measure) && item.endTick > item.tick);
  const bar = bars.find((item) => item.measure === anchor.measure) || bars[0];
  const ppq = Number(preview.ppq) || 0;
  let startTick = Number.isFinite(anchor.tick) ? anchor.tick : 0;
  if (!Number.isFinite(anchor.tick) && bar) {
    const length = ppq > 0 ? (bar.endTick - bar.tick) / ppq : 0;
    const onset = Math.max(0, Math.min(Math.max(0, length - 1e-6), Number(anchor.onset) || 0));
    startTick = bar.tick + onset * ppq;
  }
  await player.play(preview, {
    startMeasure: bar?.measure ?? anchor.measure,
    startTick,
    tracks: state.enabledTracks,
    gains: playbackGains(preview),
  });
}

async function togglePlayback() {
  if (state.playerState === "playing") {
    player.pause();
    return;
  }
  await startPlayback();
}

let midiInputController;

async function enterMidiChord(midi) {
  const selected = requireNote();
  const slot = rhythmicSlot(selected);
  const note = atSlot(slot);
  if (!note) throw new Error("未选中主音或休止");
  if (midi.length === 1 && note === selected) return enterPitch(fromMidiForNote(midi[0], note));
  const [first, ...rest] = midi.map((value) => fromMidiForNote(value, note));
  const members = (state.tracks.get(note.group) || []).filter((item) =>
    item.chord && !item.grace && item.measure === note.measure && quarters(item.onset) === quarters(note.onset));
  const commands = [
    ...members.reverse().map((item) => ({type: "delete", id: item.id})),
    {type: "insert", id: note.id, ...first, duration: currentDuration(), overwrite: true, ...entryMarkCommand()},
    ...rest.map((pitch) => ({type: "insert", id: note.id, ...pitch, chord: true})),
  ];
  await apply({type: "batch", commands});
  const inserted = atSlot(slot);
  if (inserted) {
    select(inserted.id, {sound: false});
    move(1);
    state.chordAnchor = slot;
    state.entryPitch = writtenMidi(first);
    const chord = slotChord(slot);
    if (chord.length) state.repeatChord = chord;
  }
}

async function requestMidi() {
  if (!navigator.requestMIDIAccess) throw new Error("浏览器不支持 MIDI 输入");
  midiInputController = await navigator.requestMIDIAccess({sysex: false});
  const attach = () => {
    const held = new Set();
    const notes = new Set();
    let song = null;
    for (const input of midiInputController.inputs.values()) {
      input.onmidimessage = (event) => {
        const [status, pitch, velocity] = event.data;
        const operation = status >> 4;
        const key = `${input.id}:${status & 15}:${pitch}`;
        if (operation === 9 && velocity) {
          audition(pitch);
          if (!state.entry || !focused()) return;
          const session = state.session.session;
          if (song !== session) {
            notes.clear();
            held.clear();
            song = session;
          }
          held.add(key);
          notes.add(pitch);
        } else if ((operation === 8 || operation === 9) && held.delete(key) && !held.size) {
          const chord = [...notes].sort((a, b) => a - b);
          const session = song;
          notes.clear();
          queue(() => {
            if (state.entry && state.session?.session === session && focused()) return enterMidiChord(chord);
          });
        }
      };
    }
    const count = midiInputController.inputs.size;
    $("midi-device-button").title = count ? `MIDI 已连接 (${count})` : "连接 MIDI 键盘";
    $("midi-device-button").setAttribute("aria-pressed", String(count > 0));
    notify(count ? `MIDI 已连接 (${count})` : "无 MIDI 键盘");
  };
  midiInputController.onstatechange = attach;
  attach();
}

function artifactLink(file, name) {
  const link = document.createElement("a");
  link.href = file.kind === "pdf" ? pdfViewerUrl(file.url, name) : file.url;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = name;
  return link;
}

function mixRow(track, previous) {
  const row = document.createElement("div");
  row.className = "mix-row";
  const label = document.createElement("label");
  label.className = "mix-lane";
  const include = document.createElement("input");
  include.type = "checkbox";
  include.checked = previous?.include ?? true;
  label.append(include, track.name);
  const gain = document.createElement("input");
  gain.type = "range";
  gain.min = "-24";
  gain.max = "12";
  gain.step = "1";
  gain.value = String(previous?.gainDb ?? 0);
  gain.setAttribute("aria-label", `${track.name} 电平`);
  const reading = document.createElement("output");
  const lyrics = document.createElement("select");
  if (track.vocal) {
    lyrics.add(new Option("有唱词", "yes"));
    lyrics.add(new Option("无唱词", "no"));
    lyrics.value = previous?.lyrics === false ? "no" : "yes";
    lyrics.setAttribute("aria-label", `${track.name} 唱词`);
  }
  const update = () => {
    const value = Number(gain.value);
    reading.textContent = `${value > 0 ? "+" : ""}${value} dB`;
    gain.disabled = lyrics.disabled = !include.checked;
  };
  include.addEventListener("change", update);
  gain.addEventListener("input", update);
  update();
  row.append(label, gain, reading);
  if (track.vocal) row.append(lyrics);
  return {track, row, include, gain, lyrics, update};
}

async function showMix(exportKind) {
  await flushMixSave();
  const {song, version} = state.session;
  const {tracks} = await api(`${sessionPath("mix")}?version=${encodeURIComponent(version)}`);
  if (!tracks.length) throw new Error("没有可导出声部");
  const previous = state.mixBySong.get(song);
  const rows = tracks.map((track) => mixRow(track, previous?.get(track.id) ?? {
    include: !track.muted,
    gainDb: track.gainDb ?? 0,
    lyrics: track.lyrics !== false,
  }));
  const all = $("mix-all");
  const submit = $("mix-apply");
  const sync = () => {
    const selected = rows.filter(({include}) => include.checked).length;
    all.checked = selected === rows.length;
    all.indeterminate = selected !== 0 && !all.checked;
    submit.disabled = selected === 0;
  };
  for (const {include} of rows) include.addEventListener("change", sync);
  all.onchange = () => {
    for (const {include, update} of rows) {
      include.checked = all.checked;
      update();
    }
    sync();
  };
  $("mix-title").textContent = exportKind === "multi" ? "导出音频"
    : exportKind === "mp4" ? "导出谱面视频" : "导出 MP3";
  submit.textContent = "导出";
  $("mix-rows").replaceChildren(...rows.map(({row}) => row));
  sync();
  if (await showDialog("mix-dialog") !== "apply") return {cancelled: true};
  const settings = new Map();
  for (const {track, include, gain, lyrics} of rows) {
    settings.set(track.id, {
      gainDb: Number(gain.value),
      lyrics: lyrics.value !== "no",
      include: include.checked,
    });
  }
  state.mixBySong.set(song, settings);
  state.mixSequence++;
  state.mixDirty = true;
  await saveMixSettings();
  return {};
}

async function exportScore(formats = []) {
  if (!state.session) return;
  const selected = (Array.isArray(formats) ? formats : [formats]).filter((format) =>
    ["pdf", "mp3", "mp4", "midi"].includes(format));
  if (!selected.length) throw new Error("未选择导出格式");
  if (selected.includes("pdf") && state.visibleStaves?.size === 0) throw new Error("未选择打印声部");
  const needsMix = selected.includes("mp3") || selected.includes("mp4");
  const mix = needsMix ? await showMix(selected.length > 1 ? "multi"
    : selected.includes("mp4") ? "mp4" : "mp3") : {};
  if (mix.cancelled) return;
  if (state.session.dirty) await save();
  const visibleStaves = selected.includes("pdf") && state.visibleStaves?.size ? [...state.visibleStaves] : null;
  const payload = await api(sessionPath("export"), {formats: selected, visibleStaves, version: state.session.version});
  state.jobId = payload.job.id;
  state.jobs = [payload.job, ...state.jobs.filter((job) => job.id !== state.jobId)];
  $("export-menu").open = false;
  openPanel("jobs");
  exportDock.update(state.jobs, {open: true, retrying: false});
  watchJobs();
}

function renderJob() {
  const active = state.jobs.find((job) => job.id === state.jobId)
    || state.jobs.find((job) => job.song === state.session?.song);
  const percent = active?.progress ? ` ${Math.round(Number(active.progress.percent) || 0)}%` : "";
  $("job-status").textContent = active
    ? `${jobLabels[active.status] || active.status}${percent} · ${active.message || active.song}`
    : "";
  $("job-lines").textContent = active?.lines?.slice(-90).join("\n") || "";
  $("job-log").hidden = !active?.lines?.length;
  $("cancel-job").hidden = !active?.cancelable;
  $("cancel-job").dataset.job = active?.id || "";
  $("job-outputs").replaceChildren(...(active?.outputs || []).map((file) =>
    artifactLink(file, file.label || artifactLabels[file.kind] || file.kind)));
  exportDock.update(state.jobs);
}

async function loadJobs() {
  const snapshot = await api("/api/jobs");
  state.jobs = snapshot.jobs;
  renderJob();
  if (state.jobs.some((job) => LIVE_JOBS.has(job.status))) watchJobs();
}

function watchJobs(delay = 1250) {
  clearTimeout(state.jobTimer);
  state.jobTimer = setTimeout(async () => {
    try {
      await loadJobs();
      exportDock.setRetrying(false);
      if (state.jobs.some((job) => LIVE_JOBS.has(job.status))) watchJobs();
      else await refreshCatalog();
    } catch (error) {
      if (delay === 1250) report(error);
      exportDock.setRetrying(true);
      if (state.jobs.some((job) => LIVE_JOBS.has(job.status))) watchJobs(Math.min(delay * 2, 10000));
    }
  }, delay);
}

function aiContextInfo() {
  const selected = orderedSelection();
  const passage = state.passage ? passageRange() : null;
  const measures = state.session?.index?.parts?.[0]?.measures || [];
  const measureNumber = (index) => String(measures[index]?.number ?? index + 1);
  const selectedMeasures = [...new Set(selected.map((note) => note.measure))].sort((left, right) => left - right);
  let passageLabel = "";
  if (passage) {
    const first = measureNumber(passage.start);
    const last = measureNumber(passage.end);
    passageLabel = passage.start === passage.end ? `第 ${first} 小节` : `第 ${first}–${last} 小节`;
  }
  const measureRange = selectedMeasures.length
    ? (selectedMeasures.length === 1
      ? `第 ${measureNumber(selectedMeasures[0])} 小节`
      : `第 ${measureNumber(selectedMeasures[0])}–${measureNumber(selectedMeasures[selectedMeasures.length - 1])} 小节`)
    : "";
  const label = contextSummaryText({
    selectedCount: selected.length,
    passage: passage ? {...passage, label: passageLabel} : null,
    measureRange,
  });
  return {
    payload: {
      selected: selected.slice(0, 2000).map((note) => note.id),
      focusId: state.focus || null,
      passage,
      song: state.session?.song || "",
      session: state.session?.session || "",
      revision: state.session?.revision || "",
      version: state.session?.version ?? null,
    },
    label,
  };
}

function applyAiSession(next) {
  if (!next) return;
  clearAiPreview({render: false, controls: false});
  updateSession(next);
  if (!state.session) return;
  const kept = new Set([...state.selection].filter((id) => state.notes.has(id)));
  if (kept.size !== state.selection.size) state.selection = kept;
  if (state.focus && !state.notes.has(state.focus)) state.focus = [...state.selection][0] ?? null;
  refreshControls();
}

function attach() {
  $("library-button").addEventListener("click", openLibrary);
  $("library-import-button").addEventListener("click", () => $("library-import-input").click());
  $("library-import-input").addEventListener("change", () => queue(() => importMusicXml($("library-import-input").files?.[0])));
  const libraryDialog = $("library-dialog");
  const importBox = $("library-import");
  libraryDialog.addEventListener("dragover", (event) => {
    if (![...(event.dataTransfer?.types || [])].includes("Files")) return;
    event.preventDefault();
    importBox.classList.add("is-dragging");
  });
  libraryDialog.addEventListener("dragleave", (event) => {
    if (!libraryDialog.contains(event.relatedTarget)) importBox.classList.remove("is-dragging");
  });
  libraryDialog.addEventListener("drop", (event) => {
    if (!event.dataTransfer?.files?.length) return;
    event.preventDefault();
    importBox.classList.remove("is-dragging");
    queue(() => importMusicXml(event.dataTransfer.files[0]));
  });
  $("keypad-button").addEventListener("click", () => toggleKeypad());
  $("keypad-fab").addEventListener("click", () => toggleKeypad(true));
  $("close-keypad").addEventListener("click", () => toggleKeypad(false));
  $("keypad-cycle-prev").addEventListener("click", () => {
    const index = keypadLayouts.indexOf(keypadLayout);
    showKeypadTab(keypadLayouts[(index - 1 + keypadLayouts.length) % keypadLayouts.length], {open: false});
  });
  $("keypad-cycle-next").addEventListener("click", () => {
    const index = keypadLayouts.indexOf(keypadLayout);
    showKeypadTab(keypadLayouts[(index + 1) % keypadLayouts.length], {open: false});
  });
  installKeypadGeometry();
  renderKeypadLayout();
  syncKeypadChrome();
  const keypadActions = {
    rest: setRest, dot: toggleDot, tie: keypadTie,
    fill: () => rebeamSelection(true), rebeam: () => rebeamSelection(false),
    grace: () => setMark("grace"), "grace-plain": () => setMark("grace", {slash: false}),
    undo: () => mutate("undo"), redo: () => mutate("redo"), delete: () => deleteSelection(),
    respell: respellSelection,
    cautionary: () => toggleAccidentalStyle("cautionary"),
    parentheses: () => toggleAccidentalStyle("parentheses"),
    "clear-accidental": clearFocusedAccidental,
    tempo: () => quickEdit("tempo"),
    cycle: () => showKeypadTab(keypadLayouts[(keypadLayouts.indexOf(keypadLayout) + 1) % keypadLayouts.length], {open: false}),
    "repeat-start": () => apply({type: "barline", id: requireNote().id, mark: "repeat-start"}),
    "repeat-end": () => apply({type: "barline", id: requireNote().id, mark: "repeat-end"}),
    "ending-1": () => changeStructure("ending-1"),
    "ending-2": () => changeStructure("ending-2"),
  };
  $("keypad").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!button) return;
    const tab = button.dataset.keypadTab;
    if (tab) {
      showKeypadTab(tab, {open: false});
      return;
    }
    const actionName = button.dataset.keypadAction;
    if (actionName === "tuplet-custom") {
      $("viewport").focus({preventScroll: true});
      queue(customTuplet);
      return;
    }
    const mark = button.dataset.keypadMark;
    const dynamic = button.dataset.keypadDynamic;
    const text = button.dataset.keypadText;
    const span = button.dataset.keypadSpan;
    const tupletValue = button.dataset.keypadTuplet;
    const dots = button.dataset.keypadDots;
    const action = keypadActions[actionName];
    if (mark === undefined && dynamic === undefined && text === undefined && span === undefined &&
        tupletValue === undefined && dots === undefined && !action) return;
    $("viewport").focus({preventScroll: true});
    if (mark !== undefined) {
      const attrs = button.dataset.keypadStrokes ? {strokes: Number(button.dataset.keypadStrokes)} : {};
      queue(() => keypadArticulation(mark, attrs));
    } else if (dynamic !== undefined) queue(() => setMark(dynamic));
    else if (text !== undefined) queue(() => setMark(text));
    else if (span !== undefined) {
      const attrs = button.dataset.keypadStrokes ? {strokes: Number(button.dataset.keypadStrokes)} : {};
      queue(() => startSpan(span, attrs));
    }
    else if (tupletValue !== undefined) {
      const [actual, normal] = tupletValue.split(":").map(Number);
      queue(() => tuplet(actual, normal));
    } else if (dots !== undefined) queue(() => setDots(Number(dots)));
    else queue(action);
  });
  $("save-button").addEventListener("click", () => queue(save));
  $("reload-button").addEventListener("click", () => queue(() => openSong(state.session?.song, {reload: true})));
  $("undo-button").addEventListener("click", () => queue(() => mutate("undo")));
  $("redo-button").addEventListener("click", () => queue(() => mutate("redo")));
  $("entry-toggle").addEventListener("click", () => {
    setEntry(!state.entry);
    $("viewport").focus({preventScroll: true});
  });
  $("original-button").addEventListener("click", () => state.panel === "original" ? closePanel() : openPanel("original"));
  $("lyrics-button").addEventListener("click", () => state.panel === "lyrics" ? closePanel() : openLyricsPanel());
  $("ai-button").addEventListener("click", () => state.panel === "ai" ? closePanel() : openPanel("ai"));
  $("close-panel").addEventListener("click", closePanel);
  $("lyric-track").addEventListener("change", (event) => {
    state.lyricGroup = event.target.value;
    const notes = lyricTrackNotes(state.lyricGroup);
    const target = notes.find((note) => note.measure >= state.start && note.measure < state.start + state.count) || notes[0];
    if (target) select(target.id, {sound: false});
    renderLyricPanel({force: true});
  });
  $("lyric-verse").addEventListener("change", (event) => {
    state.lyricVerse = event.target.value || "1";
    renderLyricPanel({force: true});
  });
  $("lyric-cell-syllabic").addEventListener("change", (event) => {
    const value = event.target.value;
    queue(() => setActiveLyricField("syllabic", value));
  });
  $("lyric-cell-extend").addEventListener("change", (event) => {
    const value = event.target.value;
    queue(() => setActiveLyricField("extend", value));
  });
  $("lyric-cell-clear").addEventListener("click", () => queue(clearActiveLyric));
  $("lyric-batch-fill").addEventListener("click", () => queue(fillLyricBatch));
  $("lyric-batch-skip").addEventListener("change", updateLyricBatchStatus);
  $("lyric-batch-input").addEventListener("input", updateLyricBatchStatus);
  $("lyric-batch-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      queue(fillLyricBatch);
    }
  });
  $("lyric-rows").addEventListener("focusin", (event) => {
    const input = event.target.closest(".lyric-cell-input");
    if (input) onLyricCellFocus(input);
  });
  $("lyric-rows").addEventListener("input", (event) => {
    const input = event.target.closest(".lyric-cell-input");
    if (input) sizeLyricInput(input);
  });
  $("lyric-rows").addEventListener("change", (event) => {
    const input = event.target.closest(".lyric-cell-input");
    if (input) queue(() => commitLyricCell(input));
  });
  $("lyric-rows").addEventListener("keydown", (event) => {
    const input = event.target.closest(".lyric-cell-input");
    if (input) handleLyricCellKeydown(event, input);
  });
  $("help-button").addEventListener("click", () => $("help-dialog").showModal());
  for (const button of document.querySelectorAll("[data-quick-edit]")) button.addEventListener("click", () => {
    $("score-actions").hidden = true;
    quickEdit(button.dataset.quickEdit);
  });
  $("audit-button").addEventListener("click", () => state.panel === "audit" ? closePanel() : openPanel("audit"));
  for (const button of document.querySelectorAll("[data-structure]")) button.addEventListener("click", () => {
    $("structure-menu").open = false;
    queue(() => changeStructure(button.dataset.structure));
  });
  $("lyric-review-button").addEventListener("click", () => {
    const list = $("lyric-review");
    list.hidden = !list.hidden;
    $("lyric-review-button").setAttribute("aria-pressed", String(!list.hidden));
    renderLyricReview();
  });
  $("instruments-button").addEventListener("click", () => queue(showInstruments));
  $("instruments-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const commands = [...$("instrument-rows").querySelectorAll("select")]
      .filter((item) => item.value !== item.dataset.original)
      .map((item) => ({type: "instrument", part: item.dataset.part,
        ...(item.dataset.staff ? {staff: Number(item.dataset.staff)} : {}),
        program: item.value === "" ? null : /^voice/.test(item.value) ? item.value : Number(item.value)}));
    $("instruments-dialog").close();
    if (commands.length) queue(() => apply({type: "batch", commands}));
  });
  $("midi-device-button").addEventListener("click", () => queue(requestMidi));
  $("prev-page").addEventListener("click", () => turnPage(-1));
  $("next-page").addEventListener("click", () => turnPage(1));
  $("all-staves").addEventListener("change", (event) => {
    filterStaves(event.target.checked ? scoreStaves().map(([part, staff]) => staffKey(part, staff)) : []);
  });
  $("staff-options").addEventListener("change", () => {
    filterStaves([...$("staff-options").querySelectorAll("input:checked")].map((input) => input.value));
  });
  $("play-button").addEventListener("click", () => {
    const ready = player.activate();
    queue(async () => { await ready; await togglePlayback(); });
  });
  $("export-menu").addEventListener("toggle", () => {
    if (!state.session && $("export-menu").open) $("export-menu").open = false;
  });
  $("export-run").addEventListener("click", () => queue(() => exportScore(
    [...document.querySelectorAll("[data-export-format]:checked")].map((box) => box.dataset.exportFormat))));
  for (const button of document.querySelectorAll("[data-duration]")) button.addEventListener("click", () => {
    $("viewport").focus({preventScroll: true});
    queue(() => chooseDuration(Number(button.dataset.duration)));
  });
  for (const button of document.querySelectorAll("[data-accidental]")) button.addEventListener("click", () => {
    $("viewport").focus({preventScroll: true});
    queue(() => setAccidental(Number(button.dataset.accidental)));
  });
  for (const button of document.querySelectorAll("[data-close-dialog]")) button.addEventListener("click", () => button.closest("dialog").close());
  $("pitch-form").addEventListener("submit", (event) => {
    event.preventDefault();
    queue(async () => {
      const note = requireNote();
      const parsed = $("pitch-name").value.trim().match(/^([A-G])([#♯b♭]{0,2})([0-9])$/i);
      if (!parsed || /[#♯]/.test(parsed[2]) && /[b♭]/i.test(parsed[2])) throw new Error("音名无效，如 F#4 或 B♭3");
      const alter = (/[#♯]/.test(parsed[2]) ? 1 : -1) * parsed[2].length;
      await apply({type: note.rest ? "insert" : "pitch", id: note.id,
        step: parsed[1].toUpperCase(), alter, octave: Number(parsed[3]),
        ...($("tie-detach").checked ? {tie: "detach"} : {})}, {sound: true});
    });
  });
  $("lyric-form").addEventListener("submit", (event) => {
    event.preventDefault();
    queue(async () => {
      const text = $("lyric-input").value;
      const elision = $("lyric-elision").checked ? text.split("/").map((word) => word.trim()) : [];
      if (elision.length && (elision.length < 2 || elision.some((word) => !word))) {
        throw new Error("同音分词需要至少两段非空歌词");
      }
      const advance = event.submitter?.name === "advance";
      await apply({
        type: "lyric", id: requireNote().id, text,
        verse: $("verse-input").value || "1", syllabic: $("syllabic-input").value,
        extend: $("lyric-extend").value === "plain" ? true : $("lyric-extend").value || false,
        ...(elision.length ? {elision} : {}),
      }, {advance});
      if (advance) {
        setLyricFields(focused());
        $("lyric-input").focus();
        $("lyric-input").select();
      }
    });
  });
  $("verse-input").addEventListener("change", () => setLyricFields(focused()));
  $("copy-button").addEventListener("click", () => queue(copySelection));
  $("paste-button").addEventListener("click", () => queue(pasteSelection));
  $("paste-button").disabled = true;
  $("meter-form").addEventListener("submit", (event) => event.preventDefault());
  for (const id of ATTRS) {
    document.querySelector(`[data-attribute="${id}"]`).addEventListener("click", () => queue(() => {
      const note = requireNote();
      const [sign, line, ...octave] = $("clef-input").value;
      const fields = {
        clef: {sign, line: Number(line), octaveChange: octave.length ? Number(octave.join("")) / 8 : 0},
        key: {fifths: Number($("key-input").value)},
        time: {beats: $("beats-input").value, beatType: Number($("beat-type").value)},
      };
      return apply({type: "attribute", id: note.id, mark: id, ...fields[id]});
    }));
  }
  for (const button of document.querySelectorAll("[data-repeat]")) button.addEventListener("click", () => queue(() =>
    apply({type: "barline", id: requireNote().id, mark: button.dataset.repeat === "forward" ? "repeat-start" : "repeat-end"})));
  for (const button of document.querySelectorAll("[data-ending]")) button.addEventListener("click", () => queue(() =>
    apply({type: "barline", id: requireNote().id, mark: `ending-${button.dataset.ending}`, number: $("ending-number").value})));
  for (const button of document.querySelectorAll("[data-measure]")) button.addEventListener("click", () =>
    queue(() => changeBars(button.dataset.measure)));
  $("apply-voice").addEventListener("click", () => queue(() =>
    apply({type: "voice", id: requireNote().id, voice: Number($("voice-number").value)})));
  $("cancel-job").addEventListener("click", () => queue(async () => {
    const id = $("cancel-job").dataset.job;
    if (!id) return;
    await api(`/api/job/${encodeURIComponent(id)}/cancel`, {});
    await loadJobs();
  }));
  $("export-dock").addEventListener("click", (event) => {
    if (event.target.closest("button")) return;
    openPanel("jobs");
  });
  $("viewport").addEventListener("pointerdown", (event) => {
    if (!state.editable || event.button !== 0 || state.playerState === "playing") return;
    if (event.target.closest("#notation, #inline-lyric, button, input, textarea, select, [contenteditable=true]")) return;
    event.preventDefault();
    $("viewport").focus({preventScroll: true});
    clearSelection();
  });
  $("notation").addEventListener("pointerdown", pointerDown);
  $("notation").addEventListener("pointermove", pointerMove);
  $("notation").addEventListener("pointerleave", clearEntryGhost);
  window.addEventListener("pointerup", (event) => pointerFinish(event));
  window.addEventListener("pointercancel", (event) => pointerFinish(event, true));
  $("notation").addEventListener("contextmenu", (event) => {
    const note = event.target.closest(".note-target:not(.score-mark-target)");
    const bar = event.target.closest("[data-measure-id]");
    if ((!note && !bar) || !state.editable) return;
    event.preventDefault();
    if (note && !state.selection.has(note.dataset.noteId)) select(note.dataset.noteId, {sound: false});
    if (note && !event.shiftKey && state.selection.size === 1 && !state.passage) {
      $("score-actions").hidden = true;
      $("viewport").focus({preventScroll: true});
      state.candidates = [...new Set(document.elementsFromPoint(event.clientX, event.clientY)
        .filter((element) => element.classList.contains("note-target")).map((element) => element.dataset.noteId))]
        .filter((id) => state.notes.has(id));
      if (state.candidates.length < 2) state.candidates = [];
      showProperties();
      return;
    }
    if (!note && (!state.passage || !state.selection.has(bar.dataset.measureId))) selectBar(bar.dataset.measureId, {x: event.clientX});
    const menu = $("score-actions");
    menu.hidden = false;
    menu.style.left = `${Math.min(event.clientX, innerWidth - menu.offsetWidth - 6)}px`;
    menu.style.top = `${Math.min(event.clientY, innerHeight - menu.offsetHeight - 6)}px`;
  });
  $("notation").addEventListener("dblclick", (event) => {
    const mark = event.target.closest(".score-mark-target");
    if (mark && state.editable && state.playerState !== "playing") {
      event.preventDefault();
      quickEdit(mark.dataset.editMark, mark.dataset);
      return;
    }
    if (event.target.closest(".opening-expression, .opening-composer, .score-subtitle")) {
      quickEdit("metadata");
      return;
    }
    const lyric = event.target.closest("[data-lyric-id]");
    const note = event.target.closest(".note-target");
    if ((!lyric && !note) || !state.editable || state.entry) return;
    select(lyric?.dataset.lyricId ?? note.dataset.noteId, {sound: false});
    queue(() => openLyrics(lyric?.dataset.verse ?? "1"));
  });
  const input = $("inline-lyric");
  input.addEventListener("input", positionInlineLyric);
  input.addEventListener("blur", () => commitInlineLyric());
  input.addEventListener("keydown", (event) => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeInlineLyric();
      $("viewport").focus({preventScroll: true});
    } else if ([" ", "-", "Tab", "Enter"].includes(event.key) && !event.altKey && !event.ctrlKey) {
      event.preventDefault();
      commitInlineLyric(event.key === "Enter" ? 2 : event.shiftKey ? -1 : 1, event.key === "-");
    }
  });
  $("viewport").addEventListener("scroll", positionInlineLyric, {passive: true});
  $("viewport").addEventListener("scroll", updateLocation, {passive: true});
  $("zoom-in").addEventListener("click", () => stepScoreZoom(1));
  $("zoom-out").addEventListener("click", () => stepScoreZoom(-1));
  $("zoom-reset").addEventListener("click", () => setScoreZoom(1));
  $("zoom-fit").addEventListener("click", () => setScoreZoom(state.fitScore ? 1 : state.scoreZoom, !state.fitScore));
  $("viewport").addEventListener("wheel", (event) => {
    if (!(event.ctrlKey || event.metaKey) || !state.session || !event.deltaY) return;
    event.preventDefault();
    stepScoreZoom(event.deltaY > 0 ? -1 : 1);
  }, {passive: false});
  new ResizeObserver(() => {
    if (state.fitScore) setScoreZoom(state.scoreZoom, true);
    else updateLocation();
    clampKeypadToParent();
  }).observe($("viewport"));
  document.addEventListener("pointerdown", (event) => {
    if (!event.target.closest("#score-actions")) $("score-actions").hidden = true;
    for (const id of ["staff-menu", "structure-menu", "transpose-menu"]) {
      const menu = $(id);
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    }
  });
  const actions = {
    properties: showProperties, lyrics: openLyricsPanel, copy: copySelection, paste: pasteSelection,
    cut: cutSelection,
    delete: () => deleteSelection(), bars: () => deleteSelection(true),
    insert: () => changeBars("insert-after"),
  };
  for (const button of document.querySelectorAll("[data-score-action]")) button.addEventListener("click", () => {
    $("score-actions").hidden = true;
    $("viewport").focus({preventScroll: true});
    queue(actions[button.dataset.scoreAction]);
  });
  $("transpose-up").addEventListener("click", () => queue(() => transposeScore(transposeAmount())));
  $("transpose-down").addEventListener("click", () => queue(() => transposeScore(-transposeAmount())));
  $("transpose-key-apply").addEventListener("click", () => queue(transposeToKey));
  document.addEventListener("keydown", handleKeys);
  window.addEventListener("beforeunload", (event) => {
    if (state.session?.dirty) { event.preventDefault(); event.returnValue = ""; }
  });
  refreshCatalog().catch(report);
  loadJobs().catch(report);
}

assistant = mountAssistant({
  getSession: () => state.session,
  getContext: aiContextInfo,
  applySession: applyAiSession,
  applyPreview: applyAiPreview,
  applyError: (change, error) => applyAiError(change, error),
  getWindow: () => ({start: state.start, count: state.count}),
  refresh: () => refreshCatalog().catch(() => {}),
  clearPreview: (changeId, options) => {
    if (changeId && state.aiPreview && (state.aiPreview.changeId || state.aiPreview.runId) !== changeId) return;
    clearAiPreview(options || {});
  },
  notify: (message, kind) => notify(message, kind),
  report: (error) => report(error),
  closePanel,
  isPanelOpen: () => state.panel === "ai",
});
attach();
