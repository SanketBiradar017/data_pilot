import { Coffee, Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { api, tokenStore } from "../api/client";
import { activeTheme, nextTheme, setTheme, type Theme } from "../lib/theme";

const META: Record<Theme, { label: string; Icon: typeof Sun }> = { light: { label: "Light", Icon: Sun }, warm: { label: "Warm", Icon: Coffee }, dark: { label: "Dark", Icon: Moon } };

/** One button that cycles Light -> Warm -> Dark. The icon shows the active theme; the tooltip names the next one. */
export function ThemeToggle({ className = "" }: { className?: string }) {
  const [theme, setThemeState] = useState<Theme>(activeTheme);
  useEffect(() => { const f = () => setThemeState(activeTheme()); window.addEventListener("datapilot:theme", f); return () => window.removeEventListener("datapilot:theme", f); }, []);
  const next = nextTheme(theme);
  const toggle = () => {
    setTheme(next);
    if (tokenStore.get()) api.put("/settings", { theme: next }).catch(() => undefined); // best-effort sync
  };
  const { Icon, label } = META[theme];
  return (
    <button onClick={toggle} aria-label={`Theme: ${label}. Switch to ${META[next].label}`} title={`${label} theme (click for ${META[next].label})`}
      className={`rounded-lg p-2 transition hover:bg-slate-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500/50 ${className}`}>
      <Icon className="h-4 w-4" />
    </button>
  );
}
