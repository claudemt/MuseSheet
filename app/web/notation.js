import {notationSpans, scoreRectangle} from "./passage-ui.js";
import {balanceChoirSystems} from "./choir-layout.js";
import {findMisalignedVoices, joinCrossStaffBeams, useRhythmicSpacing} from "./rhythmic-spacing.js";
import {alignSpanEngraving} from "./span-engraving.js";
import {auditEngraving} from "./engraving-audit.js";
import {attachScoreMarks, locateTempoMarks} from "./mark-controls.js";
import {bindWrittenLyricTargets, trackLyricLines, useWrittenLyricEngraving} from "./lyric-engraving.js";
import {arrangeDynamicPhrase, dynamicPrefix, gradualDynamic, layoutTempoMarks, moveScoreText, tempoGlyphs} from "./direction-layout.js";
import {readPianoStaves, usePianoStaves} from "./piano-staves.js";
import {collectPedals, engravePedals} from "./pedal-engraving.js";
import {layoutScoreMarks} from "./mark-collisions.js";
import {SVG_NS} from "./score-utils.js";

const SCORE_FONT = "MuseSheet Serif";
const ATTR_ORDER = [
  "footnote", "level", "divisions", "key", "time", "staves", "part-symbol",
  "instruments", "clef", "staff-details", "transpose", "for-part",
  "directive", "measure-style",
];
const tupletRules = new WeakSet();
const tupletMeasureTypes = new WeakSet();
const compactedTuplets = new WeakSet();
let scoreFontsReady;

const direct = (node, tag) => node ? Array.from(node.children).filter((child) => child.localName === tag) : [];
const identity = (node) => [node.localName, node.getAttribute("number") || "1"].join(":");
const sharedTempoWords = /^(?:(?:poco|molto)\s+)?(?:a tempo|tempo (?:i|primo)|rit(?:en(?:uto)?|ard(?:ando)?)?|rall(?:entando)?|accel(?:erando)?|string(?:endo)?|lento|largo|andante|andantino|moderato|allegretto|allegro|vivace|presto|突慢|稍慢|渐慢|回原速|恢复原速|原速|渐快)\.?$/i;

function removeDuplicateTempoWords(root) {
  const printed = new Set();
  for (const part of direct(root, "part")) {
    let divisions = 1;
    for (const [bar, measure] of direct(part, "measure").entries()) {
      let cursor = 0;
      for (const element of [...measure.children]) {
        const name = element.localName;
        if (name === "attributes") {
          divisions = Number(direct(element, "divisions")[0]?.textContent) || divisions;
        } else if (name === "backup" || name === "forward" ||
                   (name === "note" && !direct(element, "chord").length && !direct(element, "grace").length)) {
          cursor += (name === "backup" ? -1 : 1) * (Number(direct(element, "duration")[0]?.textContent) || 0) / divisions;
        } else if (name === "direction" && element.getAttribute("print-object") !== "no") {
          const at = cursor + (Number(direct(element, "offset")[0]?.textContent) || 0) / divisions;
          const tempoDirection = Boolean(element.querySelector(":scope > direction-type > metronome")) ||
            Array.from(element.children).some((child) => child.localName === "sound" && child.hasAttribute("tempo"));
          let duplicatedTempo = false;
          for (const group of direct(element, "direction-type")) {
            for (const word of direct(group, "words")) {
              const label = word.textContent.trim().replace(/\s+/g, " ");
              if ((!tempoDirection && !sharedTempoWords.test(label)) || word.getAttribute("print-object") === "no") continue;
              const key = `${bar}:${Math.round(at * 1e6)}:${label.toLowerCase().replace(/\.$/, "")}`;
              if (printed.has(key)) {
                word.remove();
                duplicatedTempo = true;
              } else printed.add(key);
            }
            if (duplicatedTempo) {
              for (const metronome of [...direct(group, "metronome")]) metronome.remove();
            }
            if (!group.children.length) group.remove();
          }
          if (!element.querySelector(":scope > direction-type, :scope > sound")) element.remove();
        }
      }
    }
  }
}

function staffMap(visibleStaves, partIndex) {
  if (visibleStaves == null) return null;
  const prefix = `${partIndex}:`;
  const rows = [...visibleStaves].filter((key) => key.startsWith(prefix)).map((key) => Number(key.slice(prefix.length)));
  rows.sort((a, b) => a - b);
  return new Map(rows.map((staff, index) => [staff, index + 1]));
}

function keepPartGroups(root, partList) {
  if (!partList) return;
  const ids = new Set(direct(root, "part").map((part) => part.getAttribute("id")));
  const pending = new Map();
  for (const item of [...partList.children]) {
    if (item.localName === "score-part") {
      if (ids.has(item.getAttribute("id"))) {
        for (const group of pending.values()) group.count++;
      } else item.remove();
    } else if (item.localName === "part-group") {
      const number = item.getAttribute("number") || "1";
      if (item.getAttribute("type") === "start") pending.set(number, {item, count: 0});
      else {
        const group = pending.get(number);
        if (!group || group.count < 2) {
          group?.item.remove();
          item.remove();
        }
        pending.delete(number);
      }
    }
  }
}

function projectMeasureStaves(measure, staves) {
  const byStaff = (node) => staves.get(Number(direct(node, "staff")[0]?.textContent || "1"));
  const remap = (node, value) => {
    const staff = direct(node, "staff")[0];
    if (staff) staff.textContent = String(value);
  };
  const advance = (before, duration) => {
    if (!(duration > 0)) return;
    const forward = measure.ownerDocument.createElement("forward");
    const length = measure.ownerDocument.createElement("duration");
    length.textContent = String(duration);
    forward.append(length);
    measure.insertBefore(forward, before);
  };
  const keepNumbered = (node, defaultStaff) => {
    const old = node.getAttribute("number") ?? defaultStaff;
    if (old == null) return;
    const next = staves.get(Number(old));
    if (!next) node.remove();
    else if (node.hasAttribute("number")) node.setAttribute("number", next);
  };
  const items = [...measure.children];
  for (let index = 0; index < items.length; index++) {
    const node = items[index];
    if (node.localName === "note") {

      const chord = [node];
      while (items[index + 1]?.localName === "note" && direct(items[index + 1], "chord").length) {
        chord.push(items[++index]);
      }
      const visible = chord.filter(byStaff);
      for (const note of visible) remap(note, byStaff(note));
      if (visible[0] !== node) {
        const original = direct(node, "grace").length ? 0 : Number(direct(node, "duration")[0]?.textContent || "0");
        const promoted = visible[0];
        if (promoted) {
          direct(promoted, "chord")[0]?.remove();
          const length = direct(promoted, "grace").length ? 0 : Number(direct(promoted, "duration")[0]?.textContent || "0");
          advance(chord.at(-1).nextSibling, original - length);
        } else advance(node, original);
      }
      chord.filter((note) => !visible.includes(note)).forEach((note) => note.remove());
    } else if (node.localName === "attributes") {
      for (const attribute of [...node.children]) {
        if (attribute.localName === "staves") attribute.textContent = String(staves.size);
        else if (attribute.localName === "part-symbol") {
          if (staves.size === 1) attribute.remove();
          else {
            const top = Number(attribute.getAttribute("top-staff") || 1);
            const bottom = Number(attribute.getAttribute("bottom-staff") || Number.MAX_SAFE_INTEGER);
            const kept = [...staves.entries()].filter(([staff]) => staff >= top && staff <= bottom);
            if (kept.length < 2) attribute.remove();
            else {
              attribute.setAttribute("top-staff", kept[0][1]);
              attribute.setAttribute("bottom-staff", kept.at(-1)[1]);
            }
          }
        } else if (["clef", "staff-details"].includes(attribute.localName)) keepNumbered(attribute, "1");
        else if (["key", "time", "transpose", "measure-style"].includes(attribute.localName)) keepNumbered(attribute, null);
      }
    } else if (node.localName === "print") {
      direct(node, "staff-layout").forEach((layout) => keepNumbered(layout, "1"));
    } else if (direct(node, "staff").length) {
      const staff = byStaff(node);
      if (staff) remap(node, staff);
      else if (node.localName === "forward") {

        direct(node, "staff")[0]?.remove();
        direct(node, "voice")[0]?.remove();
      } else node.remove();
    }
  }
}

function lyricKey(lyric) {
  const text = direct(lyric, "text").map((node) => node.textContent.trim()).join("");
  const extend = direct(lyric, "extend")[0]?.getAttribute("type") || "";
  const syllabic = direct(lyric, "syllabic")[0]?.textContent.trim() || "";
  return [lyric.getAttribute("placement") || "", text, extend, syllabic].join("\u0001");
}

function coalesceUnderlay(rows) {
  const lanes = new Map();
  for (const {xmlNote, note} of rows) {
    for (const lyric of direct(xmlNote, "lyric")) {
      if (lyric.hasAttribute("name")) continue;
      const placement = lyric.getAttribute("placement") ?? "";
      const key = `${note.staff}:${note.voice}:${lyric.getAttribute("number") || "1"}:${placement}`;
      const lane = lanes.get(key) ?? {staff: note.staff, placement, lyrics: []};
      lane.lyrics.push({lyric, onset: note.onset});
      lanes.set(key, lane);
    }
  }
  const shown = new Map();
  for (const {staff, placement, lyrics} of lanes.values()) {
    const visibleLyrics = lyrics.filter(({lyric}) => direct(lyric, "text").some((node) => node.textContent.trim()));
    if (!visibleLyrics.length) continue;
    const contents = JSON.stringify(visibleLyrics.map(({lyric, onset}) => [onset, lyricKey(lyric)]));
    const key = `${staff}:${placement}`;
    const seen = shown.get(key) ?? new Set();
    if (seen.has(contents)) {
      for (const {lyric} of lyrics) lyric.remove();
    } else {
      seen.add(contents);
      shown.set(key, seen);
    }
  }
}

function timedLyrics(part) {
  const maps = [];
  let divisions = 1;
  for (const measure of direct(part, "measure")) {
    const map = new Map();
    let cursor = 0;
    let lastOnset = 0;
    for (const element of measure.children) {
      const name = element.localName;
      if (name === "attributes") {
        divisions = Number(direct(element, "divisions")[0]?.textContent) || divisions;
      } else if (name === "backup" || name === "forward") {
        cursor += (name === "backup" ? -1 : 1) * (Number(direct(element, "duration")[0]?.textContent) || 0);
      } else if (name === "note") {
        const duration = Number(direct(element, "duration")[0]?.textContent) || 0;
        const chord = direct(element, "chord").length > 0;
        const grace = direct(element, "grace").length > 0;
        const onset = chord ? lastOnset : cursor / divisions;
        if (!chord && !grace) {
          cursor += duration;
          lastOnset = onset;
        }
        for (const lyric of direct(element, "lyric")) {
          if (lyric.hasAttribute("name")) continue;
          if (!direct(lyric, "text").some((node) => node.textContent.trim())) continue;
          const key = `${Math.round(onset * 1e6)}:${lyricKey(lyric)}`;
          if (!map.has(key)) map.set(key, []);
          map.get(key).push(lyric);
        }
      }
    }
    maps.push(map);
  }
  return maps;
}

function collapseCondensedUnderlay(root) {
  const lyricParts = direct(root, "part").filter((part) => part.querySelector("note > lyric"));
  if (lyricParts.length !== 2) return;
  const staffCount = (part) => Math.max(1, ...direct(part, "measure").flatMap((measure) =>
    direct(measure, "attributes").map((attrs) => Number(direct(attrs, "staves")[0]?.textContent) || 1)));
  if (staffCount(lyricParts[0]) !== 1 || staffCount(lyricParts[1]) !== 1) return;
  const [upper, lower] = lyricParts.map(timedLyrics);
  if (upper.length !== lower.length) return;
  upper.forEach((upperMeasure, index) => {
    for (const [key, lyrics] of lower[index]) {
      if (upperMeasure.has(key)) for (const lyric of lyrics) lyric.remove();
    }
  });
}


function closeOctavesAtBarlines(part) {
  let previous;
  for (const measure of direct(part, "measure")) {
    if (previous) for (const node of [...measure.children]) {
      if (["note", "backup", "forward"].includes(node.localName)) break;
      const mark = node.querySelector('direction-type > octave-shift[type="stop"]');
      if (!mark || Number(node.querySelector("offset")?.textContent || 0)) continue;
      const staff = node.querySelector("staff")?.textContent || "1";
      const last = direct(previous, "note").findLast((note) => (note.querySelector("staff")?.textContent || "1") === staff);
      if (!last) continue;
      const copy = node.cloneNode(true);
      for (const child of [...copy.children]) {
        if (child.localName === "direction-type") {
          for (const item of [...child.children]) if (!item.matches('octave-shift[type="stop"]')) item.remove();
          if (!child.children.length) child.remove();
        } else if (!["staff", "voice"].includes(child.localName)) child.remove();
      }
      const group = mark.parentElement;
      mark.remove();
      if (!group.children.length) group.remove();
      if (!node.querySelector("direction-type, sound")) node.remove();
      last.after(copy);
    }
    previous = measure;
  }
}

function closeOpenWedges(part) {
  const open = new Map();
  for (const measure of direct(part, "measure")) {
    for (const direction of direct(measure, "direction")) {
      const wedge = direction.querySelector(":scope > direction-type > wedge");
      if (!wedge) continue;
      const type = wedge.getAttribute("type");
      const key = `${direction.querySelector(":scope > staff")?.textContent || "1"}:${wedge.getAttribute("number") || "1"}`;
      if (type === "stop") {
        open.delete(key);
        continue;
      }
      if (type !== "crescendo" && type !== "diminuendo") continue;
      const copy = direction.cloneNode(true);
      for (const child of [...copy.children]) {
        if (child.localName === "direction-type") {
          for (const item of [...child.children]) {
            if (item.localName !== "wedge") item.remove();
            else {
              item.setAttribute("type", "stop");
              item.removeAttribute("spread");
            }
          }
        } else if (!["staff", "voice"].includes(child.localName)) child.remove();
      }
      open.set(key, {measure, direction: copy});
    }
  }
  for (const {measure, direction} of open.values()) {
    const barline = direct(measure, "barline").at(-1);
    if (barline) measure.insertBefore(direction, barline);
    else measure.append(direction);
  }
}

export function makeScoreView(xml, {start, count, part, notes, header, parts, visibleStaves = null, a4 = false}) {
  header = header ? {...header} : header;
  const doc = new DOMParser().parseFromString(xml, "application/xml");
  if (doc.documentElement.localName !== "score-partwise" || doc.querySelector("parsererror")) {
    throw new Error("谱面预览需要有效的 score-partwise MusicXML");
  }
  const root = doc.documentElement;
  if (!direct(root, "part").some((part) => direct(part, "measure").length)) {
    throw new Error("乐谱中没有可显示的小节");
  }
  let partList = direct(root, "part-list")[0];
  if (!partList) {
    partList = doc.createElement("part-list");
    direct(root, "part").forEach((part, index) => {
      if (!part.getAttribute("id")) part.setAttribute("id", `P${index + 1}`);
      const descriptor = doc.createElement("score-part");
      descriptor.setAttribute("id", part.getAttribute("id"));
      const name = doc.createElement("part-name");
      name.textContent = part.getAttribute("id");
      descriptor.append(name);
      partList.append(descriptor);
    });
    root.insertBefore(partList, direct(root, "part")[0] ?? null);
  }

  for (const lyric of root.querySelectorAll('note > lyric[print-object="no"]')) lyric.remove();
  collapseCondensedUnderlay(root);
  const pianoStaves = readPianoStaves(root, parts);
  if (a4 && header?.title) {

    let title = direct(root, "movement-title")[0];
    if (!title) {
      title = doc.createElement("movement-title");
      const next = [...root.children].find((node) => !["work", "movement-number"].includes(node.localName));
      root.insertBefore(title, next ?? null);
    }
    title.textContent = header.title;
  }
  if ((header?.openingWords && header.openingBpm) || header?.subtitle) {
    const first = direct(direct(root, "part")[0], "measure")[0] ?? null;
    const subtitleLines = new Set(splitLines(header?.subtitle));
    for (const mark of first?.querySelectorAll('direction > direction-type > words') || []) {
      const text = mark.textContent.trim();
      const opening = header?.openingWords && header.openingBpm &&
        mark.getAttribute("halign") === "right" && text === header.openingWords;
      if (!opening && !subtitleLines.has(text)) continue;
      const group = mark.parentElement;
      const direction = group.parentElement;
      mark.remove();
      if (!group.children.length) group.remove();
      if (!direction.querySelector(":scope > direction-type, :scope > sound")) direction.remove();
    }
  }
  const noteMap = new Map();
  const pedals = [];
  const annotated = root.querySelector("note[data-musesheet-id], note[data-editor-id]");
  const reserved = new Set(Array.from(root.querySelectorAll("[color]"), (node) => node.getAttribute("color").toLowerCase()));
  let nextColor = 0x610000;
  const auxiliaryClaps = new Set(direct(partList, "score-part").filter((descriptor) =>
    descriptor.querySelector('part-name[print-object="no"]') &&
    [...descriptor.querySelectorAll("midi-unpitched")].some((pitch) => pitch.textContent.trim() === "40"))
    .map((descriptor) => descriptor.getAttribute("id")));
  direct(root, "part").forEach((node, partIndex) => {
    const staves = staffMap(visibleStaves, partIndex);
    if ((part && part !== node.getAttribute("id")) || staves?.size === 0) {
      node.remove();
      return;
    }
    const measures = direct(node, "measure");
    if (!staves && !part && auxiliaryClaps.has(node.getAttribute("id"))) {
      const window = annotated ? measures : measures.slice(start, start + count);
      if (!window.some((measure) => measure.querySelector('note:not([print-object="no"]) > unpitched'))) {
        node.remove();
        return;
      }
    }
    const oneLineStaves = new Set();
    if (!annotated) {
      const initial = measures[start];
      if (initial && start > 0) {
        const preceding = new Map();
        measures.slice(0, start).forEach((measure) =>
          direct(measure, "attributes").forEach((attrs) =>
            Array.from(attrs.children).forEach((child) => preceding.set(identity(child), child))));
        let first = direct(initial, "attributes").find((attrs) =>
          !Array.from(initial.children).slice(0, Array.from(initial.children).indexOf(attrs))
            .some((child) => child.localName === "note"));
        if (!first) {
          first = doc.createElement("attributes");
          const anchor = Array.from(initial.children).find((element) => element.localName !== "print");
          initial.insertBefore(first, anchor || null);
        }
        const defined = new Set(Array.from(first.children).map(identity));
        for (const [key, value] of preceding) {
          if (!defined.has(key) && !["footnote", "level", "measure-style", "directive"].includes(value.localName)) {
            first.append(value.cloneNode(true));
          }
        }
        for (const child of Array.from(first.children).sort(
          (a, b) => ATTR_ORDER.indexOf(a.localName) - ATTR_ORDER.indexOf(b.localName),
        )) first.append(child);
      }
    }
    measures.forEach((measure, measureIndex) => {
      if (!annotated && (measureIndex < start || measureIndex >= start + count)) {
        measure.remove();
        return;
      }
      direct(measure, "print").forEach((layout) => {
        if (!a4 && layout.getAttribute("new-page") === "yes") {
          layout.removeAttribute("new-page");
          layout.setAttribute("new-system", "yes");
        }
      });
      for (const multiple of measure.querySelectorAll("measure-style > multiple-rest")) {
        const style = multiple.parentElement;
        multiple.remove();
        if (!style.children.length) style.remove();
      }
      for (const details of measure.querySelectorAll(":scope > attributes > staff-details")) {
        const staff = Number(details.getAttribute("number") || 1);
        const lineCount = direct(details, "staff-lines")[0];
        if (lineCount?.textContent.trim() === "1") oneLineStaves.add(staff);
        else if (lineCount) oneLineStaves.delete(staff);
      }
      const lyricRows = [];
      const arpeggios = new Map();
      direct(measure, "note").forEach((xmlNote, noteIndex) => {
        const id = annotated ? xmlNote.getAttribute("data-musesheet-id") || xmlNote.getAttribute("data-editor-id")
          : `${partIndex}:${measureIndex}:${noteIndex}`;
        const note = notes.get(id);
        if (note?.rest && note.chord) {
          xmlNote.remove();
          return;
        }
        if (!note || (staves && !staves.has(note.staff)) || xmlNote.getAttribute("print-object") === "no") return;

        const percussion = direct(xmlNote, "unpitched")[0];
        if (percussion && oneLineStaves.has(note.staff) && !percussion.children.length) {

          const step = doc.createElement("display-step");
          step.textContent = "E";
          const register = doc.createElement("display-octave");
          register.textContent = "4";
          percussion.append(step, register);
        }
        const octave = xmlNote.querySelector(":scope > pitch > octave");
        if (octave && note.clefOctave) {
          octave.textContent = String(Number(octave.textContent) + note.clefOctave);
        }

        let code;
        do { code = "#" + (nextColor++).toString(16).padStart(6, "0"); } while (reserved.has(code));
        const existing = direct(xmlNote, "notehead")[0];
        const original = existing?.getAttribute("color") || xmlNote.getAttribute("color");
        const stem = direct(xmlNote, "stem")[0]?.getAttribute("color") || xmlNote.getAttribute("color");
        const arpeggio = xmlNote.querySelector("notations > arpeggiate");
        const caesura = xmlNote.querySelector(":scope > notations > articulations > caesura");
        const tagged = {id, original, stem, note, tuplet: direct(xmlNote, "time-modification").length > 0,
          arpeggio: arpeggio ? arpeggio.getAttribute("number") || "1" : null,
          caesura: caesura ? caesura.getAttribute("placement") || "above" : ""};
        if (!direct(xmlNote, "chord").length && !note.grace) {
          const beams = direct(xmlNote, "beam").map((beam) => beam.textContent.trim());
          if (beams.length) tagged.beams = beams;
        }
        if (arpeggio && !note.grace) {
          const key = `${note.staff}:${note.onset}:${tagged.arpeggio}`;
          if (!arpeggios.has(key)) arpeggios.set(key, new Map());
          const voices = arpeggios.get(key);
          if (!voices.has(note.voice)) voices.set(note.voice, []);
          voices.get(note.voice).push(arpeggio);
        }
        noteMap.set(code, tagged);
        if (!note.grace && note.lyrics?.length) lyricRows.push({xmlNote, note, tagged});
        (existing || xmlNote).setAttribute("color", code);
      });
      for (const voices of arpeggios.values()) {

        if (voices.size < 2 || ![...voices.values()].some((marks) => marks.length > 1)) continue;
        for (const marks of voices.values()) {
          if (marks.length === 1) marks[0].remove();
        }
      }
      coalesceUnderlay(lyricRows);
      for (const {xmlNote, tagged} of lyricRows) {
        for (const lyric of direct(xmlNote, "lyric")) {
          const verse = lyric.getAttribute("number") || "1";
          (tagged.printedLyrics ??= new Set()).add(verse);
          if (lyric.getAttribute("placement") === "above") (tagged.aboveLyrics ??= new Set()).add(verse);
          const edge = direct(lyric, "extend")[0]?.getAttribute("type");
          if (edge) (tagged.lyricExtensions ??= new Map()).set(verse, edge);
        }
      }
    });
    pedals.push(...collectPedals(node, parts?.[partIndex], start, staves));
    if (node.querySelector("octave-shift")) closeOctavesAtBarlines(node);
    if (node.querySelector("wedge")) closeOpenWedges(node);
    if (staves) for (const measure of direct(node, "measure")) projectMeasureStaves(measure, staves);
  });
  keepPartGroups(root, partList);
  if (a4) removeDuplicateTempoWords(root);
  return {doc, noteMap, start, pianoStaves, pedals};
}

function graphNotes(osmd) {
  return osmd.GraphicSheet.MeasureList.flatMap((measure) => (measure || []).flatMap(
    (staff) => (staff?.staffEntries || []).flatMap((entry) => {
      const voiceEntries = entry.graphicalVoiceEntries || [];
      return voiceEntries.flatMap((voice) => voice.notes || []);
    }),
  ));
}

function compactBeamTuplets(osmd) {
  const sample = osmd.GraphicSheet.MeasureList.flat().find((measure) => measure?.vftuplets);
  if (!sample) return;
  const type = Object.getPrototypeOf(sample);
  tupletRules.add(osmd.EngravingRules);
  if (tupletMeasureTypes.has(type)) return;
  tupletMeasureTypes.add(type);
  const draw = type.draw;
  type.draw = function (...args) {
    if (tupletRules.has(this.rules)) {
      for (const [voice, groups] of Object.entries(this.vftuplets || {})) {
        groups.forEach((group, index) => {
          if (group.bracketed || compactedTuplets.has(group)) return;
          const authoredPlacement = this.tuplets?.[voice]?.[index]?.[0]?.PlacementFromXml;
          const original = group.getYPosition;
          compactedTuplets.add(group);
          group.getYPosition = function () {
            const beam = this.notes[0]?.beam;
            if (!beam || this.notes.some((note) => note.beam !== beam) || this.getNestedTupletCount() !== 0) {
              return original.call(this);
            }
            const side = beam.stem_direction;
            if (![-1, 1].includes(side) || (authoredPlacement && this.location !== side)) return original.call(this);
            const pivot = beam.notes[0].getStemX();
            const y = beam.getSlopeY(this.x_pos + this.width / 2, pivot, beam.getBeamYToDraw(), beam.slope);
            if (!Number.isFinite(y)) return original.call(this);
            this.location = side;

            return y - side * Math.max(9, this.point / 3 + 2);
          };
        });
      }
    }
    return draw.apply(this, args);
  };
}

function point(svg, x, y) {
  return new DOMPoint(x, y).matrixTransform(svg.getScreenCTM().inverse());
}

function localRect(svg, element) {
  const bounds = element.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return null;
  const a = point(svg, bounds.left, bounds.top);
  const b = point(svg, bounds.right, bounds.bottom);
  return {x: a.x, y: a.y, width: b.x - a.x, height: b.y - a.y};
}

function pageInkRatio(container, footer = 0, withoutHitTargets = false) {
  let ratio = 1;
  for (const svg of container.querySelectorAll(":scope > div > svg")) {
    const frame = svg.getBoundingClientRect();
    const matrix = svg.getScreenCTM();
    if (!matrix || !frame.width || !frame.height) continue;
    const elements = withoutHitTargets ? [...svg.children].filter((child) => !child.matches(".note-hit-layer")) : [svg];
    const ink = elements.map((element) => {
      const box = element.getBBox();
      const transform = element.getScreenCTM();
      const a = new DOMPoint(box.x, box.y).matrixTransform(transform);
      const b = new DOMPoint(box.x + box.width, box.y + box.height).matrixTransform(transform);
      return {left: a.x, right: b.x, top: a.y, bottom: b.y};
    }).filter((box) => box.right > box.left && box.bottom > box.top);
    if (!ink.length) continue;
    for (const box of ink) ratio = Math.max(ratio, (box.right - frame.left) / frame.width,
      (box.bottom - frame.top + footer) / frame.height, (frame.right - box.left) / frame.width,
      (frame.bottom - box.top) / frame.height);
  }
  return ratio;
}

function splitLines(value) {
  return String(value || "").replace(/\r/g, "").split("\n").map((line) => line.trim()).filter(Boolean);
}

function renderSubtitle(container, header, a4, zoom) {
  if (!a4 || !header?.subtitle) return;
  const svg = container.querySelector(":scope > div > svg") || container.querySelector("svg");
  if (!svg) return;
  const title = splitLines(header.title)[0];
  const node = [...svg.querySelectorAll("text")].find((item) =>
    item.textContent.trim() === title && !item.closest(".staffline, .vf-stavetempo"));
  if (!node) return;
  const titleBox = node.getBoundingClientRect();
  const titleSize = parseFloat(getComputedStyle(node).fontSize) || 28;
  const size = Math.max(11, titleSize * 0.55);
  const lines = splitLines(header.subtitle);
  const x = (titleBox.left + titleBox.right) / 2;
  let y = titleBox.bottom + size * 0.9 + Math.max(3, titleSize * 0.12);
  for (const line of lines) {
    const to = point(svg, x, y);
    const text = document.createElementNS(SVG_NS, "text");
    text.setAttribute("class", "score-subtitle");
    text.setAttribute("text-anchor", "middle");
    text.setAttribute("x", to.x);
    text.setAttribute("y", to.y);
    text.setAttribute("font-size", `${size}px`);
    text.textContent = line;
    svg.append(text);
    y += size * 1.28;
  }
}

function alignOpeningWords(measures, header, a4, zoom, tempoMarks, tempoGroups) {
  const creditLines = [...splitLines(header?.composer), ...(header?.credits || []).map((line) => String(line).trim()).filter(Boolean)];
  if (!header?.openingWords && !creditLines.length) return;
  const bars = [...measures.values()];
  const lead = bars.filter(({note}) => note.measure === 0).sort((a, b) =>
    a.note.partIndex - b.note.partIndex || a.note.staff - b.note.staff)[0];
  if (!lead) return;
  const svg = lead.rect.ownerSVGElement;
  const first = lead.rect.getBoundingClientRect();
  const systemRight = Math.max(...bars.filter(({note, system}) =>
    note.partIndex === lead.note.partIndex && note.staff === lead.note.staff && system === lead.system)
    .map(({rect}) => rect.getBoundingClientRect().right));
  const right = a4 ? svg.getBoundingClientRect().right - 75 * zoom : systemRight;
  const openingTempo = tempoMarks.find(({node, event}) => node.ownerSVGElement === svg && event.measure === 0 && event.at === "0");
  const tempo = header.openingBpm && openingTempo?.node.querySelector("text");
  const baseline = tempo
    ? new DOMPoint(0, Number(tempo.getAttribute("y") || 0)).matrixTransform(tempo.getScreenCTM()).y
    : first.top - 17;
  const fontSize = tempo ? parseFloat(getComputedStyle(tempo).fontSize) : a4 ? 19 : 14;
  const place = (label, x, align, className, screenY = baseline) => {
    if (!label) return;
    const to = point(svg, x, screenY);
    const word = document.createElementNS(SVG_NS, "text");
    word.setAttribute("class", className);
    word.setAttribute("text-anchor", align);
    word.setAttribute("x", to.x);
    word.setAttribute("y", to.y);
    word.setAttribute("font-size", `${fontSize}px`);
    word.textContent = label;
    svg.append(word);
    if (align === "end") {
      const bounds = word.getBoundingClientRect();
      const neighbors = [...svg.querySelectorAll("text")].filter((item) => item !== word)
        .map((item) => item.getBoundingClientRect())
        .filter((box) => box.right > bounds.left - 4 && box.left < bounds.right + 4);
      let dy = 0;
      for (const box of neighbors.sort((a, b) => b.top - a.top)) {
        if (box.bottom > bounds.top + dy - 3 && box.top < bounds.bottom + dy + 3) dy = box.top - bounds.bottom - 4;
      }
      if (dy && bounds.top + dy > svg.getBoundingClientRect().top + 8) moveScoreText(word, "y", dy);
    }
    return word;
  };
  if (header.openingBpm) {
    const word = place(header.openingWords, tempo ? tempo.getBoundingClientRect().right + 12 : first.left,
      "start", "opening-expression");
    if (word && openingTempo) tempoGroups.get(openingTempo.node)?.push(word);
  }
  const lineHeight = fontSize * 1.28;
  let top = baseline - Math.max(0, creditLines.length - 1) * lineHeight;
  top = Math.max(top, svg.getBoundingClientRect().top + fontSize + 8);
  const credits = [];
  creditLines.forEach((label, index) => {
    const screenY = top + index * lineHeight;
    const line = place(label, right, "end", "opening-composer", screenY);
    if (!line) return;
    credits.push(line);
    if (tempo && openingTempo && Math.abs(screenY - baseline) < 1) tempoGroups.get(openingTempo.node)?.push(line);
  });
}

function textAt(label, bounds) {
  return [label, ...[bounds.left, bounds.top, bounds.width, bounds.height].map((value) => Math.round(value * 4))].join("\u0000");
}

function separateDynamicWords(labels, page, obstacles, grouped) {
  const verticalOverlap = (a, b) => Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > Math.min(a.height, b.height) * 0.6;
  for (const word of labels.filter(({label}) => gradualDynamic.test(label) || dynamicPrefix.test(label))) {
    const sign = arrangeDynamicPhrase(word, labels, page, obstacles);
    if (sign) grouped.set(sign, word.node);
    if (sign || !gradualDynamic.test(word.label)) continue;
    const {node, bounds} = word;
    const neighbors = labels.filter((other) => other !== word && verticalOverlap(bounds, other.bounds));
    const colliding = neighbors.filter(({bounds: other}) => other.left < bounds.right && other.right > bounds.left);
    if (!colliding.length) continue;
    const left = Math.min(...colliding.map(({bounds}) => bounds.left)) - bounds.width - 3;
    const right = Math.max(...colliding.map(({bounds}) => bounds.right)) + 3;
    const positions = [left, right].sort((a, b) => Math.abs(a - bounds.left) - Math.abs(b - bounds.left));
    const target = positions.find((x) => x >= page.left + 12 && x + bounds.width <= page.right - 12 &&
      neighbors.every(({bounds: other}) => x + bounds.width + 2 <= other.left || x >= other.right + 2));
    if (target !== undefined && Math.abs(target - bounds.left) < bounds.height * 3 &&
        moveScoreText(node, "x", target - bounds.left)) {
      word.bounds = node.getBoundingClientRect();
      continue;
    }

    const ceiling = Math.min(...colliding.map(({bounds}) => bounds.top)) - bounds.height - 3;
    if (ceiling >= page.top + 12 && bounds.top - ceiling < bounds.height * 2 && labels.every((other) =>
      other === word || bounds.right + 2 <= other.bounds.left || bounds.left - 2 >= other.bounds.right ||
      ceiling + bounds.height + 2 <= other.bounds.top || ceiling >= other.bounds.bottom + 2) &&
        moveScoreText(node, "y", ceiling - bounds.top)) word.bounds = node.getBoundingClientRect();
  }
}

function finishTempoLabels(container) {
  const grouped = new Map();
  const tempoWords = /(?:^|\s)(?:tempo|rit(?:en(?:uto)?|ard(?:ando)?)?|rall(?:entando)?|accel(?:erando)?|string(?:endo)?)\.?(?=\s|$)/i;
  for (const svg of container.querySelectorAll("svg")) {
    const labels = new Map();
    const printed = [];
    const boxes = [...svg.querySelectorAll('.vf-measure > rect[fill="none"][stroke-width="2"]')]
      .filter((box) => box.nextElementSibling?.nextElementSibling?.matches("text"))
      .map((box) => box.getBoundingClientRect());
    const page = svg.getBoundingClientRect();

    const localMarks = [];
    for (const text of svg.querySelectorAll("text:not(.lyrics *, .osmd-lyrics)")) {
      const match = text.textContent.trim().match(/^(div\.|unis\.|rit\.)(?:\s+\1)*$/i);
      if (!match) continue;
      const label = match[1];
      if (text.textContent.trim() !== label) text.textContent = label;
      const box = text.getBoundingClientRect();
      if (localMarks.some((other) => other.label === label && Math.abs(other.box.top - box.top) < 2 &&
          Math.abs(other.box.left - box.left) < box.width + box.height * .65)) text.remove();
      else localMarks.push({label, box});
    }
    for (const text of svg.querySelectorAll(".vf-text:not(.lyrics) > text")) {
      const label = text.textContent.trim();

      if (label === "*generated") {
        text.remove();
        continue;
      }
      const bounds = text.getBoundingClientRect();
      if (!label || !bounds.width || !bounds.height) continue;
      const copies = labels.get(label) ?? [];
      if (copies.some((other) => Math.abs(other.left - bounds.left) <= 2 && Math.abs(other.top - bounds.top) <= 2 &&
          Math.abs(other.width - bounds.width) <= 2 && Math.abs(other.height - bounds.height) <= 2)) {
        text.remove();
        continue;
      }
      copies.push(bounds);
      labels.set(label, copies);
      printed.push({node: text, label, bounds});
      if (!tempoWords.test(label)) continue;
      const collisions = boxes.filter((box) => box.right + 3 > bounds.left && box.left - 3 < bounds.right &&
        box.bottom > bounds.top && box.top < bounds.bottom);
      if (!collisions.length) continue;
      const right = Math.max(...collisions.map((box) => box.right)) + 4;
      const left = Math.min(...collisions.map((box) => box.left)) - 4 - bounds.width;
      const displacement = right + bounds.width < page.right - 12 ? right - bounds.left : left - bounds.left;
      if (moveScoreText(text, "x", displacement)) {
        printed.at(-1).bounds = text.getBoundingClientRect();
      }
    }
    const metronomes = [...svg.querySelectorAll(tempoGlyphs)].map((node) => node.getBoundingClientRect());
    const numbers = [...svg.querySelectorAll(".staffline > .vf-text > text")]
      .filter((node) => /^\d+$/.test(node.textContent.trim())).map((node) => node.getBoundingClientRect());
    const lyrics = [...svg.querySelectorAll(".vf-text.lyrics > text, text.osmd-lyrics")].map((node) => node.getBoundingClientRect());
    separateDynamicWords(printed, page, [...boxes, ...metronomes, ...numbers, ...lyrics], grouped);
  }
  return grouped;
}

function visibleLyricLabels(container) {
  const seen = new WeakMap();
  const result = [];
  for (const label of container.querySelectorAll(".vf-text.lyrics text, text.osmd-lyrics")) {
    const bounds = label.getBoundingClientRect();
    const text = label.textContent.trim();
    if (!text || !bounds.height) continue;
    const svg = label.ownerSVGElement;
    if (!seen.has(svg)) seen.set(svg, new Set());
    const key = textAt(text, bounds);
    const page = seen.get(svg);
    if (page.has(key)) label.remove();
    else {
      page.add(key);
      result.push({label, bounds});
    }
  }
  return result;
}

function separateTightLyrics(labels) {
  const rows = new Map();
  for (const entry of labels) {
    const {label, bounds} = entry;
    const svg = label.ownerSVGElement;
    if (!svg) continue;
    if (!rows.has(svg)) rows.set(svg, new Map());
    const baseline = Math.round(bounds.bottom * 2);
    const row = rows.get(svg).get(baseline) ?? [];
    row.push(entry);
    rows.get(svg).set(baseline, row);
  }
  const gap = 3;
  const shift = (entry, dx) => {
    if (!dx || !moveScoreText(entry.label, "x", dx)) return;
    entry.bounds = entry.label.getBoundingClientRect();
  };
  for (const [svg, page] of rows) {
    const frame = svg.getBoundingClientRect();
    for (const row of page.values()) {
      row.sort((a, b) => a.bounds.left - b.bounds.left);
      const clusters = [];
      for (const entry of row) {
        const last = clusters.at(-1);
        if (last && entry.bounds.left < last.at(-1).bounds.right - 0.5) last.push(entry);
        else clusters.push([entry]);
      }
      for (let index = 0; index < clusters.length; index++) {
        const cluster = clusters[index];
        if (cluster.length < 2) continue;
        const offsets = [];
        let width = 0;
        for (const {bounds} of cluster) {
          offsets.push(width);
          width += bounds.width + gap;
        }
        width -= gap;
        const starts = cluster.map(({bounds}, i) => bounds.left - offsets[i]);
        const preferred = starts.reduce((sum, value) => sum + value, 0) / starts.length;
        const leftLimit = index ? row[row.indexOf(cluster[0]) - 1].bounds.right + gap : frame.left + 4;
        const next = row[row.indexOf(cluster.at(-1)) + 1];
        const rightLimit = next ? next.bounds.left - gap : frame.right - 4;
        const minStart = leftLimit;
        const maxStart = Math.max(minStart, rightLimit - width);
        const start = Math.max(minStart, Math.min(maxStart, preferred));
        for (const [i, entry] of cluster.entries()) {
          shift(entry, start + offsets[i] - entry.bounds.left);
        }
      }
      for (let i = 1; i < row.length; i++) {
        const previous = row[i - 1];
        const current = row[i];
        const overlap = previous.bounds.right - current.bounds.left;
        if (overlap <= 0.5) continue;
        shift(current, overlap + gap);
      }
    }
  }
}

const slurDrawers = new WeakSet();
let activeSlurFindings = null;

function finitePoint(point) {
  return Number.isFinite(point?.x) && Number.isFinite(point?.y);
}

function slurControlPoints(start, end, height, above) {
  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const span = Math.hypot(dx, dy);
  if (!(span > 0.01)) return null;
  const side = above ? 1 : -1;
  const nx = dy / span * side;
  const ny = -dx / span * side;
  const bow = height * 4 / 3;
  return {
    c1: {x: start.x + dx / 3 + nx * bow, y: start.y + dy / 3 + ny * bow},
    c2: {x: start.x + dx * 2 / 3 + nx * bow, y: start.y + dy * 2 / 3 + ny * bow},
  };
}

function noteInStaffEntry(entry, note, slur, start) {
  if (!entry || !note) return false;
  if (entry.findGraphicalNoteFromNote?.(note)) return true;
  if (entry.findGraphicalNoteFromGraceNote?.(note)) return true;
  return Boolean(start && entry.findEndTieGraphicalNoteFromNoteWithStartingSlur?.(note, slur));
}

function slurLane(slur) {
  const entries = slur.staffEntries || [];
  const first = entries[0];
  const last = entries[entries.length - 1];
  const staffLine = first?.parentMeasure?.ParentStaffLine;
  if (!first || !last || !staffLine?.PositionAndShape) return null;
  const startNote = slur.slur?.StartNote;
  const endNote = slur.slur?.EndNote;
  const above = slur.placement === 0;
  const missingStart = !noteInStaffEntry(first, startNote, slur.slur, true);
  const missingEnd = !noteInStaffEntry(last, endNote, slur.slur, false);
  const shape = staffLine.PositionAndShape;

  const top = staffLine.TopLineOffset ?? 0;
  const bottom = staffLine.BottomLineOffset ?? staffLine.StaffHeight ?? 4;
  const system = staffLine.ParentMusicSystem;
  const lines = system?.StaffLines || [];
  const index = lines.indexOf(staffLine);
  const aboveNeighbor = index > 0 ? lines[index - 1] : null;
  const belowNeighbor = index >= 0 ? lines[index + 1] : null;
  const neighbor = above ? aboveNeighbor : belowNeighbor;
  const boundaryFor = (neighborLine, aboveSide) => {
    const neighborShape = neighborLine?.PositionAndShape;
    if (!neighborShape) return aboveSide ? top - 8 : bottom + 8;
    const shift = neighborShape.RelativePosition.y - shape.RelativePosition.y;
    return aboveSide
      ? shift + (neighborLine.BottomLineOffset ?? neighborLine.StaffHeight ?? 4)
      : shift + (neighborLine.TopLineOffset ?? 0);
  };
  const aboveBoundary = boundaryFor(aboveNeighbor, true);
  const belowBoundary = boundaryFor(belowNeighbor, false);
  const boundary = above ? aboveBoundary : belowBoundary;
  const gap = Math.max(0.8, Math.abs(boundary - (above ? top : bottom)));
  const margin = 0.35;
  const offset = Math.min(0.65, Math.max(0.35, gap * 0.16));
  const laneY = above ? top - offset : bottom + offset;
  const available = neighbor
    ? Math.max(0.4, above ? laneY - boundary - margin : boundary - laneY - margin)
    : Math.max(0.8, gap * 0.25);
  const maxBow = neighbor
    ? Math.max(0.4, Math.min(gap * 0.14, available * 0.3))
    : Math.max(0.4, Math.min(gap * 0.25, 1.2));
  return {above, missingStart, missingEnd, laneY, maxBow, boundary, aboveBoundary, belowBoundary, neighbor, margin};
}

function useBalancedSlurs(lib) {
  const prototype = lib.VexFlowMusicSheetDrawer?.prototype;
  if (!prototype?.drawSlur || slurDrawers.has(prototype)) return;
  slurDrawers.add(prototype);
  const drawSlur = prototype.drawSlur;
  prototype.drawSlur = function(slur, origin) {
    const startNote = slur.slur?.StartNote;
    const endNote = slur.slur?.EndNote;
    const above = slur.placement === 0;
    if (startNote && endNote && (startNote.IsGraceNote || endNote.IsGraceNote) &&
        ![slur.bezierStartControlPt, slur.bezierEndControlPt].every(finitePoint)) {

      const first = this.rules.GNote(startNote);
      const last = this.rules.GNote(endNote);
      const firstHead = first?.getNoteheadSVGs?.()[first.vfnoteIndex ?? 0];
      const lastHead = last?.getNoteheadSVGs?.()[last.vfnoteIndex ?? 0];
      const svg = firstHead?.ownerSVGElement;
      const from = svg?.getScreenCTM() && svg === lastHead?.ownerSVGElement ? localRect(svg, firstHead) : null;
      const to = from && localRect(svg, lastHead);
      if (!from || !to) return drawSlur.call(this, slur, origin);
      const edgeOffset = above ? -1.3 : 1.3;
      const boxY = (box) => box.y + (above ? 0 : box.height) + edgeOffset;
      const start = {x: from.x + from.width * 0.75, y: boxY(from)};
      const end = {x: to.x + to.width * 0.3, y: boxY(to)};
      const span = Math.hypot(end.x - start.x, end.y - start.y);
      const curve = slurControlPoints(start, end, Math.min(6, Math.max(2.5, span * 0.21)), above);
      if (!curve) return drawSlur.call(this, slur, origin);
      const edge = (thickness) => [
        {x: start.x, y: start.y - sideOffset(above, 0.1 * thickness)},
        {x: curve.c1.x, y: curve.c1.y - sideOffset(above, 0.8 * thickness)},
        {x: curve.c2.x, y: curve.c2.y - sideOffset(above, 0.8 * thickness)},
        {x: end.x, y: end.y - sideOffset(above, 0.1 * thickness)},
      ];
      slur.SVGElement = this.backend.renderCurve([...edge(0), ...edge(1.2)], true, first);
      slur.SVGElement?.setAttribute("data-grace-slur", "recovered");
      return;
    }

    const start = slur.bezierStartPt;
    const end = slur.bezierEndPt;
    const controlStart = slur.bezierStartControlPt;
    const controlEnd = slur.bezierEndControlPt;
    if (![start, end, controlStart, controlEnd].every(finitePoint) || slur.slur?.isCrossed?.()) {
      return drawSlur.call(this, slur, origin);
    }
    const ox = origin?.x ?? 0;
    const oy = origin?.y ?? 0;
    const lane = slurLane(slur);
    const geometry = lane ? [start.y, end.y, controlStart.y, controlEnd.y] : [];
    const outside = (ys) => lane && lane.above
      ? Math.min(...ys) < lane.boundary + lane.margin - 0.05
      : Math.max(...ys) > lane.boundary - lane.margin + 0.05;
    const unsafe = lane && (lane.missingStart || lane.missingEnd || (lane.neighbor && outside(geometry)));
    let outerLocal;
    if (unsafe) {
      const from = {x: start.x, y: lane.laneY};
      const to = {x: end.x, y: lane.laneY};
      const dx = to.x - from.x;
      const span = Math.abs(dx);
      if (!(span > 0.01)) return drawSlur.call(this, slur, origin);
      const minimum = Math.min(1.5, Math.max(0.35, span * 0.045));
      let bow = Math.max(minimum, span * 0.072);
      bow = Math.min(bow, lane.maxBow);
      const curve = slurControlPoints(from, to, bow, lane.above);
      if (!curve) return drawSlur.call(this, slur, origin);
      outerLocal = [from, curve.c1, curve.c2, to];
    } else {
      outerLocal = [start, controlStart, controlEnd, end];
    }
    const side = above ? 1 : -1;
    const thickness = [0.05, 0.3, 0.3, 0.05];
    const outer = outerLocal.map((point) => this.applyScreenTransformation({x: point.x + ox, y: point.y + oy}));
    const inner = outerLocal.map((point, index) =>
      this.applyScreenTransformation({x: point.x + ox, y: point.y - side * thickness[index] + oy}));
    if (activeSlurFindings && lane?.neighbor) {
      const local = outerLocal.map((point) => point.y);
      if (outside(local)) {
        const firstEntry = slur.staffEntries?.[0];
        const lastEntry = slur.staffEntries?.at(-1);
        activeSlurFindings.push({
          kind: "slur_crossing_staff",
          above,
          part: firstEntry?.parentMeasure?.parentSourceMeasure?.ParentPart?.Id
            ?? firstEntry?.parentMeasure?.ParentStaffLine?.ParentMusicSystem?.ParentMusicSheet?.Id,
          measure: firstEntry?.parentMeasure?.parentSourceMeasure?.MeasureNumber,
          lastMeasure: lastEntry?.parentMeasure?.parentSourceMeasure?.MeasureNumber,
          message: "连音线越过相邻谱表",
        });
      }
    }
    const group = this.backend.renderCurve([...outer, ...inner], true, this.rules.GNote(startNote));
    slur.SVGElement = group;
    if (group) {
      group.setAttribute("data-balanced-slur", "true");
      group.setAttribute("data-slur-side", above ? "above" : "below");
      if (lane) {
        const mapY = (localY) => this.applyScreenTransformation({x: start.x + ox, y: localY + oy}).y;
        const unit = Math.abs(mapY(1) - mapY(0));
        if (Number.isFinite(unit) && unit > 0) {
          group.setAttribute("data-slur-unit", unit.toFixed(4));
          group.setAttribute("data-slur-above-boundary", mapY(lane.aboveBoundary).toFixed(4));
          group.setAttribute("data-slur-below-boundary", mapY(lane.belowBoundary).toFixed(4));
          group.setAttribute("data-slur-margin", (lane.margin * unit).toFixed(4));
        }
      }
    }
  };
}

const slurInkSelector = [
  ".vf-notehead", ".vf-stem path", ".vf-beam path", ".vf-flag path", ".vf-flag",
  ".vf-ledgers path", ".vf-modifiers path", ".vf-modifiers text", ".vf-articulation", ".vf-dots",
  ".vf-accidental",
].join(", ");

function parseSlurPath(d) {
  const values = d?.match(/-?\d*\.?\d+(?:e[-+]?\d+)?/gi)?.map(Number);
  if (!values || values.length < 16) return null;
  const point = (index) => ({x: values[index * 2], y: values[index * 2 + 1]});
  return {
    outer: [point(0), point(1), point(2), point(3)],
    inner: [point(7), point(6), point(5), point(4)],
  };
}

function serializeSlurPath(outer, inner) {
  const fmt = (point) => `${point.x.toFixed(2)} ${point.y.toFixed(2)}`;
  return `M${fmt(outer[0])}C${fmt(outer[1])},${fmt(outer[2])},${fmt(outer[3])}` +
    `L${fmt(inner[3])}C${fmt(inner[2])},${fmt(inner[1])},${fmt(inner[0])}Z`;
}

function cubicPoint(p0, p1, p2, p3, t) {
  const u = 1 - t;
  const a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
  return {x: a * p0.x + b * p1.x + c * p2.x + d * p3.x,
    y: a * p0.y + b * p1.y + c * p2.y + d * p3.y};
}

function slurSamples(outer, inner, steps = 32) {
  const points = [];
  for (const curve of [outer, inner]) {
    for (let i = 1; i < steps; i++) {
      points.push(cubicPoint(curve[0], curve[1], curve[2], curve[3], i / steps));
    }
  }
  return points;
}

function insideAny(point, obstacles) {
  for (const box of obstacles) {
    if (point.x > box.left && point.x < box.right && point.y > box.top && point.y < box.bottom) return true;
  }
  return false;
}

function countSlurHits(points, obstacles) {
  let hits = 0;
  for (const point of points) if (insideAny(point, obstacles)) hits++;
  return hits;
}

function routeSlurs(container) {
  const thickness = [0.05, 0.3, 0.3, 0.05];
  const steps = 64;
  const solveShape = (baseOuter, baseInner, obstacles, aboveSide, boundary, margin, unit) => {
    const samples = [];
    for (const curve of [baseOuter, baseInner]) {
      for (let i = 1; i < steps; i++) {
        const t = i / steps;
        const point = cubicPoint(curve[0], curve[1], curve[2], curve[3], t);
        let need = 0;
        let top = Infinity, bottom = -Infinity;
        for (const box of obstacles) {
          if (point.x > box.left && point.x < box.right) {
            if (box.top < top) top = box.top;
            if (box.bottom > bottom) bottom = box.bottom;
          }
        }
        if (top !== Infinity) {
          const required = aboveSide ? point.y - top : bottom - point.y;
          if (required > need) need = required;
        }
        const budget = aboveSide ? point.y - (boundary + margin) : (boundary - margin) - point.y;
        const u = 1 - t;
        samples.push({c1: 3 * u * u * t, c2: 3 * u * t * t, need, budget});
      }
    }
    if (samples.some((sample) => sample.budget < 0)) return null;
    const buffer = unit * .05;
    const maxD = unit * 30;
    const step = unit * .05;
    let best = null, bestCost = Infinity;
    for (let d1 = 0; d1 <= maxD + 1e-6; d1 += step) {
      let lower = 0, upper = Infinity, valid = true;
      for (const sample of samples) {
        const q1 = sample.c1 * d1;
        if (sample.need + buffer > q1 + 1e-7) {
          if (sample.c2 < 1e-9) {
            valid = false;
            break;
          }
          const required = (sample.need + buffer - q1) / sample.c2;
          if (required > lower) lower = required;
        }
        if (q1 > sample.budget + 1e-7) {
          valid = false;
          break;
        }
        if (sample.c2 >= 1e-9) {
          const limit = (sample.budget - q1) / sample.c2;
          if (limit < upper) upper = limit;
        } else if (sample.budget < 0) {
          valid = false;
          break;
        }
      }
      if (!valid || lower > upper + 1e-7) continue;
      const d2 = Math.max(0, lower);
      if (d2 > upper + 1e-7) continue;
      const cost = d1 + d2;
      if (cost < bestCost - 1e-6) {
        bestCost = cost;
        best = {d1, d2};
        if (cost <= 1e-6) break;
      }
    }
    if (!best) return null;
    const dir = aboveSide ? -1 : 1;
    const lift = (curve) => curve.map((point, index) => index === 1
      ? {x: point.x, y: point.y + dir * best.d1}
      : index === 2 ? {x: point.x, y: point.y + dir * best.d2} : point);
    return {outer: lift(baseOuter), inner: lift(baseInner), side: aboveSide ? "above" : "below", cost: bestCost};
  };
  for (const svg of container.querySelectorAll("svg")) {
    const groups = [...svg.querySelectorAll(".vf-curve")]
      .filter((group) => group.id?.endsWith("-slur") || group.hasAttribute("data-balanced-slur"));
    if (!groups.length) continue;
    const obstacleCache = new Map();
    const staffObstacles = (staffline) => {
      if (obstacleCache.has(staffline)) return obstacleCache.get(staffline);
      const boxes = [];
      for (const node of staffline.querySelectorAll(slurInkSelector)) {
        if (node.closest(".note-hit-layer")) continue;
        const rect = node.getBoundingClientRect();
        if (rect.width <= .3 || rect.height <= .3) continue;
        boxes.push({left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom,
          head: node.matches(".vf-notehead") || Boolean(node.closest(".vf-notehead"))});
      }
      obstacleCache.set(staffline, boxes);
      return boxes;
    };
    for (const group of groups) {
      if (group.dataset.slurRouted) continue;
      const side = group.getAttribute("data-slur-side");
      const path = group.querySelector("path");
      const matrix = path?.getScreenCTM();
      if (!side || !path || !matrix) continue;
      const parsed = parseSlurPath(path.getAttribute("d"));
      const unit = Number(group.getAttribute("data-slur-unit"));
      if (!parsed || !(unit > 0)) continue;
      const outer = parsed.outer, inner = parsed.inner;
      const staffline = group.closest(".staffline") || svg;
      const inverse = matrix.inverse();
      const localBox = (box) => {
        const a = new DOMPoint(box.left, box.top).matrixTransform(inverse);
        const b = new DOMPoint(box.right, box.bottom).matrixTransform(inverse);
        return {left: Math.min(a.x, b.x), right: Math.max(a.x, b.x),
          top: Math.min(a.y, b.y), bottom: Math.max(a.y, b.y), head: box.head};
      };
      const minX = Math.min(outer[0].x, outer[3].x) - unit * .5;
      const maxX = Math.max(outer[0].x, outer[3].x) + unit * .5;
      const obstacles = staffObstacles(staffline).map(localBox).filter((box) => box.right >= minX && box.left <= maxX);
      const heads = obstacles.filter((box) => box.head);
      const pad = unit * .25;
      const nearEndpoint = (box, point) =>
        point.x >= box.left - unit * .35 && point.x <= box.right + unit * .35 &&
        point.y >= box.top - unit * .6 && point.y <= box.bottom + unit * .6;
      const collisionBoxes = obstacles
        .filter((box) => !nearEndpoint(box, outer[0]) && !nearEndpoint(box, outer[3]))
        .map((box) => ({left: box.left - pad, right: box.right + pad,
          top: box.top - pad, bottom: box.bottom + pad}));
      const aboveBoundary = Number(group.getAttribute("data-slur-above-boundary"));
      const belowBoundary = Number(group.getAttribute("data-slur-below-boundary"));
      const margin = Number(group.getAttribute("data-slur-margin")) || unit * .35;
      const hasBounds = Number.isFinite(aboveBoundary) && Number.isFinite(belowBoundary);
      const originalPoints = slurSamples(outer, inner);
      const originalHits = countSlurHits(originalPoints, collisionBoxes);
      if (!originalHits) continue;
      const boundaryFor = (aboveSide) => hasBounds
        ? (aboveSide ? aboveBoundary : belowBoundary)
        : aboveSide
          ? Math.min(...outer.map((point) => point.y)) - unit * 6
          : Math.max(...outer.map((point) => point.y)) + unit * 6;
      const buildShape = (outerBase, innerBase, aboveSide, fraction) => {
        if (fraction == null) return {outer: outerBase, inner: innerBase};
        const a = outerBase[0], b = outerBase[3];
        const dx = b.x - a.x;
        const controlX = (ratio) => a.x + dx * ratio;
        const x1 = controlX(fraction), x2 = controlX(1 - fraction);
        const atX = (curve, x) => {
          const start = curve[0], end = curve[3];
          const ratio = Math.abs(end.x - start.x) > 1e-6 ? (x - start.x) / (end.x - start.x) : .5;
          return {x, y: start.y + (end.y - start.y) * ratio};
        };
        return {
          outer: [a, atX(outerBase, x1), atX(outerBase, x2), b],
          inner: [innerBase[0], atX(innerBase, x1), atX(innerBase, x2), innerBase[3]],
        };
      };
      const solveWithFractions = (outerBase, innerBase, aboveSide) => {
        const boundary = boundaryFor(aboveSide);
        const fractions = [null, 0.2, 0.12, 0.06];
        let best = null;
        for (const fraction of fractions) {
          const shape = buildShape(outerBase, innerBase, aboveSide, fraction);
          const solved = solveShape(shape.outer, shape.inner, collisionBoxes, aboveSide, boundary, margin, unit);
          if (solved && (!best || solved.cost < best.cost - 1e-6)) {
            solved.side = aboveSide ? "above" : "below";
            best = solved;
          }
        }
        return best;
      };
      const primary = solveWithFractions(outer, inner, side === "above");
      let flipped = null;
      {
        const flipSide = side === "above" ? "below" : "above";
        const flipAbove = flipSide === "above";
        const anchorY = (x, aboveSide) => {
          let pool = heads.filter((box) => x >= box.left - unit * .35 && x <= box.right + unit * .35);
          if (!pool.length) {
            let closest = Infinity;
            pool = [];
            for (const box of heads) {
              const center = (box.left + box.right) / 2;
              const distance = Math.abs(center - x);
              if (distance < closest - .01) {
                closest = distance;
                pool = [box];
              } else if (Math.abs(distance - closest) <= .01) pool.push(box);
            }
            if (!pool.length || closest > unit * 2.5) return null;
          }
          return aboveSide
            ? Math.min(...pool.map((box) => box.top)) - unit * .14
            : Math.max(...pool.map((box) => box.bottom)) + unit * .14;
        };
        const startX = outer[0].x, endX = outer[3].x;
        const startY = anchorY(startX, flipAbove);
        const endY = anchorY(endX, flipAbove);
        if (startY != null && endY != null) {
          const a = {x: startX, y: startY}, b = {x: endX, y: endY};
          const dx = b.x - a.x, dy = b.y - a.y;
          const baseOuter = [a, {x: a.x + dx / 3, y: a.y + dy / 3},
            {x: a.x + dx * 2 / 3, y: a.y + dy * 2 / 3}, b];
          const flipDir = flipAbove ? -1 : 1;
          const baseInner = baseOuter.map((point, index) =>
            ({x: point.x, y: point.y + flipDir * unit * thickness[index]}));
          flipped = solveWithFractions(baseOuter, baseInner, flipAbove);
        }
      }
      let chosen = primary;
      if (!chosen) chosen = flipped;
      else if (flipped && primary.cost > unit * 4 && flipped.cost < primary.cost * .75) chosen = flipped;
      if (!chosen) continue;
      path.setAttribute("d", serializeSlurPath(chosen.outer, chosen.inner));
      group.setAttribute("data-slur-side", chosen.side);
      group.setAttribute("data-slur-routed", "true");
    }
  }
}

function sideOffset(above, amount) {
  return above ? amount : -amount;
}

export async function renderNotation(container, scoreView, {
  zoom, minimumWidth, spans = [], header, tempos = [], a4 = false, extraClearance = 0, partNames,
}) {
  const lib = globalThis.opensheetmusicdisplay;
  if (!lib?.OpenSheetMusicDisplay) throw new Error("找不到本地 OpenSheetMusicDisplay 渲染器");

  scoreFontsReady ??= Promise.allSettled([
    ...["normal", "bold", "italic", "italic bold"].map((style) =>
      document.fonts.load(`${style} 12px "${SCORE_FONT}"`, "A字")),
    document.fonts.load('16px "Bravura"', "\uE650\uE651\uE655\uE659\uE65A"),
  ]);
  await scoreFontsReady;
  const osmd = new lib.OpenSheetMusicDisplay(container, {
    backend: "svg",
    autoResize: false,
    defaultFontFamily: SCORE_FONT,
    drawTitle: a4 && Boolean(header?.title),
    ...(a4 ? {pageFormat: "A4_P"} : {}),
    drawComposer: false,
    drawLyricist: false,
    drawCredits: false,
    drawSubtitle: false,
    drawPartNames: partNames ?? (scoreView.start === 0),
    drawPartAbbreviations: false,
    drawFingerings: false,
    drawMeasureNumbers: true,
    coloringMode: lib.ColoringModes?.XML ?? 0,
    enableColoring: true,
    autoGenerateMultipleRestMeasuresFromRestMeasures: false,
    followCursor: false,
  });
  osmd.EngravingRules.RenderMultipleRestMeasures = false;

  osmd.EngravingRules.BreathMarkDistance = 0;
  if (a4 && scoreView.pianoStaves.piano.size) osmd.EngravingRules.RenderMeasureNumbersOnlyAtSystemStart = true;
  if (minimumWidth) container.style.minWidth = `${minimumWidth}px`;
  try {
    await osmd.load(scoreView.doc);
  } catch (error) {
    const detail = error?.message || String(error);
    throw new Error(`无法加载 MusicXML 谱面：${detail}`);
  }

  const lastBar = osmd.Sheet.SourceMeasures.at(-1);
  for (const bar of osmd.Sheet.SourceMeasures) {
    for (const list of bar.StaffLinkedExpressions) {
      for (const anchor of list || []) {
        const shift = anchor.OctaveShiftStart;
        if (shift && !shift.ParentEndMultiExpression?.Timestamp) {
          shift.ParentEndMultiExpression = new anchor.constructor(lastBar, lastBar.Duration);
        }
      }
    }
  }
  usePianoStaves(lib, osmd.Sheet, osmd.EngravingRules, scoreView.pianoStaves);
  const graphicSheet = osmd.GraphicSheet;
  const findNumberedMeasure = graphicSheet.findGraphicalMeasureByMeasureNumber.bind(graphicSheet);

  graphicSheet.findGraphicalMeasureByMeasureNumber = (number, staff) =>
    findNumberedMeasure(number, staff) ?? graphicSheet.MeasureList.find((row) => row[staff]?.MeasureNumber === number)?.[staff];
  if (spans.length) {
    const tagged = graphNotes(osmd).flatMap(({sourceNote: source}) => {
      const tag = scoreView.noteMap.get(source?.NoteheadColorXml?.toLowerCase());
      return tag ? [{tag, source}] : [];
    });
    alignSpanEngraving(lib, osmd.Sheet, tagged, scoreView.start, spans);
  }
  osmd.EngravingRules.MinSkyBottomDistBetweenStaves = (a4 ? -0.4 : 1.2) + extraClearance;
  osmd.EngravingRules.HorizontalBetweenLyricsDistance = a4 ? 0.8 : 1.0;
  osmd.EngravingRules.VerticalBetweenLyricsDistance = a4 ? 0.55 : 0.65;
  if (a4) {
    const rules = osmd.EngravingRules;
    rules.VoiceSpacingMultiplierVexflow = 0.7;
    rules.VoiceSpacingAddendVexflow = 1.8;
    rules.MinimumStaffLineDistance = 1.2;
    rules.MinSkyBottomDistBetweenSystems = scoreView.pedals.length ? 4.5 : 1.2;
    rules.MinimumDistanceBetweenSystems = 1.6;
    rules.PageLeftMargin = 5.6;
    rules.PageRightMargin = 5.6;
    rules.PageTopMargin = header?.subtitle ? 5.8 : 5;
    rules.PageBottomMargin = scoreView.pedals.length ? 7 : 5;
    rules.TitleTopDistance = 2.4;
    rules.TitleBottomDistance = 0.5;
    rules.SheetTitleHeight = header?.subtitle ? 5.4 : 4;
    rules.StretchLastSystemLine = true;
  } else if (scoreView.pedals.length) osmd.EngravingRules.MinSkyBottomDistBetweenSystems = 7;
  osmd.EngravingRules.MinSkyBottomDistBetweenSystems += extraClearance;
  balanceChoirSystems(lib, osmd.EngravingRules, a4 && scoreView.pianoStaves.piano.size > 0);
  compactBeamTuplets(osmd);
  useRhythmicSpacing(lib, osmd.EngravingRules, scoreView.noteMap);
  useWrittenLyricEngraving(lib, osmd.EngravingRules, scoreView.noteMap);
  trackLyricLines(lib);
  useBalancedSlurs(lib);
  osmd.zoom = zoom;
  const slurIssues = [];
  const renderPass = () => {
    slurIssues.length = 0;
    activeSlurFindings = slurIssues;
    osmd.render();
    activeSlurFindings = null;
  };
  renderPass();
  if (a4) {

    for (let retry = 0; retry < 4; retry++) {

      const footer = scoreView.pedals.length ? 70 * zoom : 0;
      const overflow = pageInkRatio(container, footer);
      if (overflow < 1.005) break;
      if (footer && retry < 2 && pageInkRatio(container) < 1.005) {
        osmd.EngravingRules.PageBottomMargin += 5;
        renderPass();
        continue;
      }
      zoom *= Math.max(0.68, 0.96 / overflow);
      osmd.zoom = zoom;
      renderPass();
    }
  }

  routeSlurs(container);
  renderSubtitle(container, header, a4, zoom);
  const svgUnit = (svg) => zoom / (svg?.getScreenCTM()?.a || 1);
  const targets = new Map();
  const measures = new Map();
  const noteTags = new Map();
  const measureTags = new Map();
  const staffLines = new Set();
  const middleClefs = new Map();
  const layerByPage = new Map();
  const seen = new WeakMap();
  const caesuras = new Set();
  const beamedNotes = new Map();
  const readCode = (value) => scoreView.noteMap.get(value?.toLowerCase());
  for (const graph of graphNotes(osmd)) {
    const source = graph.sourceNote;
    const tagged = readCode(source?.NoteheadColorXml);
    if (!tagged) continue;
    const group = graph.getSVGGElement?.();
    const svg = group?.ownerSVGElement;
    if (!svg?.getScreenCTM()) continue;
    if (tagged.beams && graph.vfnote?.[0]) beamedNotes.set(tagged, {group, vexNote: graph.vfnote[0]});
    const indexed = graph.getNoteheadSVGs?.() || [];
    const member = Number.isInteger(graph.vfnoteIndex) ? graph.vfnoteIndex : 0;

    const head = indexed[member] || (source.isRest() && indexed.length === 0 ? group : null);
    if (!head) continue;
    const ids = seen.get(head) || new Set();
    if (ids.has(tagged.id)) continue;
    ids.add(tagged.id);
    seen.set(head, ids);
    const box = localRect(svg, head);
    if (!box) continue;

    let layer = layerByPage.get(svg);
    if (!layer) {
      layer = document.createElementNS(SVG_NS, "g");
      layer.setAttribute("class", "note-hit-layer");
      svg.append(layer);
      layerByPage.set(svg, layer);
    }
    const entry = graph.parentVoiceEntry?.parentStaffEntry;
    if (entry?.vfClefBefore) middleClefs.set(entry, {note: tagged.note, group});
    noteTags.set(source, tagged.note);
    if (entry?.parentMeasure) {
      measureTags.set(entry.parentMeasure, tagged.note);
      staffLines.add(entry.parentMeasure.ParentStaffLine);
    }
    const stave = entry?.parentMeasure?.stave;
    const vf = graph.vfnote?.[0];
    const y = vf?.getYs?.()[member];
    const scale = svgUnit(svg);
    let staffBottom;
    if (stave && Number.isFinite(y)) {
      const xShift = box.x - vf.getAbsoluteX() * scale;
      staffBottom = stave.getYForLine(4) * scale;
      if (tagged.caesura) {
        const staffTop = stave.getYForLine(0) * scale;
        const space = (staffBottom - staffTop) / 4;
        const placement = tagged.caesura === "below" ? "below" : "above";
        const caesuraKey = [tagged.note.part, tagged.note.measure, tagged.note.staff,
          tagged.note.onset, placement].join(":");
        if (space > 0 && !caesuras.has(caesuraKey)) {
          caesuras.add(caesuraKey);
          const x = tagged.note.rest
            ? (stave.getX() + stave.getWidth()) * scale - space * 1.5
            : box.x + box.width / 2;
          const anchor = placement === "below"
            ? Math.max(staffBottom, box.y + box.height) + space * 1.05
            : Math.min(staffTop, box.y) - space * 1.05;
          const slant = space * 0.5;
          const gap = space * 0.34;
          const height = space * 0.92;
          const group = document.createElementNS(SVG_NS, "g");
          group.setAttribute("class", "caesura-mark");
          group.setAttribute("pointer-events", "none");
          for (const dx of [-gap, gap]) {
            const stroke = document.createElementNS(SVG_NS, "line");
            stroke.setAttribute("x1", (x + dx - slant / 2).toFixed(2));
            stroke.setAttribute("y1", (anchor + height).toFixed(2));
            stroke.setAttribute("x2", (x + dx + slant / 2).toFixed(2));
            stroke.setAttribute("y2", (anchor - height).toFixed(2));
            stroke.setAttribute("stroke", "#111");
            stroke.setAttribute("stroke-width", (space * 0.13).toFixed(2));
            stroke.setAttribute("stroke-linecap", "round");
            group.append(stroke);
          }
          svg.append(group);
        }
      }
      const key = [tagged.note.part, tagged.note.measure, tagged.note.staff].join(":");
      if (!measures.has(key)) {
        const bar = document.createElementNS(SVG_NS, "rect");
        bar.setAttribute("class", "measure-target");
        bar.dataset.measureId = tagged.id;
        bar.dataset.partIndex = tagged.note.partIndex;
        bar.dataset.staff = tagged.note.staff;
        bar.setAttribute("x", stave.getX() * scale);
        bar.setAttribute("y", (stave.getYForLine(0) - 7) * scale);
        bar.setAttribute("width", stave.getWidth() * scale);
        bar.setAttribute("height", (stave.getYForLine(4) - stave.getYForLine(0) + 14) * scale);
        layer.prepend(bar);
        measures.set(key, {rect: bar, note: tagged.note, staffGroup: group.closest(".staffline"),
          staffLine: entry.parentMeasure.ParentStaffLine,
          system: entry.parentMeasure.ParentStaffLine?.ParentMusicSystem});
      }
      const accidental = vf.getModifiers().find((modifier) =>
        modifier.getCategory() === "accidentals" && modifier.getIndex() === member);
      if (accidental) {
        const start = vf.getModifierStartXY(accidental.getPosition(), member);
        const x = start.x + accidental.getXShift();
        const mark = document.createElementNS(SVG_NS, "rect");
        mark.setAttribute("class", "accidental-target");
        mark.dataset.accidentalId = tagged.id;
        const width = Math.max(8, accidental.getWidth() * scale + 4);
        const right = Math.min(box.x - 2, x * scale + xShift + 1);
        mark.setAttribute("x", right - width);
        mark.setAttribute("y", box.y - 7 * scale);
        mark.setAttribute("width", width);
        mark.setAttribute("height", box.height + 14 * scale);
        layer.append(mark);
      }
    }
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("class", "note-target");
    rect.setAttribute("data-note-id", tagged.id);
    rect.setAttribute("x", box.x - 2);
    rect.setAttribute("y", box.y - 2);
    rect.setAttribute("width", box.width + 4);
    rect.setAttribute("height", box.height + 4);
    rect.setAttribute("rx", "2");
    layer.append(rect);
    const hits = targets.get(tagged.id) || [];
    hits.push({rect, svg, layer, box, scale, note: tagged.note, staffLine: entry?.parentMeasure?.ParentStaffLine,
      staffBottom, clef: stave?.clef});
    targets.set(tagged.id, hits);
  }

  const tempoMarks = locateTempoMarks(container, measures, tempos, targets);
  const tempoGroups = layoutTempoMarks(tempoMarks);
  const dynamicGroups = finishTempoLabels(container);
  alignOpeningWords(measures, header, a4, zoom, tempoMarks, tempoGroups);
  joinCrossStaffBeams(scoreView.noteMap, beamedNotes);
  const pedalMarks = engravePedals(scoreView.pedals, measures, targets, svgUnit, localRect);
  const lyricTargets = new Set();
  const lyrics = visibleLyricLabels(container);
  separateTightLyrics(lyrics);
  bindWrittenLyricTargets(graphicSheet, scoreView.noteMap);
  const lines = [...staffLines].filter(Boolean);
  const markFindings = layoutScoreMarks(container, measures, lines, tempoGroups, dynamicGroups, pedalMarks, zoom * 10);
  const finalInkRatio = a4 ? pageInkRatio(container, 0, true) : 0;
  const spanEdits = notationSpans(spans, lines, noteTags, measureTags, layerByPage);
  attachScoreMarks(container, measures, middleClefs, layerByPage, tempoMarks);
  const words = new Map();
  for (const {id, note, printedLyrics} of scoreView.noteMap.values()) {
    if (!printedLyrics) continue;
    for (const lyric of note.lyrics || []) {
      if (!printedLyrics.has(lyric.verse)) continue;
      for (const word of new Set([lyric.text, lyric.segments?.join("")])) {
        if (!word) continue;
        if (!words.has(word)) words.set(word, []);
        words.get(word).push({id, verse: lyric.verse});
      }
    }
  }
  for (const {label, bounds} of lyrics) {
    if (label.dataset.lyricId) {
      lyricTargets.add(label);
      continue;
    }
    const x = (bounds.left + bounds.right) / 2;
    const matching = [];
    for (const {id, verse} of words.get(label.textContent.trim()) || []) {
      const hit = targets.get(id)?.[0];
      if (!hit || hit.svg !== label.ownerSVGElement) continue;
      const position = hit.rect.getBoundingClientRect();
      const vertical = bounds.top - position.bottom;
      const horizontal = Math.abs(x - (position.left + position.right) / 2);
      if (vertical > 0 && vertical < 95 * zoom && horizontal < 22 * zoom) {
        matching.push({id, verse, distance: horizontal + vertical / 5});
      }
    }
    matching.sort((a, b) => a.distance - b.distance);
    if (matching[0] && (!matching[1] || matching[1].distance - matching[0].distance > 2)) {
      label.dataset.lyricId = matching[0].id;
      label.dataset.verse = matching[0].verse;
      lyricTargets.add(label);
    }
  }

  for (const element of container.querySelectorAll("[fill], [stroke], [color], [style]")) {
    for (const attr of ["fill", "stroke", "color"]) {
      const value = element.getAttribute(attr);
      const entry = readCode(value);
      if (entry) {
        const useStem = element.id?.endsWith("-stem") || element.parentElement?.id?.endsWith("-stem");
        element.setAttribute(attr, (useStem ? entry.stem : entry.original) || "#202924");
      }
    }
    for (const property of ["fill", "stroke", "color"]) {
      const value = element.style?.getPropertyValue(property);
      const rgb = value?.match(/^rgb\(\s*(\d+),\s*(\d+),\s*(\d+)\s*\)$/);
      const candidate = rgb ? "#" + rgb.slice(1).map((channel) => Number(channel).toString(16).padStart(2, "0")).join("") : value;
      const entry = readCode(candidate);
      if (entry) element.style.setProperty(property, entry.original || "#202924");
    }
  }

  return {
    staffPixels: svgUnit(container.querySelector("svg")) * 10,
    targets,
    measures,
    noteAt(barId, x) {
      const bar = [...measures.values()].find(({note}) => note.id === barId)?.note;
      if (!bar) return barId;
      const options = [...targets.values()].flat().filter(({note}) => note.part === bar.part &&
        note.staff === bar.staff && note.measure === bar.measure);
      const distance = ({rect}) => {
        const bounds = rect.getBoundingClientRect();
        return Math.abs(x - (bounds.left + bounds.right) / 2);
      };
      options.sort((a, b) => distance(a) - distance(b));
      return options[0]?.note.id || barId;
    },
    spanEdits,
    markFindings,
    audit: () => [
      ...auditEngraving(container, measures, spanEdits, zoom * 10, finalInkRatio),
      ...markFindings,
      ...slurIssues,
      ...findMisalignedVoices(osmd.GraphicSheet.MeasureList, scoreView.noteMap),
    ],
    rectangle: (a, b) => scoreRectangle(measures, a, b),
    lyricTargets,
    localPoint: point,
    marks(selected, playing, passage, accidental, caret, activeSpan, findings) {
      for (const [id, hits] of targets) {
        for (const {rect} of hits) {
          rect.toggleAttribute("data-selected", selected.has(id));
          if (selected.has(id)) rect.dataset.selected = "true";
          rect.toggleAttribute("data-playing", playing.has(id));
          if (playing.has(id)) rect.dataset.playing = "true";
        }
      }
      for (const {rect, note} of measures.values()) {
        const issue = findings?.get(`${note.part}:${note.measure}`);
        if (issue) rect.dataset.issue = issue;
        else delete rect.dataset.issue;
        rect.toggleAttribute("data-selected", Boolean(passage &&
          note.measure >= passage.start && note.measure <= passage.end &&
          (passage.system || (passage.staves
            ? passage.staves.some(([part, staff]) => note.partIndex === part && note.staff === staff)
            : note.part === passage.part && note.staff === passage.staff))));
      }
      for (const {span, hits, grips} of spanEdits.values()) {
        for (const node of [...hits, ...grips]) node.toggleAttribute("data-selected", activeSpan === span.id);
      }
      for (const item of container.querySelectorAll(".accidental-target")) {
        item.toggleAttribute("data-selected", item.dataset.accidentalId === accidental);
      }
      for (const previous of container.querySelectorAll(".entry-caret")) previous.remove();
      const hit = targets.get(caret)?.[0];
      if (hit) {
        const line = document.createElementNS(SVG_NS, "line");
        line.setAttribute("class", "entry-caret");
        const x = hit.box.x - 4;
        line.setAttribute("x1", x);
        line.setAttribute("x2", x);
        line.setAttribute("y1", hit.box.y - 16 * hit.scale);
        line.setAttribute("y2", hit.box.y + hit.box.height + 16 * hit.scale);
        hit.layer.append(line);
      }
    },
    drawDrag(hit, delta, label) {
      for (const node of hit.layer.querySelectorAll(".note-drag-preview, .note-drag-label")) node.remove();
      if (delta == null) return;
      const box = hit.box;
      const preview = document.createElementNS(SVG_NS, "ellipse");
      preview.setAttribute("class", "note-drag-preview");
      preview.setAttribute("cx", box.x + box.width / 2);
      preview.setAttribute("cy", box.y + box.height / 2 - delta * 5 * hit.scale);
      preview.setAttribute("rx", Math.max(5, box.width / 2));
      preview.setAttribute("ry", Math.max(4, box.height / 2));
      const text = document.createElementNS(SVG_NS, "text");
      text.setAttribute("class", "note-drag-label");
      text.setAttribute("x", box.x + box.width + 6);
      text.setAttribute("y", box.y + box.height / 2 - delta * 5 * hit.scale);
      text.textContent = label;
      hit.layer.append(preview, text);
    },
  };
}
