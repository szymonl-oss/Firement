import React, { useEffect, useState } from "react";
import { get, STATIC } from "../api";
import { GROUPS } from "./catalog";
import { setFocusMask, useFocusMask } from "../ui";
import { ageText } from "../Teraz";

/** Legenda „Co widzisz”: dla każdej włączonej warstwy — ile pokazano, ile ukrył filtr i dlaczego (z „pokaż”),
 *  skąd dane i jak są świeże. Stała, zwijana; zastępuje przejściowe notki o ukrytych elementach. */
export type LegendRow = { id: string; shown?: string; hidden?: { text: string; action?: { label: string; fn: () => void } } };
export type SourceSt = { id: string; name: string; status: string; at: string | null; layers: string[] };

const LABEL: Record<string, string> = Object.fromEntries(GROUPS.flatMap((g) => g.layers.map((l) => [l.id, l.label])));
const KEY = "pozoga.legend2";   // domyślnie zwinięta: jedna linijka, szczegóły po kliknięciu

/** Stan źródeł (raz na sesję mapy, odświeżany co 5 min) — wiek danych przy warstwie i przygaszenie nieaktualnych. */
export function useSourceStatus(): Record<string, SourceSt> {
  const [m, setM] = useState<Record<string, SourceSt>>({});
  useEffect(() => {
    let on = true;
    const load = () => get("/api/sources/status").then((d: any) => {
      if (!on) return;
      const out: Record<string, SourceSt> = {};
      for (const s of d.sources) for (const l of s.layers) if (!out[l] || rank(s.status) > rank(out[l].status)) out[l] = s;
      setM(out);
    }).catch(() => undefined);
    load();
    const t = window.setInterval(load, 300_000);
    return () => { on = false; window.clearInterval(t); };
  }, []);
  return m;
}
const rank = (s: string) => ({ aktualne: 0, "opóźnione": 1, brak: 2, nieaktualne: 3 } as Record<string, number>)[s] ?? 0;
export const isStale = (s?: SourceSt) => !!s && !STATIC && s.status === "nieaktualne";

export function MapLegend({ on, rows, src, areaOutline, modeNote, action }: { on: Set<string>; rows: LegendRow[]; src: Record<string, SourceSt>;
  areaOutline: boolean; modeNote?: string | null;
  action?: { label: string; extra: string[]; off: boolean; toggle: () => void } | null }) {
  const [open, setOpen] = useState(() => { try { return localStorage.getItem(KEY) === "1"; } catch { return false; } });
  const mask = useFocusMask();
  const toggle = () => { const v = !open; setOpen(v); try { localStorage.setItem(KEY, v ? "1" : "0"); } catch { /* */ } };
  const byId = new Map(rows.map((r) => [r.id, r]));
  const ids = [...on].filter((id) => LABEL[id] || id.startsWith("infra:"));
  const hiddenN = rows.filter((r) => r.hidden && on.has(r.id)).length;
  return (
    <div className={`map-legend small ${open ? "open" : ""}`} aria-label="Co widzisz na mapie">
      <button className="legend-head" onClick={toggle} aria-expanded={open}>
        <b>Co widzisz</b><span className="muted"> · warstw {ids.length}{hiddenN ? ` · ukryte przez filtr w ${hiddenN}` : ""}</span>
        <span aria-hidden>{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <div className="legend-body">
          {modeNote && <p className="legend-mode">{modeNote}</p>}
          {action && <p className="legend-mode">{action.label}{" "}<button className="link" onClick={action.toggle}>{action.off ? "włącz" : "wyłącz"}</button></p>}
          {ids.length === 0 && <p className="muted">Żadna warstwa nie jest włączona.</p>}
          <ul>
            {ids.map((id) => {
              const r = byId.get(id), s = src[id];
              return (
                <li key={id} className={isStale(s) ? "stale" : ""}>
                  <span className="lg-name">{LABEL[id] ?? (id.startsWith("infra:") ? `obiekty: ${id.slice(6).replace(/_/g, " ")}` : id)}</span>{action?.extra.includes(id) && <span className="muted"> · tryb akcji</span>}{r?.shown && <span className="muted"> · {r.shown}</span>}
                  {r?.hidden && <div className="lg-hidden">ukryte: {r.hidden.text}{r.hidden.action &&
                    <> <button className="link" onClick={r.hidden.action.fn}>{r.hidden.action.label}</button></>}</div>}
                  {s && <div className="muted lg-src">{s.name}: {s.at ? `dane ${ageText(s.at)}` : s.status === "brak" ? "brak danych" : "dane są, data wyciągu nieznana"}
                    {s.status !== "aktualne" && <> · <span className={`src-st ${s.status === "opóźnione" ? "late" : s.status === "brak" ? "none" : "stale"}`}>{s.status}</span></>}
                    {isStale(s) && " — warstwa przygaszona"}</div>}
                </li>);
            })}
          </ul>
          {areaOutline && <label className="lg-mask"><input type="checkbox" checked={mask} onChange={(e) => setFocusMask(e.target.checked)} />
            {" "}przyciemnij teren poza obszarem</label>}
          {STATIC && <p className="muted">Demo: wiek danych liczony od przygotowania danych demonstracyjnych.</p>}
        </div>)}
    </div>
  );
}
