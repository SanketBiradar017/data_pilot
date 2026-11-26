/** Themes. The class on <html> selects the token set in index.css; "dark" also enables Tailwind's dark: variants. */
const KEY = "datapilot.theme";
export type Theme = "light" | "warm" | "dark";
export type ThemePref = Theme | "system";
export const THEMES: { id: ThemePref; label: string }[] = [{ id: "system", label: "System" }, { id: "light", label: "Light" }, { id: "warm", label: "Warm" }, { id: "dark", label: "Dark" }];
const CYCLE: Theme[] = ["light", "warm", "dark"];
const VALID = new Set<string>(["light", "warm", "dark", "system"]);

export const storedTheme = (): ThemePref => {
  try { const v = localStorage.getItem(KEY); return v && VALID.has(v) ? (v as ThemePref) : "system"; } catch { return "system"; }
};
/** "system" follows the operating system: dark or light. */
export const resolveTheme = (pref: ThemePref): Theme => (pref === "system" ? (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : pref);
export const isDark = (pref: ThemePref) => resolveTheme(pref) === "dark";
/** The theme currently applied to the page. */
export const activeTheme = (): Theme => { const c = document.documentElement.classList; return c.contains("dark") ? "dark" : c.contains("warm") ? "warm" : "light"; };
export const nextTheme = (t: Theme): Theme => CYCLE[(CYCLE.indexOf(t) + 1) % CYCLE.length];

function apply(t: Theme) {
  const root = document.documentElement;
  root.classList.remove("light", "warm", "dark");
  root.classList.add(t);
  root.dataset.theme = t;
}

/** Apply immediately and remember locally (works before login too). */
export function setTheme(pref: ThemePref) {
  try { localStorage.setItem(KEY, pref); } catch { /* private mode */ }
  apply(resolveTheme(pref));
  window.dispatchEvent(new Event("datapilot:theme"));
}
export function initTheme() {
  setTheme(storedTheme());
  // "System" must follow the OS when it switches between light and dark
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (storedTheme() === "system") setTheme("system"); });
}
