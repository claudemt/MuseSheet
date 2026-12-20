import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { keySignatureName, transposeDeltaForKey } from "../app/web/score-utils.js";

const read = (relative) => readFileSync(new URL(relative, import.meta.url), "utf8");

test("target key conversion returns the diatonic semitone shift", () => {
  assert.equal(keySignatureName(-1), "F");
  assert.equal(keySignatureName(1), "G");
  assert.equal(transposeDeltaForKey(-1, 1), 2);
  assert.equal(transposeDeltaForKey(0, 2), 2);
  assert.equal(transposeDeltaForKey(0, -5), 1);
  assert.equal(transposeDeltaForKey(6, -4), 2);
  assert.equal(transposeDeltaForKey(0, 6), 6);
  assert.equal(transposeDeltaForKey(0, -6), -6);
  assert.equal(transposeDeltaForKey(1, 1), 0);
  assert.throws(() => transposeDeltaForKey(0, 8), /调号/);
});

test("editor exposes whole-score transpose controls and shortcut wiring", () => {
  const html = read("../app/web/index.html");
  const editor = read("../app/web/editor.js");
  const css = read("../app/web/style.css");
  for (const id of ["transpose-menu", "transpose-up", "transpose-down", "transpose-delta",
                    "transpose-key", "transpose-key-apply"]) {
    assert.match(html, new RegExp(`id="${id}"`));
  }
  assert.match(html, /min="1" max="12"/);
  assert.match(html, /Alt\+Shift\+↑/);
  assert.match(editor, /type: "transpose_score", delta/);
  assert.match(editor, /transposeDeltaForKey\(current, target\)/);
  assert.match(editor, /issue\.code\).*part_octave_suspect|part_octave_suspect/);
  assert.match(editor, /"transpose-menu"/);
  assert.match(css, /\.transpose-menu\s*\{/);
});