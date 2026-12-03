import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { get, fmt, RISK_NAMES, people } from "./api";
import { useApp, modeInfo } from "./context";
import { q } from "./Delta";
import { impactText } from "./ui";

/** Meldunek jednym klikiem — strona do druku / PDF dla bieżącego obszaru, trybu i wydania: sytuacja jednym zdaniem,
 *  zagrożenia × dni, ostrzeżenia i wodowskazy, zadania, zagrożona infrastruktura i obiekty wrażliwe, siły, pożary,
 *  podjednostki, tekst briefingu i miejsce na podpis. */

const LV = ["—", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
const addDays = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);

export default function Meldunek({ map, onClose }: { map: string | null; onClose: () => void }) {
  const { area, areaId, scenario, mode, deltaMeta, rday } = useApp();
  const [d, setD] = useState<any>(null);
  const [kids, setKids] = useState<any[]>([]);
  const [recs, setRecs] = useState<any[]>([]);
  const [brief, setBrief] = useState<any>(null);
  const [grid, setGrid] = useState<Record<string, number[]> | null>(null);
  const [prob, setProb] = useState<Record<string, (number | null)[]> | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const m = modeInfo(mode, deltaMeta);
  const scope = areaId !== "pl" ? areaId : undefined;

  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  useEffect(() => {
    const sq = { scenario: scenario ? encodeURIComponent(scenario) : undefined };
    get(q(`/api/area/${areaId}`, sq)).then((x) => {
      setD(x);
      // zagrożenia × dni w komórkach obszaru
      Promise.all([0, 1, 2, 3].map((k) => get(q("/api/delta/hazards", { k, scenario })).catch(() => []))).then((days) => {
        const own = x.cells ? new Set<string>(x.cells) : null;
        const g: Record<string, number[]> = {};
        const gp: Record<string, (number | null)[]> = {};
        x.hazards.forEach((h: any) => { g[h.hazard] = [1, 1, 1, 1]; gp[h.hazard] = [null, null, null, null]; });
        days.forEach((rows: any[], k) => rows.forEach((c) => {
          if (own && !own.has(c.h3)) return;
          for (const [hz, l] of Object.entries(c.lv as Record<string, number>)) if (g[hz]) g[hz][k] = Math.max(g[hz][k], l);
          for (const [hz, p] of Object.entries((c.pr || {}) as Record<string, number>)) if (gp[hz]) gp[hz][k] = Math.max(gp[hz][k] ?? 0, p);
        }));
        setGrid(g);
        setProb(gp);
      });
    }).catch((e) => setErr(String(e.message || e)));
    get(q(`/api/area/${areaId}/children`, sq)).then(setKids).catch(() => setKids([]));
    get(q("/api/delta/recommendations", { scenario, scope })).then((r) => setRecs((r || []).slice(0, 10))).catch(() => setRecs([]));
    get(q("/api/delta/briefing", { scenario, scope })).then(setBrief).catch(() => setBrief(null));
  }, [areaId, scenario]);

  const now = new Date().toLocaleString("pl-PL", { dateStyle: "short", timeStyle: "short" });
  const tag = m.kind === "exercise" ? "ĆWICZENIE" : m.kind === "replay" ? "ODTWORZENIE" : null;
  const st = d?.status;
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()} disabled={!d}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
        <span className="small muted">Meldunek składa się z danych bieżącego obszaru, trybu i wydania.</span>
      </div>
      <article className="print-page meldunek">
        {tag && <div className={`print-tag ${m.kind}`}>{tag} — {m.name}{rday ? ` · wydanie ${rday}` : ""} — nie stan rzeczywisty</div>}
        <header>
          <div className="eyebrow">Pożoga · meldunek sytuacyjny · {area.level_label}</div>
          <h1>{area.name}</h1>
          <div className="print-label">stan na {now}{d ? ` · wydanie ${d.issued} · horyzont 72 h` : ""}</div>
        </header>
        {err && <p>Nie udało się wczytać danych obszaru ({err}).</p>}
        {!d ? !err && <p>Wczytywanie…</p> : (
          <>
            <section className="m-situation">
              <h2>Sytuacja</h2>
              <p className="m-lead"><b>{st.text}.</b>{st.also?.length ? ` Także: ${st.also.join("; ")}.` : ""}
                {" "}Otwarte zadania: {d.recommendations.open}. Aktywne pożary: {fmt(d.fires.active)}.
                {d.hydro?.alarm + d.hydro?.warn > 0 ? ` Wodowskazy powyżej ostrzegawczego: ${d.hydro.alarm + d.hydro.warn}.` : ""}
                {st.people > 0 ? ` Ludność w strefie (szacunek): ${people(st.people)}${d.population ? ` z ${people(d.population, false)} w obszarze` : ""}.` : ""}</p>
            </section>
            <div className="m-two">
              {map && <figure><img src={map} alt="Mapa obszaru" /><figcaption>Mapa: najwyższy poziom zagrożenia w komórkach ~36 km².</figcaption></figure>}
              <section>
                <h2>Zagrożenia według dni</h2>
                <table className="m-grid"><thead><tr><th>zagrożenie</th>{[0, 1, 2, 3].map((k) => <th key={k}>{addDays(d.issued, k).slice(5)}</th>)}</tr></thead>
                  <tbody>{d.hazards.map((h: any) => (
                    <tr key={h.hazard}><td>{h.name}</td>{(grid?.[h.hazard] || [h.level, null, null, null]).map((l: any, k: number) => (
                      <td key={k} className={l >= 2 ? `m-l${l}` : ""}>{l == null ? "…" : LV[l]}
                        {prob?.[h.hazard]?.[k] != null && <span className="m-p" title="szansa ≥ umiarkowane (prognoza zespołowa / model skutków)"> · {Math.round(prob[h.hazard][k]! * 100)}%</span>}</td>))}</tr>
                  ))}</tbody>
                </table>
                {prob && Object.values(prob).some((v) => v.some((p) => p != null)) && <p className="small">Procent — szansa poziomu ≥ umiarkowane (51 scenariuszy prognozy zespołowej ECMWF lub model skutków).</p>}
              </section>
            </div>
            <section>
              <h2>Ostrzeżenia i wodowskazy</h2>
              {!d.warnings?.items?.length ? <p>Brak obowiązujących ostrzeżeń.</p> : (
                <ul>{d.warnings.items.map((w: any, i: number) => <li key={i}>{w.level > 0 ? `st. ${w.level} · ` : ""}{w.event} — do {w.valid_to ?? "odwołania"}</li>)}</ul>
              )}
              {d.hydro?.items?.length > 0 && <p>Wodowskazy: {d.hydro.items.slice(0, 8).map((x: any) => `${x.name} ${fmt(x.level_cm)} cm (${x.level >= 4 ? "alarm." : x.level === 3 ? "ostrz." : "rośnie"})`).join("; ")}.</p>}
            </section>
            <section>
              <h2>Zadania (10 najważniejszych)</h2>
              {!recs.length ? <p>Brak zadań w horyzoncie.</p> : (
                <table><thead><tr><th>#</th><th>zadanie</th><th>obszar</th><th>ludność</th><th>pierwsze działanie</th><th>status</th></tr></thead><tbody>
                  {recs.map((r) => <tr key={r.id}><td>{r.rank}</td><td>{r.title}{r.impact ? ` — ${impactText(r.impact)}` : ""}</td><td>{r.area_name}</td><td>{r.people ? people(r.people, false) : "—"}</td><td>{r.actions?.[0]}</td><td>{r.status || "nowa"}</td></tr>)}
                </tbody></table>
              )}
            </section>
            <div className="m-two">
              <section>
                <h2>Zagrożona infrastruktura</h2>
                {d.infra.total === 0 ? <p>Brak obiektów krytycznych w strefach zagrożenia ≥ wysokie.</p> : (
                  <>
                    <p>{fmt(d.infra.total)} obiektów (krytyczność 3: {fmt(d.infra.crit3)}). {Object.entries(d.infra.by_sector).map(([s, n]) => `${s}: ${n}`).join(", ")}.</p>
                    <ul>{d.infra.top.slice(0, 6).map((o: any) => <li key={o.id}>{o.name || o.label} — {o.hazard_name.toLowerCase()} {LV[o.level]}</li>)}</ul>
                  </>
                )}
                {d.vulnerable && <p>Obiekty wrażliwe: {d.vulnerable.kinds.filter((k: any) => k.n).map((k: any) => `${k.label.toLowerCase()} ${k.n}${k.in_q1 + k.in_hazard ? ` (zagrożone ${Math.max(k.in_q1, k.in_hazard)})` : ""}`).join(", ") || "brak w OSM"}.</p>}
              </section>
              <section>
                <h2>Siły i środki · pożary</h2>
                <p>Jednostki gotowe: {fmt(d.forces.ready)} z {fmt(d.forces.total)}{d.forces.sample ? " (rejestr — dane przykładowe)" : ""}.
                  {d.stations ? ` Na terenie: ${d.stations.psp} PSP, ${d.stations.osp} OSP.` : ""}
                  {d.stations?.psp_minutes ? ` Dojazd PSP: ${fmt(d.stations.psp_minutes[0], 0)}–${fmt(d.stations.psp_minutes[1], 0)} min.` : ""}</p>
                {d.forces.deficits?.length > 0 && <p>Deficyty: {d.forces.deficits.join("; ")}.</p>}
                <p>Pożary ({d.fires.day}): aktywne {fmt(d.fires.active)}, wykrycia 24 h {fmt(d.fires.hs_24h)}, najwyższe ryzyko {d.fires.risk_max != null ? RISK_NAMES[d.fires.risk_max] : "—"}.</p>
              </section>
            </div>
            {kids.length > 0 && (
              <section>
                <h2>{d.child_label === "gmina" ? "Gminy" : d.child_label === "komenda PSP" ? "Komendy PSP" : "Województwa"} z zagrożeniem ≥ umiarkowane</h2>
                <p>{kids.filter((k) => k.level_max >= 2).slice(0, 20).map((k) => `${k.short} (${LV[k.level_max]}${k.when ? `, ${k.when}` : ""})`).join("; ") || "brak"}.</p>
              </section>
            )}
            <section>
              <h2>Briefing</h2>
              <pre>{brief?.text ?? "—"}</pre>
            </section>
            <section className="m-sign">
              <div>Sporządził(a): ______________________________</div>
              <div>Godzina przekazania: ____________</div>
            </section>
          </>
        )}
        <footer className="small">
          Poziomy i zadania wylicza deterministyczny silnik Delta z jawnych progów; wspierają decyzję, nie zastępują jej.
          Źródła: IMGW-PIB, Open-Meteo, ISOK (Wody Polskie), OpenStreetMap, NASA FIRMS. Wygenerowano {now}.
        </footer>
      </article>
    </div>,
    document.body,
  );
}
