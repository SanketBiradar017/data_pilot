/** Admin "Primary colour": turn one hex into the brand scale of the ACTIVE theme, keeping text readable.
 *  bg-brand-600 (buttons, logo, avatar) always carries white text, so step 600 is darkened until it reaches WCAG AA (4.5:1).
 *  brand-400 is the step used for brand-coloured text on dark surfaces, so it is lightened until it reads on them. */
export type Rgb = [number, number, number];

/** The former built-in default (indigo). Stored configs that still hold it are treated as "not set" so it can never override a theme. */
export const LEGACY_DEFAULT = "#6366f1";
const DARK_SURFACE: Rgb = [20, 20, 21];
const WHITE: Rgb = [255, 255, 255];

export const isHex = (v: string) => /^#[0-9a-f]{6}$/i.test(v);
export const isCustomBrand = (v: string) => isHex(v) && v.toLowerCase() !== LEGACY_DEFAULT;
export const hexToRgb = (h: string): Rgb => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)) as Rgb;
export const rgbToHex = (c: Rgb) => "#" + c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
const mix = (c: Rgb, to: number, k: number): Rgb => c.map((v) => Math.round(v + (to - v) * k)) as Rgb;
const lin = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4; };
const lum = (c: Rgb) => 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
export const contrast = (a: Rgb, b: Rgb) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };

export function brandScale(hex: string, dark: boolean): Record<string, string> {
  let c600 = hexToRgb(hex);
  for (let i = 0; i < 40 && contrast(WHITE, c600) < 4.5; i++) c600 = mix(c600, 0, 0.05);
  let c400 = mix(c600, 255, 0.3);
  if (dark) for (let i = 0; i < 40 && contrast(c400, DARK_SURFACE) < 4.5; i++) c400 = mix(c400, 255, 0.06);
  const j = (c: Rgb) => c.join(" ");
  return { "--brand-400": j(c400), "--brand-500": j(mix(c600, 255, 0.18)), "--brand-600": j(c600), "--brand-700": j(mix(c600, 0, 0.22)) };
}

/** The accent the active theme is showing right now, as hex (swatch default in the admin colour picker). */
export function currentAccentHex(): string {
  if (typeof document === "undefined") return "#0f766e";
  const v = getComputedStyle(document.documentElement).getPropertyValue("--brand-600").trim().split(/\s+/).map(Number);
  return v.length === 3 && v.every(Number.isFinite) ? rgbToHex(v as Rgb) : "#0f766e";
}
