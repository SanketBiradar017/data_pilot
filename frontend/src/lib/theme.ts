/** DataPilot AI has one theme: Soft Lavender + Grey (light). There is no dark mode and nothing to switch.
 *  Older versions saved "dark", "warm" or "system" as a preference; those values are ignored and the class on <html> is always cleared. */
export type Theme = "light";

export function initTheme() {
  const root = document.documentElement;
  root.classList.remove("dark", "warm");
  root.classList.add("light");
  root.dataset.theme = "light";
}
/** Kept so callers need no change: any request to switch theme resolves to the one theme. */
export const setTheme = (_pref?: unknown) => initTheme();
export const activeTheme = (): Theme => "light";
