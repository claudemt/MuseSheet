const wedgeAnchors = new WeakMap();
const wedgeEngravers = new WeakSet();

function quarterValue(value) {
  const [numerator, denominator = 1] = value.split("/").map(Number);
  return [numerator, denominator * 4];
}

function wedgeAnchor(measure, at, side) {
  if (!measure) return undefined;
  const shape = measure.PositionAndShape;
  const duration = measure.parentSourceMeasure.Duration.RealValue;
  if (side === "end" && Math.abs(at - duration) < 1e-7) return shape.RelativePosition.x + shape.BorderRight - 0.6;
  const edge = side === "start" ? 1 : -0.8;
  const entries = (measure.staffEntries ?? [])
    .filter((entry) => entry.relInMeasureTimestamp)
    .sort((a, b) => a.relInMeasureTimestamp.RealValue - b.relInMeasureTimestamp.RealValue);
  const timestamp = (entry) => entry.relInMeasureTimestamp.RealValue;
  const offset = (entry) => entry.PositionAndShape.RelativePosition.x;
  const exact = entries.find((entry) => Math.abs(timestamp(entry) - at) < 1e-7);
  if (exact) return shape.RelativePosition.x + offset(exact) + edge;
  const before = entries.findLast((entry) => timestamp(entry) < at);
  const after = entries.find((entry) => timestamp(entry) > at);
  if (before && after) {
    const ratio = (at - timestamp(before)) / (timestamp(after) - timestamp(before));
    return shape.RelativePosition.x + offset(before) + (offset(after) - offset(before)) * ratio + edge;
  }
  if (before && duration > timestamp(before)) {
    const ratio = (at - timestamp(before)) / (duration - timestamp(before));
    return shape.RelativePosition.x + offset(before) + (shape.BorderRight - offset(before)) * ratio + edge;
  }
  return undefined;
}

function alignDrawnWedge(wedge, start, end) {
  if (!wedge || wedge.IsSoftAccent || wedge.Lines?.length !== 2) return;
  const points = [...new Set(wedge.Lines.flatMap(({Start, End}) => [Start, End]))];
  const left = Math.min(...points.map((point) => point.x));
  const right = Math.max(...points.map((point) => point.x));

  const tolerance = right - left < 2.4 && end - start >= 2.4 ? 0.5 : 4;
  const x1 = Number.isFinite(start) && Math.abs(start - left) > tolerance ? start : left;
  const x2 = Number.isFinite(end) && Math.abs(end - right) > tolerance ? end : right;
  if (x2 - x1 < 1.4 || (x1 === left && x2 === right)) return;
  for (const point of points) point.x = Math.abs(point.x - left) < 1e-7 ? x1 : x2;
  wedge.calcPsi();
}

function installWedgeEngraver(lib) {
  const prototype = lib.VexFlowMusicSheetCalculator?.prototype;
  if (!prototype?.calculateGraphicalContinuousDynamic || wedgeEngravers.has(prototype)) return;
  wedgeEngravers.add(prototype);
  const calculate = prototype.calculateGraphicalContinuousDynamic;
  prototype.calculateGraphicalContinuousDynamic = function (wedge, ...args) {
    const result = calculate.call(this, wedge, ...args);
    const anchors = wedgeAnchors.get(wedge.ContinuousDynamic);
    if (!anchors || !wedge.EndMeasure?.ParentStaffLine) return result;
    const start = wedgeAnchor(wedge.StartMeasure, anchors.start, "start");
    const end = wedgeAnchor(wedge.EndMeasure, anchors.end, "end");
    const line = wedge.EndMeasure.ParentStaffLine;
    if (line === wedge.ParentStaffLine) {
      alignDrawnWedge(wedge, start, end);
    } else {
      alignDrawnWedge(wedge, start, undefined);
      const tail = line.AbstractExpressions.findLast((item) => item.ContinuousDynamic === wedge.ContinuousDynamic);
      alignDrawnWedge(tail, undefined, end);
      if (tail?.Lines?.length === 2) tail.updateSkyBottomLine();
    }
    return result;
  };
}

function pairSlurs(lib, sheet, notes, spans) {
  if (!lib.SlurReader) return;
  const pairs = new Map();
  for (const span of spans) {
    const first = notes.get(span.start.note);
    const last = notes.get(span.end.note);
    if (!first || !last || first === last) continue;
    if (!pairs.has(first)) pairs.set(first, new Map());
    pairs.get(first).set(last, span);
  }
  for (const [first, ends] of pairs) {
    for (const slur of [...first.NoteSlurs]) {
      if (slur.StartNote !== first || ends.has(slur.EndNote)) continue;

      for (const endpoint of [first, slur.EndNote]) {
        const list = endpoint?.NoteSlurs;
        const index = list?.indexOf(slur) ?? -1;
        if (index !== -1) list.splice(index, 1);
      }
    }
    for (const [last, span] of ends) {
      if (first.NoteSlurs.some((slur) => slur.StartNote === first && slur.EndNote === last)) continue;
      const reader = new lib.SlurReader(sheet);
      const edge = (type) => {
        const values = {type, placement: span.placement};
        return {name: "slur", attributes: () => [type],
          attribute: (key) => values[key] ? {value: values[key]} : undefined};
      };
      reader.addSlur([edge("start")], first);
      reader.addSlur([edge("stop")], last);
    }
  }
}

function matchWedges(sheet, lanes, firstBar, spans) {
  for (const span of spans) {
    const staff = lanes.get(`${span.part}:${span.start.staff}`);
    const start = sheet.SourceMeasures[span.start.bar - firstBar];
    const end = sheet.SourceMeasures[span.end.bar - firstBar];
    if (staff === undefined || !start || !end) continue;
    const [sn, sd] = quarterValue(span.start.at);
    const candidates = (start.StaffLinkedExpressions[staff] || [])
      .filter((entry) => Number(span.number) === entry.StartingContinuousDynamic?.NumberXml);
    const opening = candidates.find((entry) => Math.abs(entry.Timestamp.RealValue - sn / sd) < 1e-7)
      ?? (candidates.length === 1 ? candidates[0] : undefined);
    if (!opening) continue;
    const [en, ed] = quarterValue(span.end.at);
    const dynamic = opening.StartingContinuousDynamic;
    wedgeAnchors.set(dynamic, {start: sn / sd, end: en / ed});
    const existing = dynamic.EndMultiExpression;

    if (existing?.SourceMeasureParent === end &&
        Math.abs(existing.Timestamp.RealValue - en / ed) < 1e-7 &&
        Math.abs(existing.EndOffsetFraction?.RealValue ?? 0) < 1e-7) continue;
    const timestamp = new opening.Timestamp.constructor(en, ed);
    dynamic.EndMultiExpression = new opening.constructor(end, timestamp);
    opening.EndingContinuousDynamic = dynamic;
  }
}

export function alignSpanEngraving(lib, sheet, taggedNotes, firstBar, spans) {
  if (!spans.length) return;
  const notes = new Map();
  const lanes = new Map();
  for (const {tag, source} of taggedNotes) {
    notes.set(tag.id, source);
    const staff = source.ParentStaffEntry?.ParentStaff?.idInMusicSheet;
    if (staff !== undefined) lanes.set(`${tag.note.partIndex}:${tag.note.staff}`, staff);
  }
  pairSlurs(lib, sheet, notes, spans.filter((span) => span.kind === "slur"));
  installWedgeEngraver(lib);
  matchWedges(sheet, lanes, firstBar, spans.filter((span) => span.kind === "wedge"));
}
