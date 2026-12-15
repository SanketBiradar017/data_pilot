import { describe, expect, it } from "vitest";
import { brandScale, contrast, currentAccentHex, hexToRgb, isCustomBrand, LEGACY_DEFAULT } from "./brand";
import { C, series } from "./chartTheme";
import { afterEach, vi } from "vitest";
import { coerce, isDark, nextTheme, resolveTheme, storedTheme, THEMES } from "./theme";

const WHITE: [number, number, number] = [255, 255, 255];
const rgb = (s: string) => s.split(" ").map(Number) as [number, number, number];

const store = (v: string | null) => vi.stubGlobal("localStorage", { getItem: () => v, setItem: () => undefined });
const os = (dark: boolean) => vi.stubGlobal("window", { matchMedia: () => ({ matches: dark }) });
afterEach(() => vi.unstubAllGlobals());

describe("themes", () => {
  it("offers System, Light and Dark", () => expect(THEMES.map((t) => t.id)).toEqual(["system", "light", "dark"]));
  it("the toggle switches light <-> dark", () => {
    expect(nextTheme("light")).toBe("dark");
    expect(nextTheme("dark")).toBe("light");
  });
  it("reads a saved choice and ignores unknown values", () => {
    for (const t of ["light", "dark", "system"]) { store(t); expect(storedTheme()).toBe(t); }
    store("neon"); expect(storedTheme()).toBe("system");
    store(null); expect(storedTheme()).toBe("system");
  });
  it("the retired warm theme becomes light instead of breaking", () => {
    expect(coerce("warm")).toBe("light");
    expect(coerce(undefined)).toBe("system");
  });
  it("System follows the operating system; explicit choices never change", () => {
    os(true); expect(resolveTheme("system")).toBe("dark"); expect(isDark("system")).toBe(true);
    os(false); expect(resolveTheme("system")).toBe("light"); expect(isDark("system")).toBe(false);
    expect(isDark("dark")).toBe(true); expect(isDark("light")).toBe(false);
  });
});

describe("admin brand colour", () => {
  it("the former indigo default no longer overrides the theme", () => {
    expect(isCustomBrand(LEGACY_DEFAULT)).toBe(false);
    expect(isCustomBrand("#6366F1")).toBe(false);
    expect(isCustomBrand("")).toBe(false);
    expect(isCustomBrand("red")).toBe(false);
    expect(isCustomBrand("#966418")).toBe(true);
  });
  const NEAR_BLACK: [number, number, number] = [24, 21, 17];
  it.each(["#f5c518", "#ffffff", "#00ff00", "#3b82f6", "#b88228", "#966418", "#000000", "#ff00ff"])("%s becomes a scale where the text on the fill is readable (AA) in both themes", (hex) => {
    const light = brandScale(hex, false);
    expect(contrast(WHITE, rgb(light["--brand-600"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(WHITE, rgb(light["--brand-700"]))).toBeGreaterThanOrEqual(4.5);
    expect(light["--on-brand"]).toBe("255 255 255");
    const dark = brandScale(hex, true);
    expect(contrast(NEAR_BLACK, rgb(dark["--brand-600"]))).toBeGreaterThanOrEqual(4.5);
    expect(contrast(NEAR_BLACK, rgb(dark["--brand-700"]))).toBeGreaterThanOrEqual(4.5);   // hover is lighter on dark
    expect(dark["--on-brand"]).toBe("24 21 17");
  });
  it("brand-coloured text is readable on the dark surface", () => {
    for (const hex of ["#f5c518", "#966418", "#3b82f6", "#7c2d12"]) expect(contrast(rgb(brandScale(hex, true)["--brand-400"]), [33, 29, 24])).toBeGreaterThanOrEqual(4.5);
  });
  it("hover (700) is darker than rest on light and lighter on dark", () => {
    const sum = (c: string) => rgb(c).reduce((a, b) => a + b);
    expect(sum(brandScale("#966418", false)["--brand-700"])).toBeLessThan(sum(brandScale("#966418", false)["--brand-600"]));
    expect(sum(brandScale("#966418", true)["--brand-700"])).toBeGreaterThan(sum(brandScale("#966418", true)["--brand-600"]));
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
