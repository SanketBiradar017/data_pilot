import { describe, expect, it } from "vitest";
import { cellsFromPixels, clampBox, collides, COLS, gridHeight, moveTo, nextSlot, resizeTo, sameLayout, settle, type Box } from "./dashboardLayout";

const b = (id: number, x: number, y: number, w = 4, h = 3): Box => ({ id, x, y, w, h });
const noOverlap = (items: Box[]) => items.every((a) => items.every((c) => !collides(a, c)));

describe("dashboard grid layout", () => {
  it("clamps boxes inside the grid with minimum sizes", () => {
    expect(clampBox(b(1, 10, -3, 9, 1))).toEqual({ id: 1, x: 3, y: 0, w: 9, h: 2 });
    expect(clampBox(b(1, 0, 0, 99, 99))).toMatchObject({ w: COLS, h: 12, x: 0 });
  });
  it("moving onto another widget pushes it down without overlaps", () => {
    const out = moveTo([b(1, 0, 0), b(2, 4, 0), b(3, 8, 0)], 1, 4, 0);
    expect(noOverlap(out)).toBe(true);
    expect(out.find((i) => i.id === 1)).toMatchObject({ x: 4, y: 0 });
    expect(out.find((i) => i.id === 2)!.y).toBeGreaterThanOrEqual(3);
  });
  it("closes gaps after a widget leaves", () => {
    const out = settle([b(1, 0, 0), b(2, 0, 9), b(3, 6, 4)]);
    expect(out.find((i) => i.id === 2)!.y).toBe(3);
    expect(out.find((i) => i.id === 3)!.y).toBe(0);
  });
  it("resizing grows into neighbours by pushing them", () => {
    const out = resizeTo([b(1, 0, 0), b(2, 4, 0)], 1, 8, 3);
    expect(noOverlap(out)).toBe(true);
    expect(out.find((i) => i.id === 1)!.w).toBe(8);
    expect(out.find((i) => i.id === 2)!.y).toBe(3);
  });
  it("settling is idempotent", () => {
    const once = settle([b(1, 0, 0), b(2, 2, 1), b(3, 5, 2), b(4, 0, 7, 12, 2)], 2);
    const flat = settle(once);                       // unpinned settle floats everything up...
    expect(sameLayout(flat, settle(flat))).toBe(true);   // ...and is then stable
    expect(noOverlap(once) && noOverlap(flat)).toBe(true);
  });
  it("converts pixels to cells and finds the next slot", () => {
    expect(cellsFromPixels(130, -41, 100, 80)).toEqual({ dx: 1, dy: -1 });
    expect(nextSlot([b(1, 0, 0, 4, 3), b(2, 4, 0, 4, 5)])).toMatchObject({ x: 0, y: 5 });
    expect(gridHeight([])).toBe(0);
  });
});
