export const dynamicSign = /^(?:p{1,6}|f{1,6}|m[pf]|[rf]?sf+[pzf]*|rfz|fp|pf|fz)$/i;
export const gradualDynamic = /^(?:(?:poco(?: a poco)?|molto)\s+)?(?:cresc(?:endo)?|dim(?:inuendo)?|decresc(?:endo)?)\.?$/i;
export const dynamicPrefix = /^(?:\([pfmszrf]+\)\s*)?(?:sub(?:ito)?\.?)$/i;
export const tempoGlyphs = ".vf-stavetempo, .vf-bpm:not(.vf-stavetempo *)";

export function moveScoreText(node, axis, pixels) {
  const matrix = node.getScreenCTM();
  const scale = axis === "x" ? matrix?.a : matrix?.d;
  if (!scale || !node.hasAttribute(axis)) return false;
  node.setAttribute(axis, Number(node.getAttribute(axis)) + pixels / scale);
  return true;
}

const baseline = (text) => new DOMPoint(0, Number(text.getAttribute("y"))).matrixTransform(text.getScreenCTM()).y;
const touches = (a, b, gap = 0) => a.left < b.right + gap && a.right > b.left - gap && a.top < b.bottom && a.bottom > b.top;

function boxAt(bounds, left, dy) {
  return {left, right: left + bounds.width, top: bounds.top + dy, bottom: bounds.bottom + dy};
}

function moveTempo(node, dx, dy) {
  const matrix = node.getScreenCTM();
  if (!matrix?.a || !matrix.d) return;
  node.setAttribute("transform", `${node.getAttribute("transform") || ""} translate(${dx / matrix.a} ${dy / matrix.d})`.trim());
}

function separateTempoAndDynamics(node, captions, pool, frame) {
  const bounds = node.getBoundingClientRect();
  const hits = pool.filter(({text}) => dynamicSign.test(text.textContent.trim()))
    .map(({text}) => text.getBoundingClientRect()).filter((box) => touches(box, bounds));
  if (!hits.length) return;
  const dy = Math.min(...hits.map((hit) => hit.top)) - bounds.bottom - 3;
  const marks = [node, ...captions.map(({text}) => text)];
  const moving = marks.map((mark) => mark.getBoundingClientRect());
  const neighbors = pool.filter(({text}) => !marks.includes(text)).map(({text}) => text.getBoundingClientRect());
  if (moving.some((box) => box.top + dy < frame.top + 12 || neighbors.some((other) => touches(boxAt(box, box.left, dy), other)))) return;
  moveTempo(node, 0, dy);
  for (const {text} of captions) moveScoreText(text, "y", dy);
}

export function arrangeDynamicPhrase(word, printed, page, obstacles) {
  const before = dynamicPrefix.test(word.label);
  const {bounds, node} = word;
  const staff = node.closest(".staffline");
  if (!staff) return false;
  const candidates = printed.filter((mark) => dynamicSign.test(mark.label) && mark.node.closest(".staffline") === staff &&
    Math.abs(mark.bounds.left - bounds.left) < bounds.height * (before ? 4 : 1.4) &&
    Math.abs(baseline(mark.node) - baseline(node)) < bounds.height * (before ? 1.45 : 0.75) &&
    (before || touches(mark.bounds, bounds, 3)));
  candidates.sort((a, b) => Math.abs(a.bounds.left - bounds.left) - Math.abs(b.bounds.left - bounds.left));
  const sign = candidates[0];
  if (!sign) return false;
  const gap = 3;
  const height = Math.min(baseline(node), baseline(sign.node));
  const wordDy = height - baseline(node);
  const signDy = height - baseline(sign.node);
  const anchoredLeft = before ? sign.bounds.left - bounds.width - gap : sign.bounds.left;
  const jointLeft = Math.min(bounds.left, sign.bounds.left);
  const firstClef = staff.querySelector(".vf-clef")?.getBoundingClientRect();
  const limit = Math.max(page.left + 12, firstClef ? firstClef.left - 2 : page.left + 12);
  const neighbors = printed.filter((item) => item !== word && item !== sign).map((item) => item.bounds);
  for (const proposed of [anchoredLeft, jointLeft]) {
    const left = Math.max(limit, proposed);
    const wordBox = boxAt(bounds, before ? left : left + sign.bounds.width + gap, wordDy);
    const signBox = boxAt(sign.bounds, before ? left + bounds.width + gap : left, signDy);
    if (Math.max(wordBox.right, signBox.right) > page.right - 12 ||
        [...neighbors, ...obstacles].some((box) => touches(box, wordBox, 1) || touches(box, signBox, 1))) continue;
    for (const [item, box, dy] of [[word, wordBox, wordDy], [sign, signBox, signDy]]) {
      moveScoreText(item.node, "x", box.left - item.bounds.left);
      moveScoreText(item.node, "y", dy);
      item.bounds = item.node.getBoundingClientRect();
    }
    return sign.node;
  }
  return false;
}

export function layoutTempoMarks(tempoMarks) {
  const groups = new Map(tempoMarks.map(({node}) => [node, []]));
  for (const {node, event} of tempoMarks) {
    const value = node.querySelector("text");
    if (!value) continue;
    const number = value.textContent.match(/^\s*=\s*(\d+(?:\.\d+)?)/)?.[1];
    if (number && event.perMinute?.match(/\d+(?:\.\d+)?/)?.[0] === number) {
      value.textContent = ` = ${event.perMinute.replace(/(\d)\s*-\s*(?=\d)/g, "$1–")}`;
    }
    const staff = node.closest(".staffline");
    if (!staff) continue;
    const bounds = node.getBoundingClientRect();
    const pool = [...staff.querySelectorAll(".vf-text:not(.lyrics) > text")].map((text) =>
      ({text, bounds: text.getBoundingClientRect()}));
    const nearby = pool.filter((item) => Math.abs(item.bounds.left - bounds.left) < bounds.height * 4 &&
      Math.abs(baseline(item.text) - baseline(value)) < bounds.height * 1.2);
    nearby.sort((a, b) => Math.abs(a.bounds.left - bounds.left) - Math.abs(b.bounds.left - bounds.left));
    const words = event.beforeMetronome ?? [];
    const captions = words.map((word) => nearby.find(({text}) => text.textContent.trim().replace(/\s+/g, " ") === word));
    const writtenOrder = captions.length > 0 && captions.every(Boolean) && new Set(captions).size === captions.length;
    const competing = writtenOrder ? captions : nearby.filter(({text, bounds: box}) =>
      /[\p{L}]{2}/u.test(text.textContent) && !dynamicSign.test(text.textContent.trim()) && touches(box, bounds));
    const frame = node.ownerSVGElement.getBoundingClientRect();
    if (!competing.length) {
      separateTempoAndDynamics(node, [], pool, frame);
      continue;
    }
    const gap = 4;
    const width = bounds.width + competing.reduce((sum, item) => sum + item.bounds.width + gap, 0);
    if (width > frame.width - 24) continue;
    const left = Math.max(frame.left + 12, Math.min(bounds.left, competing[0].bounds.left, frame.right - 12 - width));
    const y = Math.min(baseline(value), ...competing.map((item) => baseline(item.text)));
    let cursor = writtenOrder ? left : left + bounds.width + gap;
    for (const {text, bounds: box} of competing) {
      moveScoreText(text, "x", cursor - box.left);
      moveScoreText(text, "y", y - baseline(text));
      cursor += box.width + gap;
    }
    moveTempo(node, (writtenOrder ? cursor : left) - bounds.left, y - baseline(value));
    separateTempoAndDynamics(node, competing, pool, frame);
    groups.set(node, competing.map(({text}) => text));
  }
  return groups;
}
