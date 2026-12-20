import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { distributeStrips } from "../app/web/score-pages.js";

const near = (actual, expected, tolerance = 1e-6) =>
  assert.ok(Math.abs(actual - expected) <= tolerance, `${actual} != ${expected}`);
const occupied = (heights, layout) =>
  heights.reduce((sum, height) => sum + height, 0) + layout.before + layout.after +
  layout.gaps.reduce((sum, gap) => sum + gap, 0);

test("two-system pages distribute leftover height without a bottom-heavy gap", () => {
  const heights = [95, 105];
  const layout = distributeStrips(heights, 275.5);
  near(occupied(heights, layout), 275.5);
  assert.equal(layout.gaps.length, 1);
  assert.ok(layout.gaps[0] >= 2.5 && layout.gaps[0] <= 34);
  assert.ok(layout.before > 15 && layout.after > 15);
  near(layout.before, layout.after);
});

test("the first header page uses the wider cap while keeping the block balanced", () => {
  const heights = [100, 90];
  const layout = distributeStrips(heights, 275.5, {headerPage: true});
  near(occupied(heights, layout), 275.5);
  assert.ok(layout.gaps[0] > layout.before);
  assert.equal(layout.gaps[0], 70);
  near(layout.before, layout.after);
  assert.ok(layout.before < 12);
});

test("sparse systems cap the inter-system gap and center the block", () => {
  const heights = [24, 24];
  const layout = distributeStrips(heights, 275.5);
  near(occupied(heights, layout), 275.5);
  assert.equal(layout.gaps[0], 34);
  assert.ok(layout.before > 50 && layout.after > 50);
  near(layout.before, layout.after);
});

test("single-system pages are vertically centered", () => {
  const normal = distributeStrips([140], 275.5);
  near(normal.before, 67.75);
  near(normal.after, 67.75);
  assert.deepEqual(normal.gaps, []);
  const header = distributeStrips([140], 275.5, {headerPage: true});
  near(header.before, 67.75);
  near(header.after, 67.75);
});

test("three-system pages cap every gap and split the remainder evenly", () => {
  const heights = [40, 42, 44];
  const layout = distributeStrips(heights, 275.5);
  near(occupied(heights, layout), 275.5);
  assert.equal(layout.gaps.length, 2);
  assert.ok(layout.gaps.every((gap) => gap === 34));
  near(layout.before, layout.after);
});

test("print page reserves the footer and moves the page number upward", () => {
  const print = readFileSync(new URL("../app/web/print.js", import.meta.url), "utf8");
  const css = readFileSync(new URL("../app/web/style.css", import.meta.url), "utf8");
  assert.match(print, /PAGE_BOTTOM = 15/);
  assert.match(print, /distributeStrips\(/);
  assert.match(print, /dataset\.stripHeight/);
  assert.match(css, /\.print-score \.page-number\s*\{[^}]*bottom:\s*6\.5mm/s);
});

test("unclosed hairpins close in their starting measure instead of spanning later systems", () => {
  const notation = readFileSync(new URL("../app/web/notation.js", import.meta.url), "utf8");
  assert.match(notation, /function closeOpenWedges\(part\)/);
  assert.match(notation, /if \(node\.querySelector\("wedge"\)\) closeOpenWedges\(node\)/);
});