const rulesPairs = new WeakMap();
const installed = new WeakSet();
const pianoName = /^(?:(?:grand|acoustic)\s+)?piano(?:\s*\d|\b)|^pno\.?($|\s|\()|^钢琴/i;
const rightHand = /(?:\b(?:r\.?h\.?|right\s+hand)\b|右手)/i;
const leftHand = /(?:\b(?:l\.?h\.?|left\s+hand)\b|左手)/i;

export function readPianoStaves(root, indexedParts = []) {
  const byId = new Map(indexedParts.map((part) => [part.id, part]));
  const parts = new Map([...root.querySelectorAll(":scope > part")].map((part) => [part.getAttribute("id"), part]));
  const instruments = [];
  const opened = new Map();
  const braces = new Set();
  for (const item of root.querySelector(":scope > part-list")?.children ?? []) {
    if (item.localName === "part-group") {
      const number = item.getAttribute("number") || "1";
      if (item.getAttribute("type") === "start") {
        opened.set(number, {members: [], brace: item.querySelector("group-symbol")?.textContent.trim() === "brace"});
      } else {
        const group = opened.get(number);
        if (group?.brace && group.members.length === 2) braces.add(group.members.join(":"));
        opened.delete(number);
      }
      continue;
    }
    if (item.localName !== "score-part") continue;
    const id = item.getAttribute("id");
    for (const group of opened.values()) group.members.push(id);
    const part = parts.get(id);
    const names = [...item.querySelectorAll("part-name, part-abbreviation, instrument-name")].map((node) => node.textContent.trim());
    const staves = byId.get(id)?.staves ?? (Number(part?.querySelector("measure > attributes > staves")?.textContent) || 1);
    const clef = byId.get(id)?.measures[0]?.clefs?.[1]?.sign ?? part?.querySelector("measure > attributes > clef > sign")?.textContent;
    instruments.push({id, names, staves, clef, piano: names.some((name) => pianoName.test(name))});
  }

  const pairs = new Map();
  for (let i = 1; i < instruments.length; i++) {
    const upper = instruments[i - 1];
    const lower = instruments[i];
    if (!(upper.piano && lower.piano && upper.staves === 1 && lower.staves === 1)) continue;
    if (!(braces.has(`${upper.id}:${lower.id}`) || upper.names.some((name) => rightHand.test(name)) ||
          lower.names.some((name) => leftHand.test(name)) || (upper.clef === "G" && lower.clef === "F"))) continue;
    pairs.set(upper.id, lower.id);
    i++;
  }
  return {pairs, piano: new Set(instruments.filter((item) => item.piano).map((item) => item.id))};
}

function pairedLines(system, pairs) {
  return system.StaffLines.slice(0, -1).flatMap((upper, i) => {
    const lower = system.StaffLines[i + 1];
    const id = upper.ParentStaff.ParentInstrument.IdString;
    return pairs?.get(id) === lower.ParentStaff.ParentInstrument.IdString ? [[upper, lower]] : [];
  });
}

export function usePianoStaves(library, sheet, rules, {pairs, piano}) {
  const visible = new Set(sheet.Instruments.map((instrument) => instrument.IdString));
  const current = new Map([...pairs].filter(([upper, lower]) => visible.has(upper) && visible.has(lower)));
  const lowerHands = new Set(current.values());
  for (const instrument of sheet.Instruments) {
    const id = instrument.IdString;
    if (!piano.has(id)) continue;
    instrument.Name = "Pno.";
    if (lowerHands.has(id)) instrument.NameLabel.print = false;
  }
  if (!current.size) return;
  const prototype = library.VexFlowMusicSystem?.prototype ?? library.MusicSystem?.prototype;
  if (!prototype?.createInstrumentBrackets || !prototype.setMusicSystemLabelsYPosition) return;
  rulesPairs.set(rules, current);
  if (installed.has(prototype)) return;
  installed.add(prototype);

  const braces = prototype.createInstrumentBrackets;
  prototype.createInstrumentBrackets = function (...args) {
    braces.apply(this, args);
    for (const [upper, lower] of pairedLines(this, rulesPairs.get(this.rules))) this.createInstrumentBracket(upper, lower);
  };
  const group = prototype.createGroupBracket;
  prototype.createGroupBracket = function (upper, lower, ...args) {
    const linked = rulesPairs.get(this.rules)?.get(upper.ParentStaff.ParentInstrument.IdString);
    if (linked === lower.ParentStaff.ParentInstrument.IdString) return;
    return group.call(this, upper, lower, ...args);
  };
  const labels = prototype.setMusicSystemLabelsYPosition;
  prototype.setMusicSystemLabelsYPosition = function () {
    labels.call(this);
    for (const [upper, lower] of pairedLines(this, rulesPairs.get(this.rules))) {
      const label = this.labels.getValue(upper.ParentStaff.ParentInstrument);
      if (!label) continue;
      label.PositionAndShape.RelativePosition.y =
        (upper.PositionAndShape.RelativePosition.y + lower.PositionAndShape.RelativePosition.y) / 2 + 2;
    }
  };
}
