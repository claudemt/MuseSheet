import {dynamicSign, tempoGlyphs} from "./direction-layout.js";

const lyricSelector = ".vf-text.lyrics > text, .vf-text.dash > text, text.osmd-lyrics";
const glyphSelector = [
  ".vf-notehead", ".vf-stem path", ".vf-flag", ".vf-modifiers path",
  ".vf-clef", ".vf-keysignature", ".vf-timesignature", ".vf-ledgers path",
  ".vf-modifiers text", ".vf-measure > rect[fill='none']", ".vf-text.measure-number",
  ".pedal-sign", ".opening-composer", ".vf-line",
].join(", ");

const transparent = /^(?:none|transparent|#[0-9a-f]{3}0|#[0-9a-f]{6}00)$/i;

function hasInk(node) {
  const shapes = node.matches("path, rect, polyline") ? [node] : node.querySelectorAll("path, rect, polyline, text");
  return !shapes.length || [...shapes].some((shape) =>
    !transparent.test(shape.getAttribute("fill") || "") ||
    !transparent.test(shape.getAttribute("stroke") || "none"));
}

function bounds(node, inset = 0) {
  const {left, right, top, bottom, height, width} = node.getBoundingClientRect();
  if (width <= 0 || node.closest("[visibility='hidden'], [opacity='0']") || !hasInk(node)) return null;
  if (node.dataset.inkAscent !== undefined && node.getScreenCTM()) {
    const m = node.getScreenCTM();
    const y = new DOMPoint(node.x.baseVal.getItem(0).value, node.y.baseVal.getItem(0).value).matrixTransform(m).y;
    return {left, right, top: y - Number(node.dataset.inkAscent) * m.d,
      bottom: y + Number(node.dataset.inkDescent) * m.d};
  }
  if (height <= 0) {
    const radius = Number(node.getAttribute("stroke-width")) * Math.abs(node.getScreenCTM()?.d ?? 0) / 2;
    return radius ? {left, right, top: top - radius, bottom: bottom + radius} : null;
  }
  return {left, right, top: top + height * inset, bottom: bottom - height * inset};
}

function intersects(a, b, gap = 0) {
  return a.left < b.right + gap && a.right > b.left - gap &&
    a.top < b.bottom + gap && a.bottom > b.top - gap;
}

function enclosing(boxes) {
  return {left: Math.min(...boxes.map((box) => box.left)), right: Math.max(...boxes.map((box) => box.right)),
    top: Math.min(...boxes.map((box) => box.top)), bottom: Math.max(...boxes.map((box) => box.bottom))};
}

function translate(node, dx, dy) {
  const matrix = node.parentElement?.getScreenCTM();
  if (!matrix) return;
  const inverse = matrix.inverse();
  const offset = new DOMPoint(dx, dy).matrixTransform(new DOMMatrix([inverse.a, inverse.b, inverse.c, inverse.d, 0, 0]));
  node.setAttribute("transform", `translate(${offset.x} ${offset.y}) ${node.getAttribute("transform") || ""}`.trim());
}

class ObstacleGrid {
  constructor(width) {
    this.width = width;
    this.columns = new Map();
  }

  *indices(left, right) {
    for (let x = Math.floor(left / this.width); x <= Math.floor(right / this.width); x++) yield x;
  }

  add(box, label, kind, owner) {
    const item = {box, label, kind, owner};
    for (const x of this.indices(box.left, box.right)) {
      if (!this.columns.has(x)) this.columns.set(x, []);
      this.columns.get(x).push(item);
    }
  }

  near(left, right) {
    const items = new Set();
    for (const x of this.indices(left, right)) {
      for (const item of this.columns.get(x) || []) items.add(item);
    }
    return [...items];
  }
}

function curveBoxes(shape, unit, thickness) {
  if (!shape.getTotalLength || !shape.getScreenCTM() || !hasInk(shape)) return [];
  const matrix = shape.getScreenCTM();
  const length = shape.getTotalLength();
  if (!length) return [];
  const steps = Math.max(1, Math.ceil(length * Math.abs(matrix.a) / (unit * .48)));
  let from = shape.getPointAtLength(0).matrixTransform(matrix);
  const stroke = unit * thickness;
  const boxes = [];
  for (let i = 1; i <= steps; i++) {
    const to = shape.getPointAtLength(length * i / steps).matrixTransform(matrix);
    boxes.push({left: Math.min(from.x, to.x) - stroke, right: Math.max(from.x, to.x) + stroke,
      top: Math.min(from.y, to.y) - stroke, bottom: Math.max(from.y, to.y) + stroke});
    from = to;
  }
  return boxes;
}

function addCurve(ink, shape, label, unit, thickness = .065) {
  for (const box of curveBoxes(shape, unit, thickness)) ink.add(box, label, "curve", shape);
}

function markBoxes(node, kind, unit) {
  if (kind === "wedge") {
    const strokes = node.matches("path, polyline, line") ? [node] : [...node.querySelectorAll("path, polyline, line")];
    const boxes = strokes.flatMap((stroke) => curveBoxes(stroke, unit, .065));
    if (boxes.length) return boxes;
  }
  const box = bounds(node, node.localName === "text" ? .12 : 0);
  return box ? [box] : [];
}

function shifted(box, dx, dy) {
  return {left: box.left + dx, right: box.right + dx, top: box.top + dy, bottom: box.bottom + dy};
}



export function markPlacement(boxes, limits, obstacles, unit, maxNudge, preferredSide = 0) {
  const gap = unit * .22;
  const union = enclosing(boxes);
  const floor = limits.top - union.top, ceiling = limits.bottom - union.bottom;
  let best;
  const horizontal = maxNudge ? [0, maxNudge / 2, -maxNudge / 2, maxNudge, -maxNudge] : [0];
  for (const dx of horizontal) {
    if (union.left + dx < limits.left || union.right + dx > limits.right) continue;
    const occupied = [];
    for (const box of boxes) {
      for (const obstacle of obstacles) {
        if (box.left + dx >= obstacle.right + gap || box.right + dx <= obstacle.left - gap) continue;
        const start = obstacle.top - gap - box.bottom;
        const end = obstacle.bottom + gap - box.top;
        if (end > floor && start < ceiling) occupied.push({start, end});
      }
    }
    const considerGap = (start, end) => {
      if (end < start) return;
      const dy = Math.max(start, Math.min(end, 0));
      const cost = Math.abs(dy) + Math.abs(dx) * 1.9 + (dy * preferredSide < 0 ? unit * .35 : 0);
      if (!best || cost < best.cost) best = {dx, dy, cost};
    };
    let start = floor;
    for (const interval of occupied.sort((a, b) => a.start - b.start)) {
      if (interval.start >= start) considerGap(start, Math.min(ceiling, interval.start));
      start = Math.max(start, interval.end);
      if (start > ceiling) break;
    }
    considerGap(start, ceiling);
  }
  return best;
}

function measureRows(measures) {
  const rows = new Map();
  for (const {rect, staffGroup, note, system, staffLine} of measures.values()) {
    if (!staffGroup || !system) continue;
    const box = rect.getBoundingClientRect();
    const available = rows.get(staffGroup) ?? {box, measures: [], staffLine, group: staffGroup};
    available.measures.push({box, note});
    rows.set(staffGroup, available);
  }
  return rows;
}

function lyricRows(row, unit) {
  const verses = [];
  for (const text of row.group.querySelectorAll(lyricSelector)) {
    const box = text.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    const matrix = text.getScreenCTM();
    const coordinates = text.y.baseVal;
    const baseline = matrix && coordinates.numberOfItems
      ? new DOMPoint(0, coordinates.getItem(0).value).matrixTransform(matrix).y : box.bottom;
    let verse = verses.find((verse) => Math.abs(verse.baseline - baseline) < unit * .27);
    if (!verse) {
      verse = {baseline, nodes: []};
      verses.push(verse);
    }
    verse.nodes.push(text);
  }
  for (const line of row.staffLine?.LyricLines ?? []) {
    const node = line.SVGElement;
    if (!node?.ownerSVGElement) continue;
    const bottom = node.getBoundingClientRect().bottom;
    const nearest = verses.reduce((best, verse) => !best ||
      Math.abs(verse.baseline - bottom) < Math.abs(best.baseline - bottom) ? verse : best, undefined);
    if (nearest && Math.abs(nearest.baseline - bottom) < unit) nearest.nodes.push(node);
  }
  return verses;
}

function staffOf(node, pageRows, box) {
  const group = node.closest(".staffline");
  const authored = pageRows.find((row) => row.group === group);
  if (authored) return authored;
  const middle = (box.top + box.bottom) / 2;
  return pageRows.reduce((closest, row) => !closest ||
    Math.abs(middle - row.middle) < Math.abs(middle - closest.middle) ? row : closest, undefined);
}

function markLimits(row, rows, box, frame, unit) {
  const above = (box.top + box.bottom) / 2 < row.middle;
  const index = rows.indexOf(row);
  const previous = rows[index - 1], next = rows[index + 1];
  const xPad = unit * 1.25;

  return {left: frame.left + xPad, right: frame.right - xPad, side: above ? -1 : 1,
    top: above ? Math.max(frame.top + unit * 1.4, (previous?.bottom ?? frame.top) + unit * .28) : row.bottom + unit * .25,
    bottom: above ? row.top - unit * .25 : Math.min(frame.bottom - unit * 1.4, (next?.top ?? frame.bottom) - unit * .28)};
}

export function layoutScoreMarks(container, measures, staffLines, tempoGroups, dynamicGroups, pedals, unit, move = true) {
  const allRows = measureRows(measures);
  const findings = [];
  const hairpins = staffLines.flatMap((line) => (line.AbstractExpressions ?? [])
    .filter((item) => !item.IsVerbal && item.Lines?.length)
    .map((item) => item.Lines.map((piece) => piece.SVGElement).filter((node) => node?.ownerSVGElement)));
  for (const [index, svg] of [...container.querySelectorAll(":scope > div > svg")].entries()) {
    const page = index + 1;
    const frame = svg.getBoundingClientRect();
    const rows = [...allRows.values()].filter((row) => row.group.ownerSVGElement === svg).map((row) => ({...row,
      top: row.box.top + unit * .7, bottom: row.box.bottom - unit * .7, middle: (row.box.top + row.box.bottom) / 2}))
      .sort((a, b) => a.top - b.top);
    if (!rows.length) continue;
    const ink = new ObstacleGrid(unit * 5);
    const reserved = new Set();
    const marks = [];
    const add = (nodes, kind, rank, label, nudge, staff) => {
      const unique = [...new Set(nodes)].filter((node) => node?.ownerSVGElement === svg && !reserved.has(node));
      const pairs = unique.map((node) => ({node, boxes: markBoxes(node, kind, unit)}))
        .filter(({boxes}) => boxes.length);
      if (!pairs.length) return;
      for (const {node} of pairs) reserved.add(node);
      const boxes = pairs.flatMap(({boxes}) => boxes);
      const box = enclosing(boxes);
      const row = rows.find(({group}) => group === staff) ?? staffOf(pairs[0].node, rows, box);
      marks.push({pairs, boxes, box, row, kind, rank, label, nudge, nodes: new Set(pairs.map(({node}) => node))});
    };
    for (const row of rows) for (const verse of lyricRows(row, unit)) {
      add(verse.nodes, "lyric", -1, "歌词", 0);
    }
    for (const [node, captions] of tempoGroups) add([node, ...captions], "tempo", 1, "速度", .65);
    for (const node of svg.querySelectorAll(tempoGlyphs)) add([node], "tempo", 1, "速度", .65);
    for (const [note, words] of dynamicGroups) add([note, words], "dynamic", 0, `${note.textContent} ${words.textContent}`, 1.3);
    for (const pair of hairpins) add(pair, "wedge", 3, "渐强渐弱线", 1);
    for (const {nodes, staff} of pedals) add(nodes, "pedal", 4, "踏板", 0, staff);
    for (const text of svg.querySelectorAll(".staffline .vf-text:not(.lyrics, .dash, .measure-number) > text")) {
      const name = text.textContent.trim();
      if (!name || text.closest(".vf-stavetempo, .vf-bpm")) continue;
      const dynamic = dynamicSign.test(name);
      add([text], dynamic ? "dynamic" : "direction", dynamic ? 0 : 2, name, dynamic ? 1.3 : .8);
    }
    for (const node of svg.querySelectorAll(glyphSelector)) {
      if (reserved.has(node) || node.closest(".note-hit-layer")) continue;
      const box = bounds(node, node.localName === "text" ? .12 : 0);
      if (box) ink.add(box, node.matches(".pedal-sign") ? "踏板" : "谱面记号", "glyph", node);
    }
    for (const curve of svg.querySelectorAll(".vf-stavetie path, .vf-curve path, .pedal-bracket")) {
      if (reserved.has(curve)) continue;
      addCurve(ink, curve, curve.matches(".pedal-bracket") ? "踏板线" : "连线", unit);
    }
    for (const beam of svg.querySelectorAll(".vf-beam path")) addCurve(ink, beam, "符梁", unit, .12);
    for (const text of svg.querySelectorAll(lyricSelector)) {
      if (reserved.has(text)) continue;
      const box = bounds(text, .18);
      if (box) ink.add(box, "歌词", "lyric", text);
    }

    for (const mark of marks.sort((a, b) => a.rank - b.rank || a.box.left - b.box.left)) {
      const {box, boxes, row, kind, label} = mark;
      const limits = markLimits(row, rows, box, frame, unit);
      const padding = unit * (mark.nudge + .25);
      const nearby = ink.near(box.left - padding, box.right + padding).filter(({box: obstacle, owner}) =>
        obstacle.bottom >= Math.min(limits.top, box.top) - unit && obstacle.top <= Math.max(limits.bottom, box.bottom) + unit &&
        !mark.nodes.has(owner));
      const collision = nearby.find(({box: obstacle}) => boxes.some((b) => intersects(b, obstacle, unit * .1)));
      const staffOverlap = box.top < row.bottom - unit * .35 && box.bottom > row.top + unit * .35;
      const edge = box.left < frame.left + 1 || box.right > frame.right - 1 ||
        box.top < frame.top + 1 || box.bottom > frame.bottom - 1;
      let place;
      if (move && (collision || staffOverlap || edge)) {
        place = markPlacement(boxes, limits, nearby.map((item) => item.box), unit, unit * mark.nudge, limits.side);
      }
      if (place && (place.dx || place.dy)) {
        for (const {node} of mark.pairs) translate(node, place.dx, place.dy);
      } else if (collision || staffOverlap || edge) {
        const bar = row.measures.find(({box: measure}) => measure.right >= box.left) ?? row.measures.at(-1);
        findings.push({kind: "mark_overlap", page, noteId: bar?.note.id, firstText: label,
          secondText: collision?.label || (edge ? "页边" : "谱线")});
      }
      for (const {node, boxes: before} of mark.pairs) {
        for (const extent of before) {
          const placed = place ? shifted(extent, place.dx, place.dy) : extent;
          ink.add(placed, label, kind, node);
        }
      }
    }
  }
  return findings;
}
