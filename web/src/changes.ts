/** „Co się zmieniło” (wariant „od mojej wizyty”) — migawka pulpitu w przeglądarce (localStorage) i różnice przy następnej wizycie.
 *  Wariant „od poprzedniego wydania” liczy serwer z archiwum wydań (pole issue_changes pulpitu). */

export type Snap = {
  at: string; issued: string;
  hz: Record<string, number>;               // zagrożenie → poziom 72 h
  recs: string[];                           // otwarte zadania
  fires: number;                            // aktywne pożary
  hydro: Record<string, [string, number]>;  // wodowskaz ≥ ostrzegawczy → [nazwa, poziom]
  kids: Record<string, [string, number]>;   // podjednostka → [nazwa, poziom]
};
export type Change = { text: string; dir: "up" | "down" | "new" | "info"; go?: { rec?: string; area?: string; panel?: string } };

const LV = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
const key = (area: string, mode: string) => `pozoga.seen.${area}.${mode || "live"}`;

export function snapshot(d: any, kids: any[] | null): Snap {
  return {
    at: new Date().toISOString(), issued: d.issued,
    hz: Object.fromEntries(d.hazards.map((h: any) => [h.hazard, h.level])),
    recs: d.recommendations.open_ids ?? d.recommendations.top_ids ?? d.recommendations.top.map((r: any) => r.id),
    fires: d.fires?.active ?? 0,
    hydro: Object.fromEntries((d.hydro?.items || []).filter((x: any) => x.level >= 3).map((x: any) => [String(x.id), [x.name, x.level]])),
    kids: Object.fromEntries((kids || []).map((k: any) => [k.id, [k.short, k.level_max]])),
  };
}

export function loadSnap(area: string, mode: string): Snap | null {
  try { const v = localStorage.getItem(key(area, mode)); return v ? JSON.parse(v) : null; } catch { return null; }
}
export function saveSnap(area: string, mode: string, s: Snap) {
  try { localStorage.setItem(key(area, mode), JSON.stringify(s)); } catch { /* tryb prywatny */ }
}

export function diff(prev: Snap, cur: Snap, d: any): Change[] {
  const out: Change[] = [];
  for (const h of d.hazards) {
    const a = prev.hz[h.hazard] ?? 1, b = cur.hz[h.hazard] ?? 1;
    if (a !== b) out.push({ text: `${h.name.toLowerCase()}: ${LV[a]} → ${LV[b]}`, dir: b > a ? "up" : "down", go: { panel: "warn" } });
  }
  const was = new Set(prev.recs);
  const added = cur.recs.filter((r) => !was.has(r));
  const gone = prev.recs.filter((r) => !cur.recs.includes(r)).length;
  if (added.length) out.push({ text: added.length === 1 ? "1 nowe zadanie" : `${added.length} nowe zadania`, dir: "new", go: { rec: added[0] } });
  if (gone) out.push({ text: gone === 1 ? "1 zadanie zamknięte lub nieaktualne" : `${gone} zadań zamkniętych lub nieaktualnych`, dir: "down" });
  if (cur.fires !== prev.fires) {
    const n = cur.fires - prev.fires;
    out.push({ text: n > 0 ? `+${n} ${n === 1 ? "aktywny pożar" : "aktywne pożary"}` : `${-n} pożarów mniej`, dir: n > 0 ? "up" : "down", go: { panel: "fires" } });
  }
  for (const lvl of [4, 3]) {
    const up = Object.entries(cur.hydro).filter(([id, [, l]]) => l === lvl && (prev.hydro[id]?.[1] ?? 0) < lvl).map(([, [n]]) => n);
    const what = lvl >= 4 ? "alarmowego" : "ostrzegawczego";
    if (up.length === 1) out.push({ text: `wodowskaz ${up[0]} powyżej stanu ${what}`, dir: "up", go: { panel: "warn" } });
    else if (up.length > 1) out.push({ text: `${up.length} ${plural(up.length)} powyżej stanu ${what} (${up.slice(0, 3).join(", ")}${up.length > 3 ? "…" : ""})`, dir: "up", go: { panel: "warn" } });
  }
  for (const [id, [name]] of Object.entries(prev.hydro)) {
    if (!cur.hydro[id]) out.push({ text: `wodowskaz ${name} poniżej ostrzegawczego`, dir: "down" });
  }
  for (const [id, [name, l]] of Object.entries(cur.kids)) {
    const p = prev.kids[id]?.[1];
    if (p != null && p !== l && Math.max(p, l) >= 2) out.push({ text: `${name}: ${LV[p]} → ${LV[l]}`, dir: l > p ? "up" : "down", go: { area: id } });
  }
  if (prev.issued !== cur.issued) out.unshift({ text: `nowe wydanie ${cur.issued} (poprzednio ${prev.issued})`, dir: "info" });
  // najpierw pogorszenia
  const rank = { info: -1, up: 0, new: 1, down: 3 };
  return out.sort((a, b) => rank[a.dir] - rank[b.dir]);
}

export function whenPl(iso: string) {
  return new Date(iso).toLocaleString("pl-PL", { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" });
}

function plural(n: number) {
  return n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? "wodowskazy" : "wodowskazów";
}
