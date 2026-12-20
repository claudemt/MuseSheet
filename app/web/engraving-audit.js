import {dynamicPrefix, dynamicSign, gradualDynamic, tempoGlyphs} from "./direction-layout.js";

const round = (value) => Math.round(value * 10) / 10;

export function auditEngraving(container, measures, spans, staffPixels, inkRatio) {
  const pages = [...container.querySelectorAll(":scope > div > svg")];
  const pageNumber = new Map(pages.map((svg, index) => [svg, index + 1]));
  const systems = new Map();
  const issues = [];
  for (const {rect, note, system} of measures.values()) {
    const svg = rect.ownerSVGElement;
    if (!system || !svg) continue;
    const current = systems.get(system) ?? {page: pageNumber.get(svg), first: note.measure, last: note.measure};
    current.first = Math.min(current.first, note.measure);
    current.last = Math.max(current.last, note.measure);
    systems.set(system, current);
  }
  const rightByPage = new Map();
  for (const [system, bounds] of systems) {
    const staves = system.StaffLines.flatMap((line) => line.Measures.map((measure) => measure.stave).filter(Boolean));
    const right = Math.max(0, ...staves.map((stave) => stave.getX() + stave.getWidth())) * staffPixels / 10;
    bounds.right = right;
    rightByPage.set(bounds.page, Math.max(rightByPage.get(bounds.page) ?? 0, right));
  }
  for (const {page, right, first, last} of systems.values()) {
    const delta = rightByPage.get(page) - right;
    if (delta > Math.max(10, staffPixels * 2)) issues.push({kind: "system_right_edge", page, first, last, delta: round(delta)});
  }
  const adjacent = (hit, bounds) => {
    const margin = staffPixels * 1.2;
    const result = {left: false, right: false};
    for (const node of hit.ownerSVGElement.querySelectorAll("text")) {
      if (!dynamicSign.test(node.textContent.trim())) continue;
      const box = node.getBoundingClientRect();
      const overlap = Math.min(bounds.bottom, box.bottom) - Math.max(bounds.top, box.top);
      if (!box.width || overlap < Math.min(bounds.height, box.height) * 0.35) continue;
      if (box.right <= bounds.left + 0.5 && bounds.left - box.right <= margin) result.left = true;
      if (box.left >= bounds.right - 0.5 && box.left - bounds.right <= margin) result.right = true;
    }
    return result;
  };
  for (const {span, hits, grips} of spans.values()) {
    if (span.kind !== "wedge" || hits.length !== 1 || grips.length !== 2) continue;
    const [hit] = hits;
    const bounds = hit.getBoundingClientRect();
    const width = bounds.width;
    if (width >= staffPixels * 1.6) continue;

    const {left, right} = adjacent(hit, bounds);
    const measure = span.start.bar === span.end.bar && [...measures.values()].find(({note}) =>
      note.partIndex === span.part && note.staff === span.start.staff && note.measure === span.start.bar);
    let atBarline = false;
    let atStart = false;
    if (measure) {
      const box = measure.rect.getBoundingClientRect();
      atBarline = bounds.right >= box.right - staffPixels * 0.9;
      atStart = bounds.left <= box.left + staffPixels * 0.9;
    }
    if ((left && right) || (left && atBarline) || (right && atStart)) continue;
    issues.push({kind: "short_engraved_wedge", page: pageNumber.get(hit.ownerSVGElement), part: span.part,
      staff: span.start.staff, first: span.start.bar, last: span.end.bar, width: round(width)});
  }
  for (const [svg, page] of pageNumber) {
    const texts = [...svg.querySelectorAll(`.vf-text > text, text.osmd-lyrics, .opening-expression, .opening-composer, ${tempoGlyphs}`)]
      .filter((node) => node.textContent.trim());
    for (const type of ["lyrics", "words"]) {
      const candidates = texts.filter((node) => Boolean(node.closest(".lyrics, .osmd-lyrics")) === (type === "lyrics"))
        .map((node) => ({label: node.textContent.trim(), bounds: node.getBoundingClientRect(),
          tempo: node.matches(tempoGlyphs), id: node.dataset.lyricId}))
        .filter(({bounds}) => bounds.width > 0 && bounds.height > 0)
        .sort((a, b) => a.bounds.left - b.bounds.left);
      for (const [index, a] of candidates.entries()) {
        for (let i = index + 1; i < candidates.length && candidates[i].bounds.left < a.bounds.right - 2; i++) {
          const b = candidates[i];
          const width = Math.min(a.bounds.right, b.bounds.right) - b.bounds.left;
          const height = Math.min(a.bounds.bottom, b.bounds.bottom) - Math.max(a.bounds.top, b.bounds.top);
          const phrase = (x, y) => dynamicSign.test(x.label) && (gradualDynamic.test(y.label) || dynamicPrefix.test(y.label));
          const mixed = a.tempo || b.tempo || phrase(a, b) || phrase(b, a);
          if (width < (mixed ? 2.5 : 3) || height < Math.max(2.5, Math.min(a.bounds.height, b.bounds.height) * (mixed ? 0.3 : 0.65))) continue;
          const frame = svg.getBoundingClientRect();
          issues.push({kind: "text_collision", page, type, firstText: a.label, secondText: b.label,
            x: round(b.bounds.left - frame.left), y: round(Math.max(a.bounds.top, b.bounds.top) - frame.top),
            ...(b.id || a.id ? {noteId: b.id || a.id} : {})});
        }
      }
    }
  }
  if (inkRatio > 1.005) issues.push({kind: "ink_outside_page", ratio: round(inkRatio * 100) / 100});
  return issues;
}
