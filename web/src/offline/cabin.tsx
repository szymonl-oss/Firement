/** Tryb kabiny (etap Y2): wysoki kontrast, duże przyciski, tryb nocny (przyciemniona mapa) i karta czytana głosem
 *  tylko z lokalnych głosów systemu (speechSynthesis, localService) — tekst nie wychodzi do sieci. Stan w localStorage. */
import { useEffect, useState, useSyncExternalStore } from "react";

const KEY = "pozoga.cabin";
type Cabin = { on: boolean; night: boolean };
let st: Cabin = (() => { try { return { on: false, night: false, ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { on: false, night: false }; } })();
const subs = new Set<() => void>();
const apply = () => {
  document.body.classList.toggle("cabin", st.on);
  document.body.classList.toggle("cabin-night", st.on && st.night);
};
apply();
export function setCabin(p: Partial<Cabin>) {
  st = { ...st, ...p };
  try { localStorage.setItem(KEY, JSON.stringify(st)); } catch { /* */ }
  apply();
  subs.forEach((f) => f());
}
export const useCabin = () => useSyncExternalStore((f) => (subs.add(f), () => subs.delete(f)), () => st);

/** Stan sieci przeglądarki (navigator.onLine; „online” nie gwarantuje zasięgu — SW i tak sięga po kopię po 6 s). */
export function useOnline(): boolean {
  const [on, setOn] = useState(typeof navigator === "undefined" ? true : navigator.onLine);
  useEffect(() => {
    const a = () => setOn(true), b = () => setOn(false);
    window.addEventListener("online", a); window.addEventListener("offline", b);
    return () => { window.removeEventListener("online", a); window.removeEventListener("offline", b); };
  }, []);
  return on;
}

/** Lokalny polski głos systemu albo null (głosy sieciowe — np. Google w Chrome — pomijamy). */
export function localVoice(): Promise<SpeechSynthesisVoice | null> {
  if (typeof speechSynthesis === "undefined") return Promise.resolve(null);
  const pick = () => speechSynthesis.getVoices().filter((v) => v.localService && /^pl/i.test(v.lang))[0] || null;
  const v = pick();
  if (v || speechSynthesis.getVoices().length) return Promise.resolve(v);
  return new Promise((res) => {
    const t = setTimeout(() => res(pick()), 1500);
    speechSynthesis.addEventListener("voiceschanged", () => { clearTimeout(t); res(pick()); }, { once: true });
  });
}

/** Czytanie tekstu zdaniami (krótsze wypowiedzi — mniej zacięć syntezatora). Zwraca funkcję zatrzymania. */
export async function speak(text: string): Promise<{ ok: boolean; why?: string; stop: () => void }> {
  const v = await localVoice();
  if (!v) return { ok: false, why: "brak lokalnego głosu polskiego w systemie (głosy sieciowe pomijamy — tekst nie wychodzi z urządzenia)", stop: () => {} };
  speechSynthesis.cancel();
  for (const s of text.split(/(?<=[.:;])\s+|\n+/).map((x) => x.trim()).filter(Boolean)) {
    const u = new SpeechSynthesisUtterance(s);
    u.voice = v; u.lang = v.lang; u.rate = 1.0;
    speechSynthesis.speak(u);
  }
  return { ok: true, stop: () => speechSynthesis.cancel() };
}
