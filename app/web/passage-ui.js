import {SVG_NS} from "./score-utils.js";

export function scoreRectangle(measures, a, b) {
  const positions = [...measures.values()].map((entry) => ({...entry, box: entry.rect.getBoundingClientRect()}));
  const at = (point) => positions.find(({box}) =>
    box.left <= point.x && point.x < box.right && box.top <= point.y && point.y < box.bottom);
  const start = at(a), end = at(b);

  if (start?.system && end?.system && start.system !== end.system) return [start.note, end.note];
  const left = Math.min(a.x, b.x), right = Math.max(a.x, b.x);
  const top = Math.min(a.y, b.y), bottom = Math.max(a.y, b.y);
  return positions.filter(({box}) => box.left < right && left < box.right &&
    box.top < bottom && top < box.bottom).map(({note}) => note);
}

function position(svg, x, y) {
  return new DOMPoint(x, y).matrixTransform(svg.getScreenCTM().inverse());
}

function elementNodes(node) {
  if (!node) return [];
  if (node.nodeType === 1 && node.ownerSVGElement) return [node];
  return [];
}

function curveEndpoints(group) {
  const path = group.querySelector("path");
  const values = path?.getAttribute("d")?.match(/-?(?:\d*\.)?\d+(?:e[+-]?\d+)?/gi)?.map(Number);
  if (!values || values.length < 8) return null;
  return {
    start: new DOMPoint(values[0], values[1]).matrixTransform(path.getScreenCTM()),
    end: new DOMPoint(values[6], values[7]).matrixTransform(path.getScreenCTM()),
  };
}

function value(fraction) {
  const [a, b = 1] = String(fraction).split("/");
  return Number(a) / Number(b);
}

export function notationSpans(spans, staffLines, noteTags, measureTags, layers) {
  const edits = new Map();
  function put(span, elements, sides, endpoints = null) {
    if (!elements.length) return;
    const svg = elements[0].ownerSVGElement;
    if (!svg || !layers.has(svg)) return;
    const bounds = elements.map((element) => element.getBoundingClientRect());
    const left = Math.min(...bounds.map((box) => box.left));
    const right = Math.max(...bounds.map((box) => box.right));
    const top = Math.min(...bounds.map((box) => box.top));
    const bottom = Math.max(...bounds.map((box) => box.bottom));
    if (right - left < 2) return;
    const layer = layers.get(svg);
    const a = position(svg, left, top);
    const b = position(svg, right, bottom);
    const hit = document.createElementNS(SVG_NS, "rect");
    hit.dataset.spanId = span.id;
    hit.dataset.spanKind = span.kind;
    hit.setAttribute("class", "span-target");
    const xs = [a.x, b.x].sort((x, y) => x - y);
    const ys = [a.y, b.y].sort((x, y) => x - y);
    hit.setAttribute("x", xs[0]);
    hit.setAttribute("y", ys[0] - 4);
    hit.setAttribute("width", xs[1] - xs[0]);
    hit.setAttribute("height", Math.max(2, ys[1] - ys[0]) + 8);
    layer.insertBefore(hit, layer.querySelector(".note-target, .accidental-target"));
    const entry = edits.get(span.id) || {span, hits: [], grips: []};
    entry.hits.push(hit);
    for (const side of sides) {
      const x = endpoints?.[side].x ?? (side === "start" ? left : right);
      const y = endpoints?.[side].y ?? (top + bottom) / 2;
      const anchor = position(svg, x, y);
      const grip = document.createElementNS(SVG_NS, "circle");
      grip.dataset.spanId = span.id;
      grip.dataset.spanSide = side;
      grip.setAttribute("class", "span-grip");
      grip.setAttribute("cx", anchor.x);
      grip.setAttribute("cy", anchor.y);
      grip.setAttribute("r", 5);
      layer.append(grip);
      entry.grips.push(grip);
    }
    edits.set(span.id, entry);
  }

  const endKey = (part, staff, bar) => [part, staff, bar].join(":");
  const slurs = new Map();
  const wedges = new Map();
  for (const span of spans) {
    const key = span.kind === "slur" ? span.start.note : endKey(span.part, span.start.staff, span.start.bar);
    const index = span.kind === "slur" ? slurs : wedges;
    if (!index.has(key)) index.set(key, []);
    index.get(key).push(span);
  }
  for (const line of staffLines) {
    for (const curve of line.GraphicalSlurs || []) {
      const from = noteTags.get(curve.slur?.StartNote);
      const to = noteTags.get(curve.slur?.EndNote);
      const candidates = (slurs.get(from?.id) || []).filter((span) => span.end.note === to?.id);
      if (candidates.length !== 1) continue;
      const elements = elementNodes(curve.SVGElement);
      const measureIndices = line.Measures?.map((measure) => measureTags.get(measure)?.measure) || [];
      const sides = [
        ...(measureIndices.includes(from.measure) ? ["start"] : []),
        ...(measureIndices.includes(to.measure) ? ["end"] : []),
      ];
      put(candidates[0], elements, sides, elements[0] ? curveEndpoints(elements[0]) : null);
    }
    for (const expression of line.AbstractExpressions || []) {
      if (!expression.Lines?.length || expression.IsVerbal) continue;
      const from = measureTags.get(expression.StartMeasure);
      if (!from) continue;
      const to = measureTags.get(expression.EndMeasure);
      const beat = expression.ContinuousDynamic?.StartMultiExpression?.Timestamp?.RealValue * 4;
      const number = expression.ContinuousDynamic?.NumberXml;
      const candidates = (wedges.get(endKey(from.partIndex, from.staff, from.measure)) || []).filter((span) =>
        Math.abs(value(span.start.at) - beat) < 0.02 &&
        (!number || Number(span.number) === number) && (!to || span.end.bar === to.measure));
      if (candidates.length !== 1) continue;
      const elements = expression.Lines.flatMap((stroke) => elementNodes(stroke.SVGElement));
      put(candidates[0], elements, [
        ...(expression.StartMeasure?.ParentStaffLine === line ? ["start"] : []),
        ...(expression.EndMeasure?.ParentStaffLine === line ? ["end"] : []),
      ]);
    }
  }
  return edits;
}
