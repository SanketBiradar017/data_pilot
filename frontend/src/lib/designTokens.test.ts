import { describe, expect, it } from "vitest";
import { contrast, type Rgb } from "./brand";

// Vitest strips CSS from ?raw imports, so index.css is read with Node's fs (loaded by a variable name: the project installs no Node type packages).
const nodeFs = "node:" + "fs";
const fs = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(p: URL, enc: string): string };
const css = fs.readFileSync(new URL("../index.css", import.meta.url), "utf8");
// every other source file as text (resolved by Vite at build time)
const SOURCES: Record<string, string> = { ...(import.meta.glob("../**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>), "../index.css": css };
const WHITE_ROW = "255 255 255";

function block(selector: string): Record<string, string> {
  const start = css.indexOf(`\n${selector} {`);
  expect(start, `theme block ${selector}`).toBeGreaterThan(-1);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}
const tokens = block(":root");
const dark = block(".dark");
const drgb = (name: string): Rgb => dark[name].split(/\s+/).map(Number) as Rgb;
const rgb = (name: string): Rgb => tokens[name].split(/\s+/).map(Number) as Rgb;
const WHITE: Rgb = [255, 255, 255];

describe("design tokens: Warm Cream + Amber", () => {
  it("uses exactly the requested palette", () => {
    expect(tokens["--slate-50"]).toBe("255 252 246");    // page      cream
    expect(tokens["--slate-100"]).toBe("250 244 232");   // surfaces  warm sand
    expect(tokens["--slate-200"]).toBe("237 229 213");   // borders   soft beige
    expect(tokens["--slate-800"]).toBe("38 31 22");      // ink       dark brown
    expect(tokens["--brand-500"]).toBe("184 130 40");    // accent    amber
    expect(tokens["--side"]).toBe("250 244 232");        // sidebar sits on the surface colour
    expect(tokens["--on-brand"]).toBe(WHITE_ROW);
  });
  it("every token is a valid R G B triple", () => {
    for (const [k, v] of Object.entries(tokens)) expect(v, k).toMatch(/^\d{1,3} \d{1,3} \d{1,3}$/);
  });
  it("text and fills meet WCAG AA on cards, page and surface", () => {
    expect(contrast(rgb("--slate-800"), rgb("--slate-50")), "body text on page").toBeGreaterThanOrEqual(7);
    expect(contrast(rgb("--slate-800"), rgb("--slate-100")), "body text on surface").toBeGreaterThanOrEqual(7);
    for (const bg of [WHITE, rgb("--slate-50"), rgb("--slate-100")]) {
      expect(contrast(rgb("--slate-500"), bg), "muted text").toBeGreaterThanOrEqual(4.5);
      expect(contrast(rgb("--brand-600"), bg), "brand-coloured text and links").toBeGreaterThanOrEqual(4.5);
    }
    expect(contrast(rgb("--slate-400"), WHITE), "placeholder text").toBeGreaterThanOrEqual(4.5);
    expect(contrast(rgb("--on-brand"), rgb("--brand-600")), "text on a button").toBeGreaterThanOrEqual(4.5);
    expect(contrast(rgb("--on-brand"), rgb("--brand-700")), "text on a hovered button").toBeGreaterThanOrEqual(4.5);
  });
  it("sidebar text and the active item are readable on the sidebar colour", () => {
    const side = rgb("--side"), fg = rgb("--side-fg");
    const mixc = (k: number): Rgb => side.map((v, i) => Math.round(v * (1 - k) + fg[i] * k)) as Rgb;
    expect(contrast(mixc(0.7), side), "side-fg/70 text").toBeGreaterThanOrEqual(4.5);
    expect(contrast(fg, mixc(0.1)), "active item").toBeGreaterThanOrEqual(7);
  });
  it("chart series are distinct and readable on white", () => {
    const s = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => rgb(`--chart-${i}`));
    expect(new Set(s.map((c) => c.join(","))).size).toBe(8);
    for (const c of s) expect(contrast(c, WHITE)).toBeGreaterThanOrEqual(3);   // graphical objects need 3:1
    for (const t of ["--chart-pos", "--chart-neg", "--chart-warn"]) expect(contrast(rgb(t), WHITE), t).toBeGreaterThanOrEqual(3);
  });
  it("dark theme defines exactly the same tokens as light", () => {
    expect(Object.keys(dark).sort()).toEqual(Object.keys(tokens).sort());
    for (const [k, v] of Object.entries(dark)) expect(v, k).toMatch(/^\d{1,3} \d{1,3} \d{1,3}$/);
  });
});

describe("dark theme: warm charcoal + amber", () => {
  const card = (): Rgb => drgb("--ink-900");
  it("page is pure black; surfaces stay neutral-warm, never grey-blue or tinted purple", () => {
    for (const n of ["--ink-950", "--ink-900", "--ink-800", "--side"]) {
      const [r, g, b] = drgb(n);
      if (n === "--ink-950" || n === "--side") { expect(r + g + b, `${n} is pure black`).toBe(0); continue; }
      expect(r, `${n} warm: red leads`).toBeGreaterThanOrEqual(g);
      expect(g, `${n} warm: green over blue`).toBeGreaterThanOrEqual(b);
      expect(r - b, `${n} subtle tint only`).toBeLessThanOrEqual(24);
    }
    expect(css).toContain("color-scheme: dark");
  });
  it("text, muted text, links and filled buttons meet WCAG AA", () => {
    const page = drgb("--ink-950"), sub = drgb("--ink-800");
    expect(contrast(drgb("--slate-100"), page), "body text on page").toBeGreaterThanOrEqual(7);
    for (const bg of [card(), page, sub]) expect(contrast(drgb("--slate-400"), bg), "muted text").toBeGreaterThanOrEqual(4.5);
    expect(contrast(drgb("--slate-500"), card()), "faint text on cards").toBeGreaterThanOrEqual(4.5);
    expect(contrast(drgb("--brand-400"), card()), "links").toBeGreaterThanOrEqual(4.5);
    expect(contrast(drgb("--on-brand"), drgb("--brand-600")), "text on a button").toBeGreaterThanOrEqual(4.5);
    expect(contrast(drgb("--on-brand"), drgb("--brand-700")), "text on a hovered button").toBeGreaterThanOrEqual(4.5);
  });
  it("sidebar text and active item are readable; chart colours are distinct and readable", () => {
    const side = drgb("--side"), fg = drgb("--side-fg");
    const mixc = (k: number): Rgb => side.map((v, i) => Math.round(v * (1 - k) + fg[i] * k)) as Rgb;
    expect(contrast(mixc(0.7), side)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(fg, mixc(0.1))).toBeGreaterThanOrEqual(7);
    const s = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => drgb(`--chart-${i}`));
    expect(new Set(s.map((c) => c.join(","))).size).toBe(8);
    for (const c of s) expect(contrast(c, card())).toBeGreaterThanOrEqual(3);
    for (const t of ["--chart-pos", "--chart-neg", "--chart-warn"]) expect(contrast(drgb(t), card()), t).toBeGreaterThanOrEqual(3);
  });
  it("separates surfaces with borders, not shadows or glow", () => {
    expect(contrast(drgb("--chart-grid"), card())).toBeGreaterThan(1.2);   // a visible hairline
    expect(css).not.toMatch(/^\.dark[^{]*\{[^}]*(?:box-shadow|text-shadow|drop-shadow)/m);
    expect(css).not.toMatch(/(?:box|text)-shadow:[^;]*\b0 0 \d+px/);          // no glow ring anywhere
    expect(css).not.toMatch(/box-shadow:[^;]*rgb\([^)]*\/ \.[1-9]/);          // no tinted halo either
  });
});

describe("design tokens: flatness", () => {
  it("is flat: no gradients, glow or heavy shadows in the style sheet", () => {
    expect(css).not.toMatch(/(linear|radial|conic)-gradient/);
    expect(css).not.toMatch(/box-shadow:[^;]*\b(?:[2-9]\d|\d{3})px/);   // nothing with a 20px+ blur or offset
  });
});

describe("no hardcoded colours (use the tokens)", () => {
  const files = Object.keys(SOURCES).filter((f) => !/\.test\.ts$/.test(f) && !f.endsWith("/brand.ts"));
  const text = (f: string) => SOURCES[f];
  it("scans the real source tree", () => expect(files.length).toBeGreaterThan(40));
  it("no blue-family Tailwind classes", () => {
    const hits = files.flatMap((f) => [...text(f).matchAll(/\b(?:bg|text|border|ring|from|to|via|fill|stroke|outline|shadow|divide)-(?:indigo|sky|blue|violet|purple|cyan|fuchsia)-\d+/g)].map((m) => `${f}: ${m[0]}`));
    expect(hits).toEqual([]);
  });
  it("no gradient, blur or heavy-shadow classes in components (map legend swatches are stepped, not gradients)", () => {
    const hits = files.flatMap((f) => [...text(f).matchAll(/bg-gradient-to-\w+|\b(?:linear|radial|conic)-gradient|backdrop-blur|\bblur-\w+|shadow-(?:lg|xl|2xl)\b|shadow-\[/g)].map((m) => `${f}: ${m[0]}`));
    expect(hits).toEqual([]);
  });
  it("no raw hex or rgba colours outside the token definitions", () => {
    const allowed = new Set(["#fff", "#ffffff", "#000", "#000000"]);
    const hits = files.flatMap((f) => [...text(f).matchAll(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+/g)]
      .filter((m) => !allowed.has(m[0].toLowerCase()) && !/rgba\(\s*(?:0\s*,\s*0\s*,\s*0|255\s*,\s*255\s*,\s*255)/.test(m[0]) && !/&#/.test(text(f).slice(Math.max(0, (m.index ?? 0) - 2), m.index)))
      .map((m) => `${f}: ${m[0]}`));
    expect(hits).toEqual([]);
  });
});
