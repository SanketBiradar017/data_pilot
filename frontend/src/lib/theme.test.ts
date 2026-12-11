import { describe, expect, it } from "vitest";
import { brandScale, contrast, currentAccentHex, hexToRgb, isCustomBrand, LEGACY_DEFAULT } from "./brand";
import { C, series } from "./chartTheme";
import { activeTheme } from "./theme";

const WHITE: [number, number, number] = [255, 255, 255];
const rgb = (s: string) => s.split(" ").map(Number) as [number, number, number];

describe("theme", () => {
  it("there is one theme: light (Warm Cream + Amber)", () => expect(activeTheme()).toBe("light"));
});

describe("admin brand colour", () => {
  it("the former indigo default no longer overrides the theme", () => {
    expect(isCustomBrand(LEGACY_DEFAULT)).toBe(false);
    expect(isCustomBrand("#6366F1")).toBe(false);
    expect(isCustomBrand("")).toBe(false);
    expect(isCustomBrand("red")).toBe(false);
    expect(isCustomBrand("#966418")).toBe(true);
  });
  it.each(["#f5c518", "#ffffff", "#00ff00", "#3b82f6", "#b88228", "#966418", "#000000", "#ff00ff"])("%s becomes a scale where white text on the fill is readable (AA)", (hex) => {
    const s = brandScale(hex);
    expect(contrast(WHITE, rgb(s["--brand-600"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(WHITE, rgb(s["--brand-700"]))).toBeGreaterThanOrEqual(4.5);
    expect(s["--on-brand"]).toBe("255 255 255");
  });
  it("the amber icon colour is darkened for fills, because white on it is only 3.4:1", () => {
    expect(contrast(WHITE, hexToRgb("#b88228"))).toBeLessThan(4.5);
    expect(contrast(WHITE, rgb(brandScale("#b88228")["--brand-600"]))).toBeGreaterThanOrEqual(4.5);
  });
  it("hover (700) is darker than rest (600)", () => {
    const s = brandScale("#b88228");
    expect(rgb(s["--brand-700"]).reduce((a, b) => a + b)).toBeLessThan(rgb(s["--brand-600"]).reduce((a, b) => a + b));
  });
  it("hex parsing and the no-DOM fallback", () => {
    expect(hexToRgb("#966418")).toEqual([150, 100, 24]);
    expect(currentAccentHex()).toBe("#966418");
  });
});

describe("chart colours come from tokens", () => {
  it("series wraps around the 8 theme slots", () => {
    expect(series(0)).toBe("rgb(var(--chart-1))");
    expect(series(8)).toBe("rgb(var(--chart-1))");
    expect(series(2, 0.5)).toBe("rgb(var(--chart-3) / 0.5)");
    expect(series(-1)).toBe("rgb(var(--chart-8))");
  });
  it("semantic colours are tokens, not hex", () => {
    for (const v of [C.pos, C.neg, C.warn, C.axis, C.grid, C.cursor]) expect(v).toMatch(/^rgb\(var\(--chart-[a-z0-9]+\)( \/ [\d.]+)?\)$/);
  });
});
