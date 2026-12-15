/** Admin "Primary colour": turn one hex into the brand scale. Filled controls (bg-brand-600) carry white text, so step 600 is darkened until it reaches WCAG AA (4.5:1). */
export type Rgb = [number, number, number];

/** The former built-in default (indigo). Stored configs that still hold it are treated as "not set" so it can never override a theme. */
export const LEGACY_DEFAULT = "#6366f1";
const WHITE: Rgb = [255, 255, 255];
const DARK_SURFACE: Rgb = [33, 29, 24];
const DARK_TEXT: Rgb = [24, 21, 17];

export const isHex = (v: string) => /^#[0-9a-f]{6}$/i.test(v);
export const isCustomBrand = (v: string) => isHex(v) && v.toLowerCase() !== LEGACY_DEFAULT;
export const hexToRgb = (h: string): Rgb => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb;
export const rgbToHex = (c: Rgb) => "#" + c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
const mix = (c: Rgb, to: number, k: number): Rgb => c.map((v) => Math.round(v + (to - v) * k)) as Rgb;
const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
const lum = (c: Rgb) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
export const contrast = (a: Rgb, b: Rgb) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };

export function brandScale(hex: string, dark = false): Record<string, string> {
  const j = (c: Rgb) => c.join(" ");
  let c600 = hexToRgb(hex);
  if (dark) {
    // dark theme: a light fill carrying near-black text (like the amber default); lighten until that text reads (AA)
    for (let i = 0; i < 40 && contrast(DARK_TEXT, c600) < 4.5; i++) c600 = mix(c600, 255, 0.05);
    let c400 = mix(c600, 255, 0.15);
    for (let i = 0; i < 40 && contrast(c400, DARK_SURFACE) < 4.5; i++) c400 = mix(c400, 255, 0.06);
    return { "--brand-400": j(c400), "--brand-500": j(mix(c600, 255, 0.06)), "--brand-600": j(c600), "--brand-700": j(mix(c600, 255, 0.4)), "--on-brand": j(DARK_TEXT) };
  }
  for (let i = 0; i < 40 && contrast(WHITE, c600) < 4.5; i++) c600 = mix(c600, 0, 0.05);   // filled controls carry white text: darken until AA
  return { "--brand-400": j(mix(c600, 255, 0.3)), "--brand-500": j(mix(c600, 255, 0.12)), "--brand-600": j(c600), "--brand-700": j(mix(c600, 0, 0.18)), "--on-brand": "255 255 255" };
}

/** The accent the active theme is showing right now, as hex (swatch default in the admin colour picker). */
export function currentAccentHex(): string {
  if (typeof document === "undefined") return "#966418";
  const v = getComputedStyle(document.documentElement).getPropertyValue("--brand-600").trim().split(/\s+/).map(Number);
  return v.length === 3 && v.every(Number.isFinite) ? rgbToHex(v as Rgb) : "#966418";
}
