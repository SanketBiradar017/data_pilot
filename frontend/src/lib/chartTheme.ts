/** Chart colours come from the theme tokens in index.css (--chart-*), so every chart follows Light / Warm / Dark with no re-render.
 *  CSS variables resolve inside SVG attributes, so these strings can be passed straight to recharts. */
export const series = (i: number, alpha?: number) => `rgb(var(--chart-${(((i % 8) + 8) % 8) + 1})${alpha === undefined ? "" : ` / ${alpha}`})`;
const tok = (name: string, alpha?: number) => `rgb(var(--chart-${name})${alpha === undefined ? "" : ` / ${alpha}`})`;

export const C = {
  pos: tok("pos"), neg: tok("neg"), warn: tok("warn"), axis: tok("axis"),
  grid: tok("grid", 0.7),
  /** hover highlight behind a bar */
  cursor: tok("cursor", 0.07),
  tint: (name: "pos" | "neg" | "warn", alpha: number) => tok(name, alpha),
};
export const axisTick = { fontSize: 11, fill: C.axis };
