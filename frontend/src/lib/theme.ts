/** Two themes, both warm and flat: Light = cream + amber, Dark = warm charcoal + amber. "System" follows the operating system.
 *  The class on <html> selects the token set in index.css; "dark" also enables Tailwind's dark: variants. */
const KEY = "datapilot.theme";
export type Theme = "light" | "dark";
export type ThemePref = Theme | "system";
export const THEMES: { id: ThemePref; label: string }[] = [{ id: "system", label: "System" }, { id: "light", label: "Light" }, { id: "dark", label: "Dark" }];
const CYCLE: Theme[] = ["light", "dark"];
const VALID = new Set<string>(["light", "dark", "system"]);

/** Anything unknown (including the retired "warm" theme saved by an earlier version) becomes a valid choice. */
export const coerce = (v: unknown): ThemePref => (v === "warm" ? "light" : typeof v === "string" && VALID.has(v) ? (v as ThemePref) : "system");
export const storedTheme = (): ThemePref => {
  try { return coerce(localStorage.getItem(KEY)); } catch { return "system"; }
};
export const resolveTheme = (pref: ThemePref): Theme => (pref === "system" ? (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : pref);
export const isDark = (pref: ThemePref) => resolveTheme(pref) === "dark";
export const activeTheme = (): Theme => (typeof document !== "undefined" && document.documentElement.classList.contains("dark") ? "dark" : "light");
export const nextTheme = (t: Theme): Theme => CYCLE[(CYCLE.indexOf(t) + 1) % CYCLE.length];

function apply(t: Theme) {
  const root = document.documentElement;
  root.classList.remove("light", "warm", "dark");
  root.classList.add(t);
  root.dataset.theme = t;
}

/** Apply immediately and remember locally (works before login too). */
export function setTheme(pref: ThemePref | string) {
  const p = coerce(pref);
  try { localStorage.setItem(KEY, p); } catch { /* private mode */ }
  apply(resolveTheme(p));
  window.dispatchEvent(new Event("datapilot:theme"));
}
export function initTheme() {
  setTheme(storedTheme());
  // "System" must follow the OS when it switches between light and dark
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (storedTheme() === "system") setTheme("system"); });
}
