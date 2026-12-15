import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, type ReactNode } from "react";
import { api } from "../api/client";
import { brandScale, isCustomBrand } from "./brand";
import { activeTheme } from "./theme";
import type { PlatformInfo } from "./types";

const FALLBACK: PlatformInfo = { app_name: "DataPilot AI", tagline: "", primary_color: "", logo_url: "", support_email: "", maintenance_mode: false, maintenance_message: "", announcement: "", announcement_tone: "info", email_verification: false, registration_open: true };
const Ctx = createContext<PlatformInfo>(FALLBACK);
export const usePlatform = () => useContext(Ctx);

export function PlatformProvider({ children }: { children: ReactNode }) {
  const { data } = useQuery({ queryKey: ["platform"], staleTime: 60_000, retry: 0, queryFn: () => api.get<PlatformInfo>("/platform") });
  const p = data ?? FALLBACK;
  useEffect(() => { document.title = p.app_name; }, [p.app_name]);
  useEffect(() => {
    const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
    if (!link) return;
    if (p.logo_url) { link.type = ""; link.href = p.logo_url; } else { link.type = "image/svg+xml"; link.href = "/favicon.svg"; }
  }, [p.logo_url]);
  // An admin-chosen colour replaces the accent of whichever theme is active, with contrast kept readable; with none set, each theme keeps its own.
  useEffect(() => {
    const keys = ["--brand-400", "--brand-500", "--brand-600", "--brand-700", "--on-brand"];
    const apply = () => {
      const root = document.documentElement.style;
      if (isCustomBrand(p.primary_color)) Object.entries(brandScale(p.primary_color, activeTheme() === "dark")).forEach(([k, v]) => root.setProperty(k, v));
      else keys.forEach((k) => root.removeProperty(k));
    };
    apply();
    window.addEventListener("datapilot:theme", apply);
    return () => window.removeEventListener("datapilot:theme", apply);
  }, [p.primary_color]);
  return <Ctx.Provider value={p}>{children}</Ctx.Provider>;
}
