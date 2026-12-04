import { useSyncExternalStore } from "react";
import { useAuth } from "./auth";
import { useApp } from "./context";

/** Profil widoku: kto patrzy (dyżurny KP, KW, KG, prewencja, analityk). Ten sam stan sytuacji, inna ważność:
 *  profil wybiera domyślny zestaw warstw mapy i przydziela pozycje listy „Teraz” do pasm (działaj / obserwuj / tło).
 *  Wybór automatyczny: rola konta, potem szczebel obszaru. Ręczny wybór („Widok jak: …”) jest zapamiętany
 *  w przeglądarce i zawsze widoczny jako zmieniony — z przyciskiem powrotu do automatycznego. */
export type ProfileId = "kp" | "kw" | "kg" | "prewencja" | "analityk";
export const PROFILES: Record<ProfileId, { label: string; short: string; preset: string; hint: string }> = {
  kp: { label: "Dyżurny SK KP (komenda)", short: "dyżurny KP", preset: "akcje",
    hint: "akcje, zgłoszenia, siły i pokrycie, zagrożenia 0–24 h w komendzie" },
  kw: { label: "Dyżurny SK KW (województwo)", short: "dyżurny KW", preset: "przeglad",
    hint: "zdarzenia do zameldowania wyżej, luki sił, zagrożenia ≥ wysokie w 72 h; małe zdarzenia zagregowane" },
  kg: { label: "KCKRiOL (kraj)", short: "KCKRiOL", preset: "przeglad",
    hint: "tylko wyjątki: duże zdarzenia, województwa z poziomem ≥ wysokie, przesunięcia sił" },
  prewencja: { label: "Prewencja (czynności kontrolno-rozpoznawcze)", short: "prewencja", preset: "przeglad",
    hint: "terminy kontroli, karty obiektów przy zdarzeniach, obiekty w strefach zagrożenia" },
  analityk: { label: "Analityk / obserwator", short: "analityk", preset: "przeglad",
    hint: "jak szczebel, a do tego stan źródeł danych wysoko" },
};
export const PROFILE_IDS = Object.keys(PROFILES) as ProfileId[];

const KEY = "pozoga.profile";
const subs = new Set<() => void>();
let manual: ProfileId | null = (() => {
  try { const v = localStorage.getItem(KEY); return v && v in PROFILES ? (v as ProfileId) : null; } catch { return null; }
})();

export function setProfile(p: ProfileId | null) {
  manual = p;
  try { p ? localStorage.setItem(KEY, p) : localStorage.removeItem(KEY); } catch { /* bez zapamiętania */ }
  subs.forEach((f) => f());
}
const useManual = () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => manual);

/** Profil wynikający z roli i szczebla (bez ręcznego wyboru). */
export function autoProfile(role: string | null | undefined, level: string): ProfileId {
  if (role === "prewencja") return "prewencja";
  if (role === "analityk" || role === "obserwator") return "analityk";
  return level === "pl" ? "kg" : level === "woj" ? "kw" : "kp";
}

export function useProfile(): { id: ProfileId; auto: ProfileId; manual: boolean; why: string } {
  const m = useManual();
  const { user } = useAuth();
  const { area } = useApp();
  const auto = autoProfile(user?.role, area.level);
  const why = user && (user.role === "prewencja" || user.role === "analityk" || user.role === "obserwator")
    ? `z roli konta (${user.role_label})` : `ze szczebla obszaru (${area.level === "pl" ? "kraj" : area.level === "woj" ? "województwo" : area.level === "kppsp" ? "komenda" : "gmina"})`;
  return { id: m ?? auto, auto, manual: !!m && m !== auto, why };
}
