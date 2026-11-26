import { afterEach, describe, expect, it, vi } from "vitest";
import { brandScale, contrast, currentAccentHex, hexToRgb, isCustomBrand, LEGACY_DEFAULT } from "./brand";
import { C, series } from "./chartTheme";
import { isDark, nextTheme, resolveTheme, storedTheme, THEMES } from "./theme";

const store = (v: string | null) => vi.stubGlobal("localStorage", { getItem: () => v, setItem: () => undefined });
const os = (dark: boolean) => vi.stubGlobal("window", { matchMedia: () => ({ matches: dark }) });
afterEach(() => vi.unstubAllGlobals());

describe("themes", () => {
  it("offers System, Light, Warm and Dark", () => expect(THEMES.map((t) => t.id)).toEqual(["system", "light", "warm", "dark"]));
  it("the toggle cycles light -> warm -> dark -> light", () => {
    expect(nextTheme("light")).toBe("warm");
    expect(nextTheme("warm")).toBe("dark");
    expect(nextTheme("dark")).toBe("light");
  });
  it("reads a saved choice and ignores unknown values", () => {
    for (const t of ["light", "warm", "dark", "system"]) { store(t); expect(storedTheme()).toBe(t); }
    store("neon"); expect(storedTheme()).toBe("system");
    store(null); expect(storedTheme()).toBe("system");
  });
  it("System follows the operating system; explicit choices never change", () => {
    os(true); expect(resolveTheme("system")).toBe("dark"); expect(isDark("system")).toBe(true);
    os(false); expect(resolveTheme("system")).toBe("light"); expect(isDark("system")).toBe(false);
    expect(resolveTheme("warm")).toBe("warm"); expect(isDark("warm")).toBe(false); expect(isDark("dark")).toBe(true);
  });
});

describe("admin brand colour", () => {
  const WHITE: [number, number, number] = [255, 255, 255];
  const rgb = (s: string) => s.split(" ").map(Number) as [number, number, number];
  it("the former indigo default no longer overrides themes", () => {
    expect(isCustomBrand(LEGACY_DEFAULT)).toBe(false);
    expect(isCustomBrand("#6366F1")).toBe(false);
    expect(isCustomBrand("")).toBe(false);
    expect(isCustomBrand("red")).toBe(false);
    expect(isCustomBrand("#0f766e")).toBe(true);
  });
  it.each(["#f5c518", "#ffffff", "#00ff00", "#3b82f6", "#0f766e", "#000000", "#ff00ff"])("%s becomes a scale where white button text is readable (AA)", (hex) => {
    for (const dark of [false, true]) {
      const s = brandScale(hex, dark);
      expect(contrast(WHITE, rgb(s["--brand-600"]))).toBeGreaterThanOrEqual(4.5);
      expect(contrast(WHITE, rgb(s["--brand-700"]))).toBeGreaterThanOrEqual(4.5);
    }
  });
  it("brand-coloured text is readable on the dark surface", () => {
    for (const hex of ["#f5c518", "#0f766e", "#3b82f6", "#7c2d12"]) expect(contrast(rgb(brandScale(hex, true)["--brand-400"]), [20, 20, 21])).toBeGreaterThanOrEqual(4.5);
  });
  it("hover (700) is darker than the resting colour (600)", () => {
    const s = brandScale("#0f766e", false);
    expect(rgb(s["--brand-700"]).reduce((a, b) => a + b)).toBeLessThan(rgb(s["--brand-600"]).reduce((a, b) => a + b));
  });
  it("hex parsing and the no-DOM fallback", () => {
    expect(hexToRgb("#0f766e")).toEqual([15, 118, 110]);
    expect(currentAccentHex()).toBe("#0f766e");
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
