const tuned = new WeakSet();
const balancedPages = new WeakSet();
let installed = false;


function bottomOf(system) {
  const box = system.PositionAndShape;
  const staff = system.StaffLines.at(-1);
  const low = staff.BottomLine.reduce((a, b) => Math.max(a, b), staff.StaffHeight);
  return box.RelativePosition.y + Math.max(box.BorderMarginBottom, staff.PositionAndShape.RelativePosition.y + low);
}

function balanceLastPage(builder, pages) {
  const before = pages.at(-2)?.MusicSystems;
  const page = pages.at(-1);
  if (!before || !page.MusicSystems.length) return;
  const rows = page.MusicSystems;
  const {rules} = builder;
  while (rows.length <= 2 && before.length > rows.length + 1) {
    const system = before.at(-1);
    if (rules.NewPageAtXMLNewPageAttribute && system.breaksPage) break;
    const last = system.StaffLines.at(-1);
    const distance = Math.max(builder.findRequiredDistanceWithSkyBottomLine(system, rows[0]) +
      rules.MinSkyBottomDistBetweenSystems, rules.MinimumDistanceBetweenSystems + last.StaffHeight);
    const dy = last.PositionAndShape.RelativePosition.y + distance;
    if (bottomOf(rows.at(-1)) + dy >= rules.PageHeight - rules.PageBottomMargin) break;
    system.PositionAndShape.RelativePosition.y = rows[0].PositionAndShape.RelativePosition.y;
    for (const row of rows) row.PositionAndShape.RelativePosition.y += dy;
    system.Parent = page;
    rows.unshift(system);
  }
}

function spreadSystems(page, rules) {
  const systems = page.MusicSystems;
  if (systems.length < 2) return;

  const reserve = systems.at(-1).StaffLines.length <= 3 ? 9 : 0;
  const free = rules.PageHeight - rules.PageBottomMargin - bottomOf(systems.at(-1)) - reserve;
  const step = Math.min(systems[0].StaffLines.length * 2.3, free * .82 / (systems.length - 1));
  if (!(step > 0)) return;
  systems.forEach((row, i) => { row.PositionAndShape.RelativePosition.y += step * i; });
}

const role = (name) => String(name).trim().match(/^(sop(?:rano)?\.?|alto|ten(?:or)?\.?|bar(?:itone)?\.?|bass|女高|女中|女低|男高|男中|男低)(?=$|[\s0-9ⅠⅡⅢIV])/i)?.[1].toLowerCase();

export function balanceChoirSystems(library, rules, pianoPages = false) {
  const builder = library.MusicSystemBuilder?.prototype;
  if (typeof builder?.optimizeDistanceBetweenStaffLines !== "function") return;
  tuned.add(rules);
  if (pianoPages) balancedPages.add(rules);
  if (installed) return;
  installed = true;
  const position = builder.calculateMusicSystemsRelativePositions;
  if (position && builder.findRequiredDistanceWithSkyBottomLine) {
    builder.calculateMusicSystemsRelativePositions = function () {
      position.call(this);
      if (!balancedPages.has(this.rules)) return;
      const pages = this.graphicalMusicSheet.MusicPages;
      balanceLastPage(this, pages);
      for (const page of pages) spreadSystems(page, this.rules);
    };
  }
  const optimize = builder.optimizeDistanceBetweenStaffLines;
  builder.optimizeDistanceBetweenStaffLines = function (system) {
    optimize.call(this, system);
    if (!tuned.has(this.rules) || system.checkStaffEntriesForStaffEntryLink()) return;
    const lines = system.StaffLines;
    const positions = lines.map((line) => line.PositionAndShape.RelativePosition);
    for (let from = 0; from + 3 < lines.length; from++) {
      const roles = lines.slice(from, from + 4).map((line) => role(line.ParentStaff?.ParentInstrument?.Name));
      if (roles.includes(undefined) || new Set(roles).size !== 4) continue;
      const gaps = [1, 2, 3].map((offset) => positions[from + offset].y - positions[from + offset - 1].y);
      const spacing = Math.max(...gaps);
      const increase = spacing * 3 - gaps.reduce((sum, value) => sum + value, 0);
      for (let offset = 1; offset <= 3; offset++) positions[from + offset].y = positions[from].y + spacing * offset;
      for (const position of positions.slice(from + 4)) position.y += increase;
      system.PositionAndShape.BorderBottom += increase;
      from += 3;
    }
  };
}
