import {request} from "./api.js";
import {distributeStrips, drawScorePages, indexNotes, scoreWindows, splitEngravedSystems} from "./score-pages.js";

async function read(path, type) {
  const response = await request(path);
  return response[type]();
}

function cursorGeometry(rendering, pageMap) {
  const systems = new Map();
  const bars = new Map();
  for (const {rect, note, system} of rendering.measures.values()) {
    const page = pageMap.get(rect.closest(".engraved-page"));
    if (!page || !system) continue;
    const bounds = rect.getBoundingClientRect();
    const {left, top, width, height} = page.bounds;
    if (!systems.has(system)) {
      systems.set(system, {page: page.number, top: 1, bottom: 0, bars: new Map()});
    }
    const row = systems.get(system);
    row.top = Math.min(row.top, (bounds.top - top - 16) / height);
    row.bottom = Math.max(row.bottom, (bounds.bottom - top + 22) / height);
    const start = (bounds.left - left) / width;
    const end = (bounds.right - left) / width;
    const bar = row.bars.get(note.measure) || {measure: note.measure, start, end, points: []};
    bar.start = Math.min(bar.start, start);
    bar.end = Math.max(bar.end, end);
    row.bars.set(note.measure, bar);
    bars.set(note.measure, {bar, page, row});
  }
  const lyricEnds = new Map();
  for (const label of rendering.lyricTargets) {
    const bottom = label.getBoundingClientRect().bottom;
    const id = label.dataset.lyricId;
    lyricEnds.set(id, Math.max(bottom, lyricEnds.get(id) || 0));
  }
  for (const [id, hits] of rendering.targets) {
    for (const {rect, note} of hits) {
      const entry = bars.get(note.measure);
      if (!entry || note.grace) continue;
      const {left, top, width, height} = entry.page.bounds;
      const bounds = rect.getBoundingClientRect();
      const x = (bounds.left + bounds.width / 2 - left) / width;
      const lyricBottom = lyricEnds.get(id);
      const lyric = lyricBottom || note.lyrics?.some(({text}) => text);
      if (lyricBottom) entry.row.bottom = Math.max(entry.row.bottom, (lyricBottom + 5 - top) / height);
      entry.bar.points.push([note.onset, x, lyric ? 2 : note.rest ? 0 : 1]);
    }
  }
  return [...systems.values()].map(({bars: rowBars, ...row}) => ({...row, bars: [...rowBars.values()]}));
}

const PAGE_WIDTH = 210;
const PAGE_HEIGHT = 297;
const PAGE_TOP = 6;
const PAGE_SIDE = 6;
const PAGE_BOTTOM = 15;
const STRIP_GAP = 2.5;
const CONTENT_WIDTH = PAGE_WIDTH - PAGE_SIDE * 2;
const CONTENT_HEIGHT = PAGE_HEIGHT - PAGE_TOP - PAGE_BOTTOM - 0.5;

function packStrips(destination, windows, stripsFor) {
  const pages = [];
  let current = null;
  let used = 0;
  const freshPage = () => {
    current = document.createElement("div");
    current.className = "engraved-page";
    current.style.display = "flex";
    current.style.flexDirection = "column";
    current.style.padding = `${PAGE_TOP}mm ${PAGE_SIDE}mm ${PAGE_BOTTOM}mm`;
    current.style.boxSizing = "border-box";
    destination.append(current);
    pages.push(current);
    used = 0;
    return current;
  };
  const place = (strip) => {
    if (strip.pageElement) {
      current = null;
      used = 0;
      strip.pageElement.style.padding = `${PAGE_TOP}mm ${PAGE_SIDE}mm ${PAGE_BOTTOM}mm`;
      strip.pageElement.style.boxSizing = "border-box";
      pages.push(strip.pageElement);
      destination.append(strip.pageElement);
      return pages.length;
    }
    let height = CONTENT_WIDTH * strip.height;
    let squeezed = false;
    if (height > CONTENT_HEIGHT) {
      height = CONTENT_HEIGHT;
      squeezed = true;
    }
    const need = used > 0 ? STRIP_GAP + height : height;
    if (!current || used + need > CONTENT_HEIGHT) freshPage();
    const block = document.createElement("div");
    block.className = "engraved-strip";
    block.dataset.stripHeight = height.toFixed(3);
    block.style.width = "100%";
    block.style.overflow = "hidden";
    strip.svg.style.width = "100%";
    strip.svg.style.height = squeezed ? "100%" : "auto";
    if (squeezed) block.style.height = `${height}mm`;
    block.append(strip.svg);
    current.append(block);
    used += need;
    return pages.length;
  };
  for (const item of windows) {
    const strips = stripsFor(item);
    const pageMap = new Map();
    for (const strip of strips) {
      const page = place(strip);
      if (!pageMap.has(strip.page)) pageMap.set(strip.page, page);
    }
    item.localToFinal = pageMap;
  }
  for (const [index, page] of pages.entries()) {
    const blocks = [...page.querySelectorAll(":scope > .engraved-strip")];
    if (!blocks.length) continue;
    const heights = blocks.map((block) => parseFloat(block.dataset.stripHeight) || 0);
    const layout = distributeStrips(heights, CONTENT_HEIGHT, {
      baseGap: STRIP_GAP, headerPage: index === 0,
    });
    blocks.forEach((block, offset) => {
      block.style.marginTop = `${(offset === 0 ? layout.before : layout.gaps[offset - 1]).toFixed(2)}mm`;
    });
  }
  return pages;
}

async function printScore() {
  const {index, title, visibleStaves, cursor, hideEmptyStaves} = await read("./input.json", "json");
  document.title = title || index.header?.title || "";
  const destination = document.getElementById("notation");
  const totalStaves = index.parts.reduce((sum, part) => sum + part.staves, 0);
  const hideEmpty = Boolean(hideEmptyStaves) || totalStaves > 20;
  const selected = visibleStaves?.length ? new Set(visibleStaves) : null;
  const windows = scoreWindows(index, {visibleStaves: selected, hideEmpty});
  if (!windows.length) throw new Error("曲谱没有小节");
  await document.fonts.ready;
  const findings = [];
  const systems = [];
  const renderings = [];
  const staging = document.createElement("div");
  staging.style.cssText = "position:absolute;left:-10000px;top:0;visibility:hidden;pointer-events:none";
  document.body.append(staging);
  const jobs = [];
  for (const {start, count, staves} of windows) {
    const bounds = `${start}/${count}`;
    const [xml, {spans}] = await Promise.all([
      read(`./projection/${bounds}`, "text"),
      read(`./spans/${bounds}`, "json"),
    ]);
    const host = document.createElement("div");
    staging.append(host);
    const rendering = await drawScorePages(host, {xml, index, notes: indexNotes(index, start, count), start, count, spans, title,
      visibleStaves: staves, partNames: hideEmpty || start === 0});
    const issues = rendering.audit();
    const strips = splitEngravedSystems(rendering.pages, rendering.staffCount);
    host.remove();
    jobs.push({start, issues, strips});
    if (cursor) renderings.push(rendering);
  }
  staging.remove();
  const packHost = document.createElement("div");
  packHost.style.cssText = "position:absolute;left:-10000px;top:0;visibility:hidden;pointer-events:none";
  document.body.append(packHost);
  const finalPages = packStrips(packHost, jobs, (job) => job.strips);
  for (const [index, page] of finalPages.entries()) {
    const number = document.createElement("div");
    number.className = "page-number";
    number.textContent = `${index + 1} / ${finalPages.length}`;
    page.append(number);
  }
  for (const page of finalPages) destination.append(page);
  packHost.remove();
  for (const job of jobs) {
    for (const issue of job.issues) {
      const page = issue.page ? job.localToFinal?.get(issue.page) ?? issue.page : null;
      findings.push({...issue, page, windowStart: job.start});
    }
  }
  await document.fonts.ready;
  const pageMap = new Map([...destination.querySelectorAll(".engraved-page")].map((page, offset) => {
    const bounds = page.getBoundingClientRect();
    return [page, {number: offset + 1, bounds}];
  }));
  for (const rendering of renderings) systems.push(...cursorGeometry(rendering, pageMap));
  globalThis.printEngravingFindings = findings;
  globalThis.printCursorSystems = systems;
}

printScore().then(() => {
  document.body.dataset.printPages = document.querySelectorAll(".engraved-page").length;
  document.body.dataset.printStatus = "ready";
}).catch((error) => {
  document.body.dataset.printError = String(error?.message || error);
  document.body.dataset.printStatus = "error";
});
