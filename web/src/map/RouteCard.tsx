import React, { useEffect, useRef, useState } from "react";
import { fmt } from "../api";
import { Close } from "../icons";
import type { Overlay } from "./Place";
import { via as viaNames, type Profile } from "./route";
import { routeAB, type RouteOut as Out } from "./routeClient";

/** Trasa A→B dla profilu pojazdu (prawy klik na mapie → „Trasa stąd” / „Trasa tutaj”). Z serwerem: API na grafie całej
 *  Polski (`/api/route`); w demo: przeglądarka liczy na wycinku grafu obszaru ćwiczeń (Web Worker, te same czasy). */

type Pt = [number, number];
type R = { coords: Pt[]; time_s: number; length_m: number; streets: { name: string; m: number; named?: boolean }[]; warnings: string[] };

const PROFILES_FALLBACK: Profile[] = [
  { id: "lekki", label: "lekki (SLRt, SLOp)", mass_t: 3.5, height_m: 2.8, speed_mult: 0.95, unpaved_mult: 1.15, ford_ok: false },
  { id: "sredni", label: "średni (GBA)", mass_t: 14, height_m: 3.2, speed_mult: 1, unpaved_mult: 1.25, ford_ok: true },
  { id: "ciezki", label: "ciężki (GCBA)", mass_t: 18, height_m: 3.4, speed_mult: 1.1, unpaved_mult: 1.4, ford_ok: true },
  { id: "drabina", label: "drabina / podnośnik", mass_t: 16, height_m: 3.5, speed_mult: 1.1, unpaved_mult: 2, ford_ok: false },
  { id: "dowodzenie", label: "wóz dowodzenia", mass_t: 3.5, height_m: 2.9, speed_mult: 0.95, unpaved_mult: 1.2, ford_ok: false },
];

/** Końce trasy wskazane w kartach miejsca (przeżywają zamknięcie karty). */
export const routeEnds: { a: Pt | null; b: Pt | null } = { a: null, b: null };

const km = (m: number) => (m >= 1000 ? `${fmt(m / 1000, 1)} km` : `${Math.round(m)} m`);
const mins = (s: number) => `${Math.max(1, Math.round(s / 60))} min`;
const via = (r: R) => viaNames(r.streets, 4).join(" → ");

export function RouteCard({ a: a0, b: b0, setOverlay, onClose }: { a: Pt; b: Pt; setOverlay: (o: Overlay) => void; onClose: () => void }) {
  const [[a, b], setEnds] = useState<[Pt, Pt]>([a0, b0]);
  useEffect(() => setEnds([a0, b0]), [a0[0], a0[1], b0[0], b0[1]]);   // eslint-disable-line react-hooks/exhaustive-deps
  const [profile, setProfile] = useState("sredni");
  const [out, setOut] = useState<Out | null>(null);
  const [sel, setSel] = useState(0);
  const run = useRef(0);
  useEffect(() => {
    const k = ++run.current;
    setOut(null); setSel(0);
    routeAB(a, b, profile, { alt: 2 }).then((r) => { if (k === run.current) setOut(r); });
  }, [a[0], a[1], b[0], b[1], profile]);   // eslint-disable-line react-hooks/exhaustive-deps
  const all = out?.best ? [out.best, ...out.alts] : [];
  useEffect(() => {
    setOverlay({ type: "route", point: a, point2: b, paths: all.map((r, i) => ({ path: r.coords, main: i === sel })) });
  }, [out, sel]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => setOverlay(null), []);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="card route-card">
      <div className="card-head"><h2>Trasa</h2><button className="icon-btn" onClick={onClose} aria-label="Zamknij"><Close /></button></div>
      <label className="small">Pojazd <select value={profile} onChange={(e) => setProfile(e.target.value)}>
        {PROFILES_FALLBACK.map((p) => <option key={p.id} value={p.id}>{p.label} — {p.mass_t} t, {p.height_m} m</option>)}</select></label>
      {!out ? <p className="small muted">Liczę trasę…</p> : out.error && !out.best ? <p className="small err">{out.error}</p> : (
        <ol className="route-list">
          {all.map((r, i) => (
            <li key={i} className={i === sel ? "on" : ""}>
              <button className="link" onClick={() => setSel(i)} aria-pressed={i === sel}>
                <b>{mins(r.time_s)}</b> · {km(r.length_m)} {i ? <span className="muted">(alternatywa)</span> : null}</button>
              <div className="small">{via(r)}</div>
              {r.warnings.length > 0 && <div className="small err">{r.warnings.join("; ")}</div>}
            </li>))}
        </ol>
      )}
      <div className="btn-row">
        <button className="btn small" onClick={() => setEnds([b, a])}>Zamień kierunek</button>
      </div>
      <p className="small muted">Graf dróg OpenStreetMap: jednokierunkowe, limity masy i wysokości, brody; prędkości wg klasy drogi i profilu
        (masa i wysokość pojazdu — wartości typowe, założenie). {out?.via === "demo" ? `W demo: liczone w przeglądarce (${out.graph || "wycinek grafu"}), początek i koniec dociągnięte do najbliższego skrzyżowania; bez dróg leśnych i wewnętrznych poza obszarem ćwiczeń.` : ""}
        {" "}Czas bez sygnałów uprzywilejowania i korków — orientacyjny.</p>
    </div>
  );
}
