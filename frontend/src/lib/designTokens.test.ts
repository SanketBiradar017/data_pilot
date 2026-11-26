import { describe, expect, it } from "vitest";
import { contrast, type Rgb } from "./brand";

// Vitest strips CSS from ?raw imports, so index.css is read with Node's fs (loaded by a variable name: the project installs no Node type packages).
const nodeFs = "node:" + "fs";
const fs = (await import(/* @vite-ignore */ nodeFs)) as { readFileSync(p: URL, enc: string): string };
const css = fs.readFileSync(new URL("../index.css", import.meta.url), "utf8");
// every other source file as text (resolved by Vite at build time)
const SOURCES: Record<string, string> = { ...(import.meta.glob("../**/*.{ts,tsx}", { query: "?raw", import: "default", eager: true }) as Record<string, string>), "../index.css": css };
const THEMES = { light: ":root, .light", warm: ".warm", dark: ".dark" } as const;

function block(selector: string): Record<string, string> {
  const start = css.indexOf(`\n${selector} {`);
  expect(start, `theme block ${selector}`).toBeGreaterThan(-1);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}
const tokens = Object.fromEntries(Object.entries(THEMES).map(([k, sel]) => [k, block(sel)]));
const rgb = (t: string, name: string): Rgb => tokens[t][name].split(/\s+/).map(Number) as Rgb;
const WHITE: Rgb = [255, 255, 255];

describe("design tokens", () => {
  it("every theme defines exactly the same token names", () => {
    const names = (t: string) => Object.keys(tokens[t]).sort();
    expect(names("warm")).toEqual(names("light"));
    expect(names("dark")).toEqual(names("light"));
    expect(names("light")).toEqual(expect.arrayContaining(["--brand-600", "--slate-500", "--side", "--chart-1", "--chart-pos", "--chart-neg", "--chart-grid", "--ink-900"]));
  });
  it("every token is a valid R G B triple", () => {
    for (const [t, vars] of Object.entries(tokens)) for (const [k, v] of Object.entries(vars)) expect(v, `${t} ${k}`).toMatch(/^\d{1,3} \d{1,3} \d{1,3}$/);
  });
  it.each(["light", "warm", "dark"])("%s: button text, hover, body text and muted text meet WCAG AA", (t) => {
    const card: Rgb = t === "dark" ? rgb(t, "--ink-900") : WHITE;
    const page: Rgb = t === "dark" ? rgb(t, "--ink-950") : rgb(t, "--slate-50");
    expect(contrast(WHITE, rgb(t, "--brand-600")), "white on brand-600").toBeGreaterThanOrEqual(4.5);
    expect(contrast(WHITE, rgb(t, "--brand-700")), "white on brand-700 (hover)").toBeGreaterThanOrEqual(4.5);
    expect(contrast(rgb(t, t === "dark" ? "--slate-100" : "--slate-800"), page), "body text").toBeGreaterThanOrEqual(7);
    expect(contrast(rgb(t, t === "dark" ? "--slate-400" : "--slate-500"), card), "muted text on cards").toBeGreaterThanOrEqual(4.5);
    expect(contrast(rgb(t, t === "dark" ? "--brand-400" : "--brand-600"), card), "brand-coloured text").toBeGreaterThanOrEqual(4.5);
  });
  it.each(["light", "warm", "dark"])("%s: sidebar text and active item are readable on the sidebar colour", (t) => {
    const side = rgb(t, "--side");
    const mixc = (k: number): Rgb => side.map((v) => Math.round(v * (1 - k) + 255 * k)) as Rgb;
    expect(contrast(mixc(0.65), side), "white/65 text").toBeGreaterThanOrEqual(4.5);
    expect(contrast(WHITE, mixc(0.1)), "active item").toBeGreaterThanOrEqual(7);
  });
  it.each(["light", "warm", "dark"])("%s: chart series are distinct from each other and readable on the card", (t) => {
    const card: Rgb = t === "dark" ? rgb(t, "--ink-900") : WHITE;
    const s = [1, 2, 3, 4, 5, 6, 7, 8].map((i) => rgb(t, `--chart-${i}`));
    expect(new Set(s.map((c) => c.join(","))).size).toBe(8);
    for (const c of s) expect(contrast(c, card)).toBeGreaterThanOrEqual(3);   // graphical objects need 3:1
  });
  it("the three themes really differ", () => {
    expect(tokens.light["--brand-600"]).not.toBe(tokens.warm["--brand-600"]);
    expect(tokens.light["--slate-50"]).not.toBe(tokens.warm["--slate-50"]);
    expect(tokens.dark["--side"]).not.toBe(tokens.warm["--side"]);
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
  it("no raw hex or rgba colours outside the token definitions", () => {
    const allowed = new Set(["#fff", "#ffffff", "#000", "#000000"]);
    const hits = files.flatMap((f) => [...text(f).matchAll(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+/g)]
      .filter((m) => !allowed.has(m[0].toLowerCase()) && !/rgba\(\s*(?:0\s*,\s*0\s*,\s*0|255\s*,\s*255\s*,\s*255)/.test(m[0]) && !/&#/.test(text(f).slice(Math.max(0, (m.index ?? 0) - 2), m.index)))
      .map((m) => `${f}: ${m[0]}`));
    expect(hits).toEqual([]);
  });
});
