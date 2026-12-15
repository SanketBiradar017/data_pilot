/** Pure layout logic for the 12-column dashboard grid (kept free of React/DOM so it is unit-testable). */
export const COLS = 12;
export const MIN_W = 2, MIN_H = 2, MAX_H = 12;
export interface Box { id: number; x: number; y: number; w: number; h: number }

export const collides = (a: Box, b: Box) => a.id !== b.id && a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

export function clampBox<T extends Box>(b: T): T {
  const w = Math.max(MIN_W, Math.min(Math.round(b.w), COLS)), h = Math.max(MIN_H, Math.min(Math.round(b.h), MAX_H));
  return { ...b, w, h, x: Math.max(0, Math.min(Math.round(b.x), COLS - w)), y: Math.max(0, Math.round(b.y)) };
}

/** Settle the grid: the `pinned` box stays where the user put it, everything else is pushed down out of the way and then floats up to close gaps. */
export function settle<T extends Box>(items: T[], pinnedId?: number): T[] {
  const pinned = items.filter((i) => i.id === pinnedId).map(clampBox);
  const placed: T[] = [...pinned];
  const rest = items.filter((i) => i.id !== pinnedId).map(clampBox).sort((a, b) => a.y - b.y || a.x - b.x || a.id - b.id);
  for (const it of rest) {
    let cur = { ...it };
    while (placed.some((p) => collides(cur, p))) cur = { ...cur, y: cur.y + 1 };
    while (cur.y > 0 && !placed.some((p) => collides({ ...cur, y: cur.y - 1 }, p))) cur = { ...cur, y: cur.y - 1 };
    placed.push(cur);
  }
  return items.map((i) => placed.find((p) => p.id === i.id)!);
}

export const moveTo = <T extends Box>(items: T[], id: number, x: number, y: number) => settle(items.map((i) => (i.id === id ? { ...i, x, y } : i)), id);
export const resizeTo = <T extends Box>(items: T[], id: number, w: number, h: number) => settle(items.map((i) => (i.id === id ? { ...i, w, h } : i)), id);

/** Pointer movement in pixels -> whole grid cells. */
export const cellsFromPixels = (dx: number, dy: number, colWidth: number, rowHeight: number) => ({ dx: Math.round(dx / colWidth), dy: Math.round(dy / rowHeight) });

export const gridHeight = (items: Box[]) => items.reduce((m, i) => Math.max(m, i.y + i.h), 0);

/** Where a new widget goes: below everything else. */
export const nextSlot = (items: Box[], w = 4, h = 3) => ({ x: 0, y: gridHeight(items), w, h });

export const sameLayout = (a: Box[], b: Box[]) => a.length === b.length && a.every((i) => { const j = b.find((k) => k.id === i.id); return !!j && j.x === i.x && j.y === i.y && j.w === i.w && j.h === i.h; });
