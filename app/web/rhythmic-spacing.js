import {quarters} from "./score-utils.js";

const scoreNotes = new WeakMap();
const installed = new WeakSet();
const sharedStrokes = new WeakMap();
const timePrecision = 1e7;

function separateDottedUnisons(measures, notes) {
  for (const measure of measures) {
    for (const entry of measure?.staffEntries ?? []) {
      const voices = entry.graphicalVoiceEntries.flatMap((voice) => {
        const staveNote = voice.vfStaveNote;
        const tag = notes.get(voice.notes[0]?.sourceNote.NoteheadColorXml?.toLowerCase());
        return staveNote && tag && !tag.note.rest && !tag.note.grace && !tag.note.cue &&
          voice.notes.length === 1 ? [{staveNote, tag: tag.note}] : [];
      });
      if (voices.length !== 2) continue;
      const [upper, lower] = voices.sort((a, b) => b.staveNote.getStemDirection() - a.staveNote.getStemDirection());
      const up = upper.staveNote;
      const down = lower.staveNote;
      if (upper.tag.voice === lower.tag.voice || upper.tag.onset !== lower.tag.onset ||
          upper.tag.midi !== lower.tag.midi || upper.tag.duration === lower.tag.duration ||
          !upper.tag.dots || up.getStemDirection() !== 1 || down.getStemDirection() !== -1) continue;

      down.setXShift(0);
      up.setXShift(down.getVoiceShiftWidth());
      for (const dot of up.getModifiers().filter((mark) => mark.getCategory() === "dots")) {
        dot.setYShift(0);
      }
    }
  }
}

function separateVoiceCollisions(measures, notes) {
  for (const measure of measures) {
    const stave = measure?.stave;
    const spacing = stave?.getSpacingBetweenLines?.() || 10;
    const threshold = spacing * 0.9;
    for (const entry of measure?.staffEntries ?? []) {
      const voices = entry.graphicalVoiceEntries.flatMap((voice) => {
        const staveNote = voice.vfStaveNote;
        const tag = notes.get(voice.notes[0]?.sourceNote.NoteheadColorXml?.toLowerCase());
        if (!staveNote || !tag || tag.note.rest || tag.note.grace || tag.note.cue) return [];
        const ys = (() => {
          try {
            const values = staveNote.getYs?.();
            if (values?.length) return [...values].map(Number).filter(Number.isFinite);
          } catch (error) {   }
          const lines = staveNote.getKeyProps?.() ?? [];
          return lines.map((key) => Number(key.line) * spacing);
        })();
        if (!ys.length) return [];
        const metrics = staveNote.getMetrics?.() || {};
        const glyphWidth = Math.max(Number(staveNote.getGlyphWidth?.()) || 0, 12);
        const noteWidth = Math.max(Number(metrics.noteWidth) || 0, glyphWidth);
        const width = Math.max(
          Number(metrics.width) || 0,
          Number(staveNote.getVoiceShiftWidth?.()) || 0,
          noteWidth,
        );
        return [{staveNote, tag: tag.note, ys, width, noteWidth, voice: tag.note.voice}];
      });
      if (voices.length < 2) continue;
      voices.sort((a, b) => a.voice.localeCompare(b.voice));
      const placed = [];
      for (const voice of voices) {
        const currentX = Number(voice.staveNote.getAbsoluteX?.()) + Number(voice.staveNote.getXShift?.() || 0);
        let rightEdge = -Infinity;
        let needsShift = false;
        for (const other of placed) {
          const otherX = Number(other.staveNote.getAbsoluteX?.()) + Number(other.staveNote.getXShift?.() || 0);
          const vertical = Math.min(...voice.ys.flatMap((y) => other.ys.map((otherY) => Math.abs(y - otherY))));
          if (vertical >= threshold) continue;
          const separation = Math.max(
            voice.width + other.width - Math.min(voice.noteWidth, other.noteWidth),
            voice.width,
            other.width,
          );
          if (Math.abs(currentX - otherX) < separation - 0.5) {
            needsShift = true;
            rightEdge = Math.max(rightEdge, otherX + separation);
          }
        }
        if (needsShift) {
          const baseX = Number(voice.staveNote.getAbsoluteX?.()) || 0;
          const wanted = Math.max(baseX + Number(voice.staveNote.getXShift?.() || 0), rightEdge);
          voice.staveNote.setXShift?.(wanted - baseX);
        }
        placed.push(voice);
      }
    }
  }
}

function bindSharedStroke(stroke, notes) {
  if (!sharedStrokes.has(stroke)) {
    const draw = stroke.draw;
    stroke.draw = function (...args) {
      const originalContext = this.getModifierContext;
      const stave = this.getNote().getStave();
      const notes = sharedStrokes.get(this);

      for (const note of notes) note.setStave(stave);
      this.getModifierContext = () => ({getModifiers: () => notes});
      try {
        return draw.apply(this, args);
      } finally {
        this.getModifierContext = originalContext;
      }
    };
  }
  sharedStrokes.set(stroke, notes);
  stroke.all_voices = true;
}

function extendSharedArpeggios(measures, notes) {
  for (const measure of measures) {
    for (const entry of measure?.staffEntries ?? []) {
      const chords = entry.graphicalVoiceEntries.filter((voice) =>
        voice.vfStaveNote && !voice.vfStaveNote.isRest());
      if (chords.length < 2) continue;
      const tags = chords.flatMap((voice) => voice.notes.map(({sourceNote}) =>
        notes.get(sourceNote.NoteheadColorXml?.toLowerCase())?.arpeggio));
      if (!tags[0] || tags.some((number) => number !== tags[0])) continue;
      const strokes = chords.flatMap(({vfStaveNote}) => vfStaveNote.getModifiers()
        .filter((mark) => mark.getCategory() === "strokes"));
      if (strokes.length === 1) bindSharedStroke(strokes[0], chords.map((chord) => chord.vfStaveNote));
    }
  }
}

export function findMisalignedVoices(measures, notes) {
  const issues = new Map();
  for (const bar of measures) {
    for (const measure of bar ?? []) {
      const tagged = new Map();
      for (const staffEntry of measure?.staffEntries ?? []) {
        for (const entry of staffEntry.graphicalVoiceEntries) {
          const tag = entry.notes.map(({sourceNote}) => notes.get(sourceNote.NoteheadColorXml?.toLowerCase())?.note)
            .find((note) => note && !note.grace && !note.cue);
          if (tag && entry.vfStaveNote) tagged.set(entry.vfStaveNote, tag);
        }
      }
      const reported = new Set();
      for (const voice of Object.values(measure?.vfVoices ?? {})) {
        let beat = 0;
        let anchored = false;
        for (const tick of voice.getTickables()) {
          if (tick.shouldIgnoreTicks()) continue;
          const note = tagged.get(tick);
          const at = note ? quarters(note.onset) : beat;
          if (note && !anchored) {

            beat = at;
            anchored = true;
          }
          const key = note && `${note.part}:${note.staff}:${note.voice}`;
          if (note && !issues.has(note.id) && !reported.has(key) && Math.abs(beat - at) > 1e-5) {
            issues.set(note.id, {kind: "voice_onset_mismatch", noteId: note.id,
              first: note.measure, last: note.measure, writtenBeat: at, engravedBeat: beat});
            reported.add(key);
          }
          beat += 4 * tick.getTicks().value() / voice.time.resolution;
        }
      }
    }
  }
  return [...issues.values()];
}

export function joinCrossStaffBeams(noteMap, engraving) {
  const pending = new Map();
  for (const tag of noteMap.values()) {
    const {beams, note} = tag;
    if (!beams?.length) continue;
    const lane = `${note.part}:${note.measure}:${note.voice}`;
    if (beams[0] === "begin") pending.set(lane, []);
    const group = pending.get(lane);
    if (!group) continue;
    group.push(tag);
    if (beams[0] !== "end") continue;
    pending.delete(lane);
    if (new Set(group.map(({note}) => note.staff)).size < 2 || group.some((item) => item.beams.length !== beams.length)) continue;
    const entries = group.map((item) => engraving.get(item));
    if (entries.some((item) => !item)) continue;
    const svg = entries[0].group.ownerSVGElement;
    if (!svg || entries.some((item) => item.group.ownerSVGElement !== svg)) continue;
    const notes = entries.map(({vexNote}) => vexNote);
    if (notes.some((item) => item.isRest() || item.getStemDirection() !== notes[0].getStemDirection())) continue;
    const beamsByStaff = [...new Set(notes.map(({beam}) => beam).filter(Boolean))];
    const first = beamsByStaff[0];
    if (!first || beamsByStaff.some((beam) => beam.notes.some((item) => !notes.includes(item)))) continue;
    const beamSelectors = notes.map((item) => `.vf-beam[id^="vf-${CSS.escape(item.getAttribute("id"))}-beam"]`);
    const originalBeams = [...svg.querySelectorAll(beamSelectors.join(", "))];
    if (!originalBeams.length) continue;
    const originalStems = notes.flatMap((item) =>
      [...svg.querySelectorAll(`.vf-stem[id="vf-${CSS.escape(item.getAttribute("id"))}-stem"]`)]);


    const joined = new first.constructor(notes, false);
    joined.setContext(first.getContext());
    joined.draw();
    if (svg.querySelectorAll(beamSelectors[0]).length <= originalBeams.filter((node) => node.matches(beamSelectors[0])).length) continue;
    for (const item of [...originalBeams, ...originalStems]) item.remove();
    for (const {group: node} of entries) {
      for (const obsolete of node.querySelectorAll(".vf-note > .vf-stem, .vf-note > .vf-flag")) obsolete.remove();
    }
  }
}

function writtenTicks(note, resolution) {
  const [numerator, denominator = 1] = note.duration.split("/").map(Number);
  return [numerator * resolution, denominator * 4];
}

function trimLeadingGhosts(tickables, onsets, resolution) {
  const first = tickables.findIndex((tick) => onsets.has(tick));
  if (first <= 0 || onsets.get(tickables[first]) !== 0) return tickables;
  const prefix = tickables.slice(0, first);
  const leadingRests = prefix.filter((tick) => !tick.shouldIgnoreTicks());
  if (!leadingRests.length || !leadingRests.every((tick) => tick.getCategory() === "note" && tick.isRest?.())) {
    return tickables;
  }
  const written = tickables.slice(first);
  let time = 0;
  for (const tick of written) {
    if (tick.shouldIgnoreTicks()) continue;
    const onset = onsets.get(tick);
    if (onset === undefined || Math.abs(onset - time) > 1e-6) return tickables;
    time += 4 * tick.getTicks().value() / resolution;
  }

  return prefix.filter((tick) => tick.shouldIgnoreTicks()).concat(written);
}

function alignVoiceTiming(measures, notes) {
  for (const measure of measures) {
    if (!measure?.vfVoices) continue;
    const durations = new Map();
    const onsets = new Map();
    for (const staffEntry of measure.staffEntries) {
      for (const entry of staffEntry.graphicalVoiceEntries) {
        const chord = entry.notes.map(({sourceNote}) => notes.get(sourceNote?.NoteheadColorXml?.toLowerCase()))
          .filter((item) => item && !item.note.grace && !item.note.cue);
        if (!entry.vfStaveNote || !chord.length) continue;
        onsets.set(entry.vfStaveNote, quarters(chord[0].note.onset));
        if (chord.some((item) => item.tuplet)) durations.set(entry.vfStaveNote, chord.map((item) => item.note));
      }
    }
    if (!onsets.size) continue;
    for (const [id, voice] of Object.entries(measure.vfVoices)) {
      const original = voice.getTickables();
      const tickables = trimLeadingGhosts(original, onsets, voice.time.resolution);
      let changed = tickables !== original;
      for (const tickable of tickables) {
        const chord = durations.get(tickable);
        if (!chord || tickable.shouldIgnoreTicks()) continue;
        const [numerator, denominator] = chord.map((note) => writtenTicks(note, voice.time.resolution))
          .reduce((a, b) => a[0] * b[1] >= b[0] * a[1] ? a : b);
        const ticks = tickable.getTicks();
        if (numerator <= 0 || denominator <= 0 || ticks.numerator * denominator === numerator * ticks.denominator) continue;
        ticks.set(numerator, denominator).simplify();
        changed = true;
      }
      if (changed) {

        const corrected = new voice.constructor(voice.time).setMode(voice.getMode());
        if (voice.stave) corrected.setStave(voice.stave);
        corrected.addTickables(tickables);
        measure.vfVoices[id] = corrected;
      }
    }
  }
}

function addFootprint(column, lane, left, right, padding) {
  const footprint = column.footprints.get(lane) ?? {left: 0, right: 0, padding: 0};
  footprint.left = Math.max(footprint.left, left);
  footprint.right = Math.max(footprint.right, right);
  footprint.padding = Math.max(footprint.padding, padding);
  column.footprints.set(lane, footprint);
}

function readColumns(measures, notes) {
  const columns = new Map();
  const timing = new Map();
  const attacks = new Map();
  for (const measure of measures) {
    const staff = measure?.ParentStaff;
    const instrument = staff?.ParentInstrument;
    if (!instrument) continue;
    for (const staffEntry of measure.staffEntries) {
      const time = Math.round(staffEntry.relInMeasureTimestamp?.RealValue * timePrecision);
      if (!Number.isFinite(time)) continue;
      for (const entry of staffEntry.graphicalVoiceEntries) {
        const note = entry.vfStaveNote;
        const context = note?.getTickContext();
        const tags = entry.notes.map(({sourceNote}) => notes.get(sourceNote?.NoteheadColorXml?.toLowerCase()))
          .filter((item) => item && !item.note.grace && !item.note.cue);
        if (!context || !tags.length || note.shouldIgnoreTicks()) continue;

        if (timing.has(context) && timing.get(context) !== time) return null;
        timing.set(context, time);
        if (!columns.has(time)) columns.set(time, {time, contexts: new Set(), footprints: new Map(), x: context.getX()});
        const column = columns.get(time);
        column.contexts.add(context);
        const {left_shift: shift = 0, noteWidth = 0, modLeftPx = 0, modRightPx = 0,
          extraLeftPx = 0, extraRightPx = 0} = note.getMetrics();
        addFootprint(column, staff, modLeftPx + extraLeftPx - shift, noteWidth + modRightPx + extraRightPx + shift, 2);
        if (tags.some((item) => !item.note.rest)) {
          if (!attacks.has(instrument)) attacks.set(instrument, new Set());
          attacks.get(instrument).add(time);
        }
      }
      const column = columns.get(time);
      if (!column || !column.footprints.has(staff)) continue;
      for (const lyric of staffEntry.LyricsEntries) {
        const box = lyric.GraphicalLabel.PositionAndShape;
        addFootprint(column, `${staff.idInMusicSheet}:verse:${lyric.LyricsEntry.VerseNumber}`,
          -10 * (box.RelativePosition.x + box.BorderLeft), 10 * (box.RelativePosition.x + box.BorderRight),
          lyric.hasDashFromLyricWord() ? 8 : 4);
      }
      for (const chord of staffEntry.graphicalChordContainers) {
        const box = chord.PositionAndShape;
        addFootprint(column, `${staff.idInMusicSheet}:chords`, -10 * box.BorderLeft, 10 * box.BorderRight, 4);
      }
    }
  }
  return {columns: [...columns.values()].sort((a, b) => a.time - b.time), attacks};
}

function equalRhythmRuns(attacks) {
  const candidates = [];
  for (const instants of attacks.values()) {
    const sequence = [...instants].sort((a, b) => a - b);
    let from = 0;
    for (let next = 2; next <= sequence.length; next++) {
      const gap = sequence[from + 1] - sequence[from];
      const repeated = Math.abs(sequence[next] - sequence[next - 1] - gap) <= 1;
      if (repeated) continue;
      if (next - from >= 4) {
        candidates.push({from: sequence[from], to: sequence[next - 1], count: next - from});
      }
      from = next - 1;
    }
  }
  const selected = [];
  for (const run of candidates.sort((a, b) => b.count - a.count)) {
    if (!selected.some((other) => run.from < other.to && other.from < run.to)) selected.push(run);
  }
  return selected;
}

function spaceSubdivisions(measures, notes) {
  const score = readColumns(measures, notes);
  if (!score) return;
  const {columns, attacks} = score;
  const runs = equalRhythmRuns(attacks);
  if (!runs.length || columns.some((column, index) => index && column.x <= columns[index - 1].x)) return;

  const targets = columns.map((column) => column.x);
  const byTime = new Map(columns.map((column) => [column.time, column.x]));
  for (const {from, to} of runs) {
    const left = byTime.get(from);
    const right = byTime.get(to);
    for (const [index, {time}] of columns.entries()) {
      if (time > from && time < to) targets[index] = left + (right - left) * (time - from) / (to - from);
    }
  }

  const before = columns.map(() => []);
  const after = columns.map(() => []);
  const previous = new Map();
  const constrain = (i, j, clearance, expandable) => {
    const gap = expandable ? clearance : Math.min(columns[j].x - columns[i].x, clearance);
    before[j].push({index: i, gap});
    after[i].push({index: j, gap});
  };
  for (const [index, column] of columns.entries()) {
    if (index) constrain(index - 1, index, 1.5, false);
    for (const [lane, footprint] of column.footprints) {
      const last = previous.get(lane);
      if (last) constrain(last.index, index, last.right + footprint.left + last.padding, typeof lane === "string");
      previous.set(lane, {index, ...footprint});
    }
  }

  const latest = [...targets];
  for (let i = columns.length - 2; i >= 0; i--) {
    latest[i] = Math.min(...after[i].map(({index, gap}) => latest[index] - gap));
  }
  const positions = [];
  for (const [index, wanted] of targets.entries()) {
    const earliest = before[index].reduce((left, edge) => Math.max(left, positions[edge.index] + edge.gap),
      columns[0].x);
    positions.push(Math.max(earliest, Math.min(wanted, latest[index])));
  }
  for (const [index, column] of columns.entries()) {
    for (const context of column.contexts) context.setX(positions[index]);
  }
}

export function useRhythmicSpacing(library, rules, noteMap) {
  const prototype = library.VexFlowMusicSheetCalculator?.prototype;
  if (!prototype?.calculateMeasureXLayout) return;
  scoreNotes.set(rules, noteMap);
  if (installed.has(prototype)) return;
  installed.add(prototype);
  const calculate = prototype.calculateMeasureXLayout;
  prototype.calculateMeasureXLayout = function (measures) {
    const notes = scoreNotes.get(this.rules);
    if (notes) {
      alignVoiceTiming(measures, notes);
      extendSharedArpeggios(measures, notes);
    }
    const width = calculate.call(this, measures);
    if (notes) {
      for (const measure of measures) {
        if (typeof measure?.formatVoices !== "function") continue;
        const format = measure.formatVoices;
        measure.formatVoices = function (...args) {
          const result = format.apply(this, args);
          separateDottedUnisons(measures, notes);
          separateVoiceCollisions(measures, notes);
          spaceSubdivisions(measures, notes);
          return result;
        };
      }
    }
    return width;
  };
}
