import {SVG_NS, quarters} from "./score-utils.js";

const epsilon = 1e-6;

const pedalGlyphs = {
  damper: ["\uE650", "Ped.", .555, .008],
  shortDamper: ["\uE651", "P", .555, .008],
  release: ["\uE655", "Pedal release", .45, 0],
  sostenuto: ["\uE659", "Sost.", .591, .015],
  shortSostenuto: ["\uE65A", "S", .591, .015],
};


export function collectPedals(part, index, start, staves) {
  const lanes = new Map();
  if (!index || !part.querySelector("direction-type > pedal")) return [];
  let divisions = 1;
  for (const [i, measure] of [...part.querySelectorAll(":scope > measure")].entries()) {
    const bar = index.measures[start + i];
    if (!bar) continue;
    let cursor = 0;
    for (const e of [...measure.children]) {
      if (e.localName === "attributes") divisions = Number(e.querySelector("divisions")?.textContent) || divisions;
      if (e.localName === "direction") {
        const staff = Number(e.querySelector("staff")?.textContent || 1);
        if (staves && !staves.has(staff)) continue;
        const at = quarters(bar.start) + cursor + Number(e.querySelector("offset")?.textContent || 0) / divisions;
        for (const mark of e.querySelectorAll("direction-type > pedal")) {
          const type = mark.getAttribute("type");
          const key = staff + ":" + (mark.getAttribute("number") || "1");
          if (!lanes.has(key)) lanes.set(key, {index, staff, events: []});
          const line = mark.getAttribute("line") === "yes";
          const sign = mark.getAttribute("sign");
          lanes.get(key).events.push({
            at, type, line, sign: sign === null ? !line : sign === "yes",
            abbreviated: mark.getAttribute("abbreviated") === "yes",
            inherited: e.hasAttribute("data-pedal-resumed"), hidden: e.getAttribute("print-object") === "no",
          });
          const group = mark.parentElement;
          mark.remove();
          if (!group.children.length) group.remove();
        }
        if (!e.querySelector("direction-type, sound")) e.remove();
      } else if (e.localName === "backup" || e.localName === "forward" ||
                 (e.localName === "note" && !e.querySelector("grace, chord"))) {
        cursor += (e.localName === "backup" ? -1 : 1) * Number(e.querySelector("duration")?.textContent || 0) / divisions;
      }
    }
  }
  return [...lanes.values()];
}

function pedalRuns(events) {
  const runs = [];
  let run;
  for (const event of [...events].sort((a, b) => a.at - b.at)) {
    const {type, at} = event;
    if (type === "change") {
      if (run?.line && !event.hidden) run.changes.push(event);
    } else if (type === "stop" || type === "discontinue") {
      if (run) {
        run.end = at;
        run.release = type === "stop" && !event.hidden && (run.line || event.sign);
        run = undefined;
      }
    } else if (type === "start" || type === "sostenuto" || type === "resume") {
      if (run) run.end = at;
      run = {...event, end: Infinity, changes: [], release: false};
      runs.push(run);
    }
  }
  return runs;
}

function pedalSign(svg, [glyph, label, ascent, descent], x, y, unit) {
  const sign = document.createElementNS(SVG_NS, "text");
  sign.setAttribute("x", x);
  sign.setAttribute("y", y);
  sign.setAttribute("font-size", unit * 4);
  sign.setAttribute("font-family", "Bravura");
  sign.setAttribute("aria-label", label);
  sign.setAttribute("class", "pedal-sign");
  sign.dataset.inkAscent = ascent * 4 * unit;
  sign.dataset.inkDescent = descent * 4 * unit;
  sign.textContent = glyph;
  svg.append(sign);
  return sign;
}

function startGlyph(run) {
  if (run.type === "sostenuto") return run.abbreviated ? pedalGlyphs.shortSostenuto : pedalGlyphs.sostenuto;
  return run.abbreviated ? pedalGlyphs.shortDamper : pedalGlyphs.damper;
}

function anchor(bar, time) {
  const points = [...bar.columns].sort(([a], [b]) => a - b);
  if (!points.length) return bar.left + (bar.right - bar.left) * (time - bar.start) / (bar.end - bar.start || 1);
  points.push([bar.end, bar.right]);
  let [a, x] = points[0];
  if (time <= a + epsilon) return x;
  for (const [b, y] of points.slice(1)) {
    if (b >= time - epsilon) return x + (y - x) * (time - a) / (b - a);
    [a, x] = [b, y];
  }
  return bar.right;
}

function drawRow(bars, runs, unit, obstacles) {
  const first = bars[0], last = bars.at(-1);
  const {svg, bottom} = first;
  const x = (at) => anchor(bars.find((b) => b.end > at + epsilon) || last, at);
  const segments = [];
  const signs = [];
  const addSign = (at, label, includeEnd = false) => {
    if (at >= first.start - epsilon && (at < last.end - epsilon || (includeEnd && at <= last.end + epsilon))) {
      signs.push({x: x(at), label});
    }
  };
  for (const run of runs) {
    const freshPress = !run.hidden && !run.inherited && run.type !== "resume";
    if (!run.line) {
      if (freshPress && run.sign) addSign(run.at, startGlyph(run));
      if (run.release && (run.end > first.start + epsilon || run.at >= first.start - epsilon)) {
        addSign(run.end, pedalGlyphs.release, true);
      }
      continue;
    }
    if (run.hidden) continue;
    if (run.end <= first.start + epsilon || run.at >= last.end - epsilon) continue;
    const begins = run.at >= first.start - epsilon;
    const ends = run.end <= last.end + epsilon;
    const left = begins ? x(run.at) : first.left;
    const right = ends ? x(run.end) - unit * .2 : last.right;
    if (right - left < unit * .35) continue;
    segments.push({run, left, right, begins: begins && freshPress, ends});
  }
  if (!segments.length && !signs.length) return [];

  let floor = bottom + .45 * unit;
  for (const box of obstacles) {
    if (box.staff && first.staffGroup && box.staff !== first.staffGroup) continue;
    if (!box.staff && (box.y > bottom + 6 * unit || box.y + box.height > bottom + 9 * unit)) continue;
    if (box.y + box.height > floor && (segments.some((s) => box.x < s.right && box.x + box.width > s.left) ||
        signs.some((s) => box.x < s.x + 2.5 * unit && box.x + box.width > s.x - unit))) {
      floor = box.y + box.height;
    }
  }
  const y = floor + (signs.length || segments.some((s) => s.begins && s.run.sign) ? 2.65 : 1.6) * unit;
  const nodes = signs.map((sign) => pedalSign(svg, sign.label, sign.x - unit * .55, y, unit));
  const packed = nodes.map((node, i) => ({node, x: signs[i].x - unit * .55,
    width: node.getComputedTextLength() + unit * .25}));
  let rightEdge = last.right + unit;
  for (const mark of [...packed].reverse()) {
    mark.x = Math.min(mark.x, rightEdge - mark.width);
    rightEdge = mark.x;
  }
  let leftEdge = first.left;
  for (const mark of packed) {
    mark.x = Math.max(leftEdge, mark.x);
    mark.node.setAttribute("x", mark.x);
    leftEdge = mark.x + mark.width;
  }
  for (const segment of segments) {
    const {run, left, begins, ends} = segment;
    let {right} = segment;
    for (const box of obstacles) {
      if (box.caption && Math.abs(box.x - right) < 1.6 * unit && box.y < y + .6 * unit &&
          box.y + box.height > y - 1.3 * unit && box.x > left + 2 * unit) {
        right = Math.min(right, box.x - .5 * unit);
      }
    }
    let from = left;
    if (begins && run.sign) {
      const sign = pedalSign(svg, startGlyph(run), left - unit * .55, y, unit);
      nodes.push(sign);
      from = Math.max(left, sign.getBBox().x + sign.getBBox().width + unit * .25);
    }
    if (from >= right) continue;
    const points = [];
    if (begins && !run.sign) points.push([left, y - unit]);
    points.push([from, y]);
    for (const {at} of run.changes) {
      if (at < first.start - epsilon || at >= last.end - epsilon) continue;
      const cx = x(at);
      const width = Math.min(unit * .58, (cx - points.at(-1)[0]) / 2, (right - cx) / 2);
      if (width > 0) points.push([cx - width, y], [cx, y - unit], [cx + width, y]);
    }
    points.push([right, y]);
    if (ends && run.release) points.push([right, y - unit]);
    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute("points", points.map((p) => p.join(",")).join(" "));
    line.setAttribute("stroke", "currentColor");
    line.setAttribute("stroke-width", .13 * unit);
    line.setAttribute("class", "pedal-bracket");
    line.setAttribute("fill", "none");
    line.setAttribute("pointer-events", "none");
    svg.append(line);
    nodes.push(line);
  }
  return nodes;
}

export function engravePedals(lanes, measures, targets, svgUnit, localRect) {
  const ink = new Map();
  const marks = [];
  for (const {index, staff, events} of lanes) {
    const rows = new Map(), bars = new Map();
    for (const {note, system, rect, staffGroup} of measures.values()) {
      if (note.part !== index.id || note.staff !== staff) continue;
      const m = index.measures[note.measure];
      const svg = rect.ownerSVGElement;
      const left = rect.x.baseVal.value;
      const bar = {svg, staffGroup, left, right: left + rect.width.baseVal.value, columns: new Map(),
        bottom: rect.y.baseVal.value + rect.height.baseVal.value - 7 * svgUnit(svg),
        start: quarters(m.start), end: quarters(m.start) + quarters(m.duration)};
      bars.set(note.measure, bar);
      if (!rows.has(system)) rows.set(system, []);
      rows.get(system).push(bar);
    }
    for (const hits of targets.values()) {
      for (const {note, box} of hits) {
        if (note.grace || note.part !== index.id || !bars.has(note.measure)) continue;
        const bar = bars.get(note.measure);
        const at = bar.start + quarters(note.onset);
        if (!note.rest || !bar.columns.has(at)) bar.columns.set(at, box.x + box.width / 2);
      }
    }
    const runs = pedalRuns(events);
    for (const row of rows.values()) {
      row.sort((a,b) => a.start - b.start);
      const svg = row[0].svg;
      if (!ink.has(svg)) ink.set(svg, [...svg.querySelectorAll("path, text, polygon, .vf-stavenote")]
        .map((el) => {
          const box = localRect(svg, el);
          if (box) box.staff = el.closest(".staffline");
          if (box && el.localName === "text") box.caption = true;
          return box;
        }).filter(Boolean));
      const nodes = drawRow(row, runs, svgUnit(svg) * 10, ink.get(svg));
      if (nodes.length) marks.push({nodes, staff: row[0].staffGroup});
    }
  }
  return marks;
}
