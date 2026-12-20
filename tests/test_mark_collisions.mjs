import assert from "node:assert/strict";
import test from "node:test";
import {markPlacement} from "../app/web/mark-collisions.js";

const box = (left, top, right, bottom) => ({left, top, right, bottom});
const unit = 10;

test("a hairpin moves vertically and keeps both beat anchors", () => {
  const first = box(30, 34, 100, 38);
  const second = box(30, 38, 100, 42);
  const space = box(10, 20, 180, 64);
  const position = markPlacement([first, second], space, [box(50, 24, 71, 40)], unit, 0, 1);
  assert.equal(position.dx, 0);
  assert.ok(position.dy > 8);
});

test("a caption, metronome and the gap between them are measured separately", () => {
  const caption = box(30, 30, 50, 40);
  const metronome = box(62, 30, 90, 40);
  const position = markPlacement([caption, metronome], box(10, 20, 140, 65), [box(55, 25, 58, 44)], unit, 5);
  assert.deepEqual(position, {dx: 0, dy: 0, cost: 0});
});

test("when there is no room in the gap, keep the original side and report failure", () => {
  const word = box(30, 31, 80, 42);
  const otherStaff = box(10, 25, 100, 39);
  assert.equal(markPlacement([word], box(10, 25, 100, 50), [otherStaff], unit, 0), undefined);
});
