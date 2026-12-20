import {makeScoreView, renderNotation} from "./notation.js";

function scoreStaffPixels(index, visibleStaves) {
  const count = visibleStaves?.size ?? index.parts.reduce((total, part) => total + part.staves, 0);
  if (count === 6 && index.parts.length === 5 && index.parts.some((part) => part.staves === 2)) return 5.15;
  if (count === 2 && index.parts.length === 1) return 5.8;
  if (count >= 9 && count <= 10) return 5.2;
  return Math.min(6.2, 86 / Math.max(1, count));
}

export function distributeStrips(heights, contentHeight, {
  baseGap = 2.5, maxGap = 34, headerPage = false, headerMaxGap = 70,
} = {}) {
  const count = heights.length;
  if (!count) return {before: 0, gaps: [], after: Math.max(0, contentHeight)};
  const total = heights.reduce((sum, height) => sum + height, 0);
  const free = Math.max(0, contentHeight - total - baseGap * (count - 1));
  if (count === 1) return {before: free / 2, gaps: [], after: free / 2};
  const gap = Math.min(headerPage ? headerMaxGap : maxGap, baseGap + free / (count - 1));
  const excess = Math.max(0, free - (gap - baseGap) * (count - 1));
  return {before: excess / 2, gaps: Array.from({length: count - 1}, () => gap), after: excess / 2};
}

export function scoreWindow(index) {
  const staves = index.parts.reduce((total, part) => total + part.staves, 0);
  if (staves > 12) return 24;

  const length = scoreLength(index);
  if (length > 64 && staves <= 6 && index.parts.some((part) => part.staves === 2)) {

    if (staves === 6 && length % 96 >= 64) return 96;
    return Math.ceil(length / Math.ceil(length / 96));
  }
  return 64;
}

export function scoreLength(index) {
  return Math.max(0, ...index.parts.map((part) => part.measures.length));
}

function activeStavesByMeasure(index) {
  const total = scoreLength(index);
  const sets = Array.from({length: total}, () => new Set());
  for (const [partIndex, part] of index.parts.entries()) {
    for (const [measureIndex, measure] of part.measures.entries()) {
      if (measureIndex >= total) break;
      for (const note of measure.notes) {
        if (note.visible === false || note.rest) continue;
        sets[measureIndex].add(`${partIndex}:${note.staff}`);
      }
    }
  }
  return sets;
}

export function scoreWindows(index, {visibleStaves = null, hideEmpty = false} = {}) {
  const total = scoreLength(index);
  if (!total) return [];
  const selected = visibleStaves?.size ? new Set(visibleStaves) : null;
  if (!hideEmpty) {
    const count = scoreWindow(index);
    const windows = [];
    for (let start = 0; start < total; start += count) windows.push({start, count, staves: selected});
    return windows;
  }
  const raw = activeStavesByMeasure(index).map((active) =>
    selected ? new Set([...active].filter((key) => selected.has(key))) : active);
  const sets = raw.slice();
  let previous = null;
  for (let i = 0; i < total; i++) {
    if (sets[i].size) previous = sets[i];
    else if (previous) sets[i] = new Set(previous);
  }
  let next = null;
  for (let i = total - 1; i >= 0; i--) {
    if (sets[i].size) next = sets[i];
    else if (next) sets[i] = new Set(next);
  }
  const minBars = 6;
  const maxBars = 16;
  const windows = [];
  let start = 0;
  let active = new Set(sets[0]);
  for (let i = 1; i < total; i++) {
    const union = new Set([...active, ...sets[i]]);
    const length = i - start;
    if (length < minBars || (length < maxBars && union.size === active.size)) {
      active = union;
      continue;
    }
    windows.push({start, count: length, staves: active});
    start = i;
    active = new Set(sets[i]);
  }
  windows.push({start, count: total - start, staves: active});
  return windows;
}

function safeBBox(element) {
  try {
    const box = element.getBBox();
    if (!Number.isFinite(box.x) || !Number.isFinite(box.y)) return null;
    return box;
  } catch {
    return null;
  }
}

function nearestSystem(box, bands) {
  if (!box || (box.width === 0 && box.height === 0)) return 0;
  const center = box.y + box.height / 2;
  let best = 0;
  let bestDistance = Infinity;
  for (let i = 0; i < bands.length; i++) {
    const {top, bottom} = bands[i];
    const distance = center < top ? top - center : center > bottom ? center - bottom : 0;
    if (distance < bestDistance) {
      best = i;
      bestDistance = distance;
    }
  }
  return best;
}

export function splitEngravedSystems(pages, staffCount) {
  const strips = [];
  const ns = "http://www.w3.org/2000/svg";
  for (const [pageIndex, page] of pages.entries()) {
    const svg = page.querySelector(":scope > svg");
    if (!svg) continue;
    const viewBox = (svg.getAttribute("viewBox") || "").trim().split(/\s+/).map(Number);
    const width = viewBox[2];
    const height = viewBox[3];
    const groups = [...svg.children].filter((node) => node.matches?.("g.staffline"));
    if (!staffCount || !groups.length || groups.length % staffCount !== 0 || !Number.isFinite(width) || !Number.isFinite(height)) {
      strips.push({pageElement: page, page: pageIndex + 1});
      continue;
    }
    const count = groups.length / staffCount;
    const chunks = Array.from({length: count}, (_, i) => groups.slice(i * staffCount, (i + 1) * staffCount));
    const bands = chunks.map((chunk) => {
      let top = Infinity;
      let bottom = -Infinity;
      for (const group of chunk) {
        const box = safeBBox(group);
        if (!box) continue;
        top = Math.min(top, box.y);
        bottom = Math.max(bottom, box.y + box.height);
      }
      return {top: Number.isFinite(top) ? top : 0, bottom: Number.isFinite(bottom) ? bottom : height};
    });
    const assigned = chunks.map((chunk) => new Set(chunk));
    const members = chunks.map(() => []);
    const put = (system, item) => members[system].push(item);
    for (const [system, chunk] of chunks.entries()) for (const group of chunk) put(system, group);
    const layer = [...svg.children].find((node) => node.matches?.("g.note-hit-layer"));
    for (const child of [...svg.children]) {
      if (child === layer) continue;
      let system = assigned.findIndex((set) => set.has(child));
      if (system < 0) {
        system = nearestSystem(safeBBox(child), bands);
        put(system, child);
        const box = safeBBox(child);
        if (box && (box.width > 0 || box.height > 0)) {
          bands[system].top = Math.min(bands[system].top, box.y);
          bands[system].bottom = Math.max(bands[system].bottom, box.y + box.height);
        }
      }
    }
    if (layer) {
      for (const child of [...layer.children]) {
        put(nearestSystem(safeBBox(child), bands), {layerChild: child});
      }
    }
    const sourceWidth = parseFloat(svg.getAttribute("width")) || 794;
    for (let system = 0; system < count; system++) {
      const pad = 1.5;
      const top = Math.max(0, bands[system].top - pad);
      const bottom = Math.min(height, bands[system].bottom + pad);
      const bandHeight = Math.max(1, bottom - top);
      const stripSvg = document.createElementNS(ns, "svg");
      stripSvg.setAttribute("viewBox", `0 ${top} ${width} ${bandHeight}`);
      stripSvg.setAttribute("width", String(sourceWidth));
      stripSvg.setAttribute("height", String(sourceWidth * bandHeight / width));
      stripSvg.setAttribute("preserveAspectRatio", "xMidYMid meet");
      stripSvg.style.overflow = "hidden";
      let targetLayer = null;
      for (const item of members[system]) {
        if (item.layerChild) {
          if (!targetLayer) {
            targetLayer = document.createElementNS(ns, "g");
            targetLayer.setAttribute("class", "note-hit-layer");
            stripSvg.append(targetLayer);
          }
          targetLayer.append(item.layerChild);
        } else {
          stripSvg.append(item);
        }
      }
      strips.push({svg: stripSvg, page: pageIndex + 1, height: bandHeight / width});
    }
  }
  return strips;
}

export function indexNotes(index, start, count) {
  const notes = new Map();
  for (const [partIndex, part] of index.parts.entries()) {
    for (const measure of part.measures.slice(start, start + count)) {
      for (const note of measure.notes) {
        notes.set(note.id, {...note, part: part.id, partIndex, partName: part.name,
          measure: measure.index, number: measure.number,
          group: `${part.id}\u0000${note.staff}\u0000${note.voice}`,
          directions: measure.directions || [],
          keyFifths: note.keyFifths ?? measure.keyFifths});
      }
    }
  }
  return notes;
}

export async function drawScorePages(target, {xml, index, notes, start, count, visibleStaves, spans, title, partNames = start === 0}) {
  target.classList.add("engraved-score");
  const header = start === 0 ? {...index.header, title: index.header?.title || title} : null;
  const view = makeScoreView(xml, {start, count, notes, visibleStaves, header, parts: index.parts, a4: true});
  const staffCount = visibleStaves?.size ?? index.parts.reduce((total, part) => total + part.staves, 0);
  const staffPixels = scoreStaffPixels(index, visibleStaves);
  const options = {
    zoom: staffPixels / 10, spans, header, tempos: index.tempos || [], a4: true, partNames,
  };
  let rendering = await renderNotation(target, view, options);
  if (rendering.markFindings.length) {


    const original = [...target.childNodes];
    const countCollisions = (issues) => issues.filter(({kind}) =>
      kind === "mark_overlap" || kind === "text_collision").length;
    let bestCount = countCollisions(rendering.audit());
    let best = null;
    try {
      for (const extraClearance of [0.5, 1.0, 1.5, 2.5, 4.0, 6.0]) {
        target.replaceChildren();
        const alternate = await renderNotation(target, view, {...options, extraClearance});
        const findings = alternate.audit();
        const collisions = countCollisions(findings);
        if (collisions < bestCount && !findings.some(({kind}) => kind === "ink_outside_page")) {
          bestCount = collisions;
          best = {rendering: alternate, children: [...target.childNodes]};
          if (!collisions) break;
        }
      }
    } catch (error) {
      console.warn("Unable to apply extra score clearance", error);
    }
    if (best) {
      rendering = best.rendering;
      target.replaceChildren(...best.children);
    } else {
      target.replaceChildren(...original);
    }
  }
  const pages = [...target.children].filter((node) => node.querySelector(":scope > svg"));
  if (!pages.length) throw new Error("没有可用的 A4 谱页");
  for (const page of pages) page.classList.add("engraved-page");
  return {...rendering, pages, staffCount};
}
