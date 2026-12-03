import { useSyncExternalStore } from "react";

/** Motyw: „dzień” (jasny, domyślny — sala odpraw, druk) albo „noc” (przygaszony, dyżur nocny). Zapamiętany
 *  w przeglądarce; bez wyboru — zgodnie z ustawieniem systemu. */
export type Theme = "light" | "dark";
const KEY = "pozoga.theme";
const subs = new Set<() => void>();

function initial(): Theme {
  try {
    const t = localStorage.getItem(KEY);
    if (t === "light" || t === "dark") return t;
  } catch { /* prywatny tryb */ }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

let cur: Theme = initial();
document.documentElement.dataset.theme = cur;

export function setTheme(t: Theme) {
  cur = t;
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem(KEY, t); } catch { /* bez zapamiętania */ }
  subs.forEach((f) => f());
}

export function useTheme(): Theme {
  return useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => cur);
}

export const getTheme = () => cur;

/** Podkład mapy do motywu. */
export const BASEMAP: Record<Theme, string> = {
  light: "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
  dark: "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
};

/** Kolor obrysów i zaznaczeń na mapie (kontrastowy do podkładu). */
export const INK: Record<Theme, [number, number, number]> = { light: [26, 30, 35], dark: [239, 239, 239] };
