export const SVG_NS = "http://www.w3.org/2000/svg";

export function quarters(value) {
  const [numerator, denominator = 1] = String(value ?? 0).split("/").map(Number);
  return numerator / denominator;
}

export const KEY_SIGNATURE_NAMES = Object.freeze({
  "-7": "C♭", "-6": "G♭", "-5": "D♭", "-4": "A♭", "-3": "E♭", "-2": "B♭", "-1": "F",
  0: "C", 1: "G", 2: "D", 3: "A", 4: "E", 5: "B", 6: "F♯", 7: "C♯",
});

export function keySignatureName(fifths) {
  return KEY_SIGNATURE_NAMES[Number(fifths)] ?? "C";
}

export function transposeDeltaForKey(currentFifths, targetFifths) {
  const current = Number(currentFifths);
  const target = Number(targetFifths);
  if (!Number.isInteger(current) || !Number.isInteger(target) || current < -7 || current > 7 || target < -7 || target > 7) {
    throw new Error("调号须为 -7–7 的整数");
  }
  if (current === target) return 0;
  let delta = ((7 * (target - current)) % 12 + 12) % 12;
  if (delta > 6) delta -= 12;
  if (delta === 6) delta = target > current ? 6 : -6;
  return delta;
}
