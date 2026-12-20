import {SVG_NS, quarters} from "./score-utils.js";

const LABELS = {clef: "编辑谱号", tempo: "编辑速度", time: "编辑拍号"};

export function locateTempoMarks(container, measures, tempos, targets) {
  const bars = [...measures.values()];
  const tempoRows = [];
  for (const event of tempos) {
    const candidates = bars.filter(({note}) => note.measure === event.measure);
    candidates.sort((a, b) => a.note.partIndex - b.note.partIndex || a.note.staff - b.note.staff);
    if (!candidates.length) continue;
    const row = candidates[0];
    const box = row.rect.getBoundingClientRect();
    const anchors = [...targets.values()].flat().filter(({note}) => note.partIndex === row.note.partIndex &&
      note.measure === event.measure && note.staff === row.note.staff);
    anchors.sort((a, b) => Math.abs(quarters(a.note.onset) - quarters(event.at)) - Math.abs(quarters(b.note.onset) - quarters(event.at)));
    const target = anchors[0];
    tempoRows.push({event, row, box, note: target?.note || row.note,
      x: quarters(event.at) && target ? target.rect.getBoundingClientRect().left : box.left});
  }
  const marks = [];
  for (const node of container.querySelectorAll(".vf-stavetempo, .vf-bpm:not(.vf-stavetempo *)")) {
    const bounds = node.getBoundingClientRect();
    const candidates = tempoRows.filter(({row, box}) => row.rect.ownerSVGElement === node.ownerSVGElement &&
      bounds.right >= box.left - 28 && bounds.left < box.right &&
      Math.abs(box.top - bounds.bottom) < Math.max(90, box.height * 1.7));
    const cost = ({x, box}) => Math.abs(x - bounds.left) + 2 * Math.abs(box.top - bounds.bottom);
    candidates.sort((a, b) => cost(a) - cost(b));
    if (candidates[0]) marks.push({node, event: candidates[0].event, note: candidates[0].note});
  }
  return marks;
}

export function attachScoreMarks(container, measures, middle, layers, tempoMarks) {
  function hit(node, kind, note, at, bpm, tempo) {
    const svg = node.ownerSVGElement;
    const layer = layers.get(svg);
    if (!layer) return;
    const bounds = node.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    const inverse = svg.getScreenCTM().inverse();
    const first = new DOMPoint(bounds.left, bounds.top).matrixTransform(inverse);
    const last = new DOMPoint(bounds.right, bounds.bottom).matrixTransform(inverse);
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("class", "score-mark-target");
    rect.setAttribute("x", first.x - 2);
    rect.setAttribute("y", first.y - 2);
    rect.setAttribute("width", last.x - first.x + 4);
    rect.setAttribute("height", last.y - first.y + 4);
    rect.dataset.editMark = kind;
    rect.dataset.anchorId = note.id;
    rect.dataset.at = at;
    if (bpm != null) rect.dataset.bpm = bpm;
    if (tempo?.perMinute != null) rect.dataset.perMinute = tempo.perMinute;
    if (tempo?.beatUnit) rect.dataset.beatUnit = tempo.beatUnit;
    if (tempo?.dots != null) rect.dataset.dots = String(tempo.dots);
    rect.setAttribute("aria-label", LABELS[kind]);
    layer.append(rect);
  }

  const bars = [...measures.values()].map((item) => ({...item, box: item.rect.getBoundingClientRect()}));
  for (const node of container.querySelectorAll(".vf-clef, .vf-timesignature")) {
    const bounds = node.getBoundingClientRect();
    const x = (bounds.left + bounds.right) / 2;
    const y = (bounds.top + bounds.bottom) / 2;
    const candidates = bars.filter(({rect, box}) => rect.ownerSVGElement === node.ownerSVGElement &&
      box.left - 30 < x && x < box.right + 4 && Math.abs(y - (box.top + box.bottom) / 2) < box.height * 0.8);
    candidates.sort((a, b) => Math.abs(x - a.box.left) - Math.abs(x - b.box.left) +
      2 * (Math.abs(y - (a.box.top + a.box.bottom) / 2) - Math.abs(y - (b.box.top + b.box.bottom) / 2)));
    if (candidates[0]) hit(node, node.classList.contains("vf-clef") ? "clef" : "time", candidates[0].note, "0");
  }

  for (const {note, group} of middle.values()) {
    const paths = [...group.querySelectorAll(".vf-modifiers path")].filter((node) => node.getBoundingClientRect().width > 5);
    paths.sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
    if (paths[0]) hit(paths[0], "clef", note, note.onset);
  }

  for (const {node, event, note} of tempoMarks) hit(node, "tempo", note, event.at, event.bpm, event);
}
