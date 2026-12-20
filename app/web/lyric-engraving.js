const projectedNotes = new WeakMap();
const installed = new WeakSet();
const completedExtends = new WeakMap();
const lyricDrawers = new WeakSet();
const drawingLyrics = new WeakSet();

export function trackLyricLines(library) {
  const drawer = library.VexFlowMusicSheetDrawer?.prototype;
  if (!drawer?.drawLyricLines || !drawer.drawGraphicalLine || lyricDrawers.has(drawer)) return;
  lyricDrawers.add(drawer);
  const lines = drawer.drawLyricLines;
  const stroke = drawer.drawGraphicalLine;
  drawer.drawLyricLines = function (...args) {
    drawingLyrics.add(this);
    try {
      return lines.apply(this, args);
    } finally {
      drawingLyrics.delete(this);
    }
  };
  drawer.drawGraphicalLine = function (line, ...args) {
    const node = stroke.call(this, line, ...args);
    if (drawingLyrics.has(this)) line.SVGElement = node;
    return node;
  };
}

function authoredAbove(entry, notes) {
  const lyric = entry.LyricsEntry;
  const verse = lyric.VerseNumber;
  return lyric.Parent.Notes.map((note) => notes.get(note.NoteheadColorXml?.toLowerCase()))
    .find((note) => note?.aboveLyrics?.has(verse));
}

function pairLyricExtensions(notes) {
  const starts = new Map();
  let hasPairs = false;
  for (const tag of notes.values()) {
    const {note, lyricExtensions} = tag;
    if (!lyricExtensions) continue;
    for (const [verse, edge] of lyricExtensions) {
      const key = `${note.partIndex}:${note.staff}:${verse}`;
      const voices = starts.get(key) ?? new Map();
      if (edge === "start") {
        voices.set(note.voice, tag);
        starts.set(key, voices);
      }
      if (edge !== "stop") continue;
      const first = voices.get(note.voice) ?? (voices.size === 1 ? voices.values().next().value : undefined);
      if (!first || first === tag) continue;
      voices.delete(first.note.voice);
      (first.lyricEnds ??= new Map()).set(verse, tag.id);
      hasPairs = true;
    }
  }
  return hasPairs;
}

function extendLyrics(calculator, entry, noteId, notes) {
  const first = entry.StaffEntryParent;
  const firstLine = first.parentMeasure.ParentStaffLine;
  const staff = first.parentMeasure.ParentStaff.idInMusicSheet;
  const grid = calculator.graphicalMusicSheet.VerticalGraphicalStaffEntryContainers;
  const origin = first.parentVerticalContainer?.Index;
  if (origin === undefined || !firstLine) return false;
  const completed = completedExtends.get(firstLine) ?? new Set();
  if (completed.has(entry)) return true;
  const x = (staffEntry) => staffEntry.parentMeasure.PositionAndShape.RelativePosition.x + staffEntry.PositionAndShape.RelativePosition.x;
  const startBox = entry.GraphicalLabel.PositionAndShape;
  let line = firstLine;
  let left = x(first) + startBox.RelativePosition.x + startBox.BorderMarginRight;
  const homeY = startBox.RelativePosition.y - startBox.Size.height / 4;
  let y = homeY;
  const verse = entry.LyricsEntry.VerseNumber;
  const segments = [];
  for (let i = origin + 1; i < grid.length; i++) {
    const current = grid[i]?.StaffEntries[staff];
    const nextLine = current?.parentMeasure.ParentStaffLine;
    if (!nextLine) continue;
    if (nextLine !== line) {
      const edge = line.Measures.at(-1).PositionAndShape;
      segments.push([line, left, edge.RelativePosition.x + edge.Size.width, y]);
      line = nextLine;
      left = x(current);
      const nextLabel = line.Measures.flatMap((measure) => measure.staffEntries)
        .flatMap((staffEntry) => staffEntry.LyricsEntries).find((item) => item.LyricsEntry.VerseNumber === verse);
      const box = nextLabel?.GraphicalLabel.PositionAndShape;

      if (box?.RelativePosition.y === 0) return true;
      y = box ? box.RelativePosition.y - box.Size.height / 4 : homeY;
    }
    const reachesEnd = current.graphicalVoiceEntries.some((voice) => voice.notes.some(({sourceNote}) =>
      notes.get(sourceNote?.NoteheadColorXml?.toLowerCase())?.id === noteId));
    if (!reachesEnd) continue;
    segments.push([line, left, x(current) + 0.65, y]);
    for (const [staffLine, a, b, baseline] of segments) {
      if (b > a) calculator.calculateSingleLyricWordWithUnderscore(staffLine, a, b, baseline);
    }
    completed.add(entry);
    completedExtends.set(firstLine, completed);
    return true;
  }
  return false;
}

function placeAbove(staffLine, rows, verses, gap) {
  const skyline = staffLine.SkyBottomLineCalculator;
  let bottom = 0;
  for (const verse of [...verses].reverse()) {
    const row = rows.filter((item) => item.verse === verse);
    if (!row.length) continue;
    const baseline = Math.min(bottom, ...row.map(({box, left, right}) =>
      skyline.getSkyLineMinInRange(left, right) - box.BorderBottom)) - gap;
    for (const {entry, box, left, right} of row) {
      box.RelativePosition.y = baseline;
      entry.GraphicalLabel.Label.fontStyle = entry.LyricsEntry.FontStyle;
      skyline.updateSkyLineInRange(left, right, baseline + box.BorderTop);
    }
    bottom = Math.min(...row.map(({box}) => baseline + box.BorderTop));
  }
}

export function useWrittenLyricEngraving(library, rules, notes) {
  const prototype = library.VexFlowMusicSheetCalculator?.prototype;
  if (!prototype?.calculateSingleStaffLineLyricsPosition) return false;
  const hasAbove = [...notes.values()].some((note) => note.aboveLyrics?.size);
  const hasExtends = pairLyricExtensions(notes);
  if (!hasAbove && !hasExtends) return false;
  projectedNotes.set(rules, notes);
  if (installed.has(prototype)) return hasAbove;
  installed.add(prototype);
  const extend = prototype.calculateLyricExtend;
  if (extend && prototype.calculateSingleLyricWordWithUnderscore) {
    prototype.calculateLyricExtend = function (entry) {
      const noteMap = projectedNotes.get(this.rules);
      if (!noteMap) return extend.call(this, entry);
      const lyric = entry.LyricsEntry;
      const verse = lyric.VerseNumber;
      const authored = lyric.Parent.Notes.map((note) => noteMap.get(note.NoteheadColorXml?.toLowerCase()))
        .find((note) => note?.lyricExtensions?.has(verse));
      const edge = authored?.lyricExtensions.get(verse);
      if ((edge === "continue" || edge === "stop") && !lyric.Text) return;
      const end = authored?.lyricEnds?.get(verse);
      if (end && extendLyrics(this, entry, end, noteMap)) return;
      return extend.call(this, entry);
    };
  }
  const calculate = prototype.calculateSingleStaffLineLyricsPosition;
  prototype.calculateSingleStaffLineLyricsPosition = function (staffLine, verses) {
    const noteMap = projectedNotes.get(this.rules);
    if (!noteMap) return calculate.call(this, staffLine, verses);
    const writtenAbove = [];
    const originalEntries = new Map();
    for (const measure of staffLine.Measures) {
      for (const staffEntry of measure.staffEntries) {
        const lyrics = staffEntry.LyricsEntries;
        const below = [];
        for (const entry of lyrics) {
          const note = authoredAbove(entry, noteMap);
          if (!note) {
            below.push(entry);
            continue;
          }
          const box = entry.GraphicalLabel.PositionAndShape;
          const x = measure.PositionAndShape.RelativePosition.x + staffEntry.PositionAndShape.RelativePosition.x + box.RelativePosition.x;
          writtenAbove.push({entry, box, verse: entry.LyricsEntry.VerseNumber,
            left: x + box.BorderMarginLeft, right: x + box.BorderMarginRight});
        }
        if (below.length === lyrics.length) continue;
        originalEntries.set(staffEntry, [...lyrics]);
        lyrics.splice(0, lyrics.length, ...below);
      }
    }
    let lower;
    try {
      lower = calculate.call(this, staffLine, verses);
    } finally {
      for (const [staffEntry, lyrics] of originalEntries) {
        staffEntry.LyricsEntries.splice(0, staffEntry.LyricsEntries.length, ...lyrics);
      }
    }
    if (!writtenAbove.length) return lower;
    placeAbove(staffLine, writtenAbove, verses, Math.max(0.65, this.rules.VerticalBetweenLyricsDistance));

    return [...new Set([...lower, ...originalEntries.keys()])];
  };
  return hasAbove;
}

export function bindWrittenLyricTargets(sheet, notes) {
  for (const measure of sheet.MeasureList.flat()) {
    for (const staffEntry of measure?.staffEntries || []) {
      for (const entry of staffEntry.LyricsEntries) {
        const node = entry.GraphicalLabel.SVGNode?.querySelector("text");
        if (!node?.isConnected) continue;
        const verse = entry.LyricsEntry.VerseNumber;
        const note = entry.LyricsEntry.Parent.Notes.map((source) => notes.get(source.NoteheadColorXml?.toLowerCase()))
          .find((item) => item?.printedLyrics?.has(verse));
        if (!note) continue;
        node.dataset.lyricId = note.id;
        node.dataset.verse = verse;
        if (note.aboveLyrics?.has(verse)) node.dataset.placement = "above";
      }
    }
  }
}
