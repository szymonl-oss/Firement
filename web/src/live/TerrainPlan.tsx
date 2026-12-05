import React from "react";
import { via } from "../map/route";
import { hm, nowMs, useLive, type Tactical, type TerrainPlan as Plan, type TerrainSite } from "./store";

/** Plan terenowy (AI) w karcie zdarzenia: trasy dojazdu sił po grafie drogowym (zamknięcia, dojazd od nawietrznej),
 *  ewakuacja (miejsca zbiórki z pojemnością, szacunek czasu, kolizje z dojazdem), terminy ewakuacji z modelu pożaru,
 *  warianty miejsca SD i PPS z uzasadnieniem. Liczby są poglądowe — decyzje podejmuje dowodzący (propozycje AI). */

const n1 = (x: number) => x.toLocaleString("pl-PL", { maximumFractionDigits: 1 });
const ASSUME_PL: Record<string, string> = { prep_min: "powiadomienie i przygotowanie [min]", persons_per_vehicle: "osób na samochód",
  m2_per_person: "m² na osobę w miejscu zbiórki", unknown_capacity: "pojemność obiektu bez obrysu [os.]", margin_min: "zapas przy terminie ewakuacji [min]",
  zone_buffer_m: "odległość miejsca zbiórki od strefy [m]", max_shelter_km: "maks. odległość miejsca zbiórki [km]" };

function left(iso: string) {
  const m = Math.round((new Date(iso).getTime() - nowMs()) / 60000);
  return m <= 0 ? <b className="err">termin minął — decyzja teraz</b> : <span>za <b>{m} min</b></span>;
}

function Sites({ title, items }: { title: string; items: TerrainSite[] }) {
  if (!items.length) return null;
  return (
    <div className="tp-sites">
      <b className="small">{title}</b>
      <ol className="small">{items.map((o) => (
        <li key={o.rank}><span className="tp-score" title="ocena wielokryterialna (wagi jawne)">{n1(o.score)}/{n1(o.max_score)}</span>{" "}
          {o.why.slice(0, 4).join("; ")}</li>))}</ol>
    </div>
  );
}

/** Zamknięcia: strefy, rysunek, pożar, hazmat wprost; zgłoszenia „droga zablokowana” (niepotwierdzone) zebrane w jedną pozycję. */
function Closures({ items }: { items: Plan["closures"] & {} }) {
  const calls = items.filter((c) => c.kind === "zgloszenie"), rest = items.filter((c) => c.kind !== "zgloszenie");
  return (
    <div className="small tp-closures"><b>Zamknięcia w trasowaniu:</b>{" "}
      {rest.map((c) => `${c.label}${c.mode === "penalty" ? " (kara czasu)" : ""}`).join("; ")}
      {calls.length > 0 && (
        <details><summary>{rest.length ? "oraz " : ""}zgłoszenia „droga zablokowana” — {calls.length} (niepotwierdzone, kara czasu do potwierdzenia na mapie)</summary>
          <ul>{calls.map((c, i) => <li key={i}>{c.label.replace(/^zgłoszenie (#\d+): droga zablokowana — /, "$1 ").replace(/ \(niepotwierdzone\)$/, "")}</li>)}</ul>
        </details>)}
    </div>
  );
}

export function TerrainPanel({ id, t, write, busy, run }: { id: number; t: Tactical; write: boolean; busy: boolean;
  run: (f: () => Promise<Tactical>) => Promise<void> }) {
  const { source } = useLive();
  const p: Plan | null | undefined = t.terrain;
  const canCompute = write && !!source.tactical?.terrain;
  if (!p && !canCompute) return null;
  const a = p?.approach, ev = p?.evacuation;
  return (
    <section className="tp" aria-label="Plan terenowy AI">
      <div className="tp-head">
        <h4><span className="ai-tag">AI</span> Plan terenowy</h4>
        {canCompute && <button className="btn small primary" disabled={busy} onClick={() => run(() => source.tactical!.terrain!(id))}
          title="Trasy dojazdu, zamknięcia, ewakuacja, terminy, miejsce SD i PPS — wynik trafia jako propozycje do decyzji">
          {busy ? "Liczę…" : p ? "Przelicz plan" : "AI: plan terenowy"}</button>}
      </div>
      {!p && <p className="small muted">Trasy dojazdu sił po drogach (z zamknięciami), plan ewakuacji, terminy i miejsca SD/PPS — kliknij, żeby policzyć.</p>}
      {p && !p.available && <p className="small muted">Plan niedostępny: {p.reason}</p>}
      {p?.available && (
        <>
          <p className="small muted">Policzono {hm(p.computed_at)}{p.graph ? ` · graf: ${p.graph}` : ""} · propozycje czekają na decyzję dowodzącego.</p>
          {a && a.routes.length > 0 && (
            <>
              <table className="tp-routes small">
                <caption>Dojazd sił do: {a.target.label}{a.upwind.on ? ` · od nawietrznej (wiatr z ${Math.round(a.upwind.wind_from || 0)}°)` : ""}</caption>
                <thead><tr><th>zastęp</th><th>ETA</th><th>km</th><th>przez</th></tr></thead>
                <tbody>{a.routes.map((r) => (
                  <tr key={r.unit_id} className={r.error ? "err" : ""}>
                    <td>{r.unit_name}<span className="muted"> · {r.stage}</span></td>
                    {r.error ? <td colSpan={3}>{r.error}</td> : <>
                      <td><b>{Math.round(r.eta_min!)} min</b>{r.detour_min ? <span className="err"> (+{Math.round(r.detour_min)} objazd)</span> : null}</td>
                      <td>{n1(r.length_km!)}</td>
                      <td>{via(r.streets || []).join(" → ")}
                        {(r.warnings || []).length > 0 && <span className="muted"> · {(r.warnings || []).map((w) => w.text).join("; ")}</span>}</td>
                    </>}
                  </tr>))}</tbody>
              </table>
            </>
          )}
          {(p.closures || []).length > 0 && <Closures items={p.closures!} />}
          {ev && (
            <div className="tp-evac">
              <b className="small">Ewakuacja — {ev.zone_label}</b>
              {ev.note ? <p className="small muted">{ev.note}</p> : (
                <>
                  <p className="small">Ok. <b>{ev.population} os.</b> w {ev.clusters} skupiskach
                    {ev.clearance_min ? <> · szacunek <b>{ev.clearance_min[0]}–{ev.clearance_min[1]} min</b></> : null}
                    {ev.unreached ? <span className="err"> · bez dojazdu: {ev.unreached} os.</span> : null}</p>
                  <ul className="small tp-groups">{ev.groups.map((g, i) => (
                    <li key={i}><b>{g.shelter.name || g.shelter.label}</b> ({g.shelter.label}, {g.shelter.capacity_known ? "" : "szac. "}pojemność {g.shelter.capacity})
                      {" — "}{g.pop} os., {g.clearance_min[0]}–{g.clearance_min[1]} min, {g.main_route.streets.join(" → ")}
                      {g.over_capacity && <span className="err"> · ponad pojemność</span>}</li>))}</ul>
                  {ev.conflicts.length > 0 && <ul className="small tp-conf">{ev.conflicts.map((c, i) => <li key={i} className="err">{c.text}</li>)}</ul>}
                </>
              )}
            </div>
          )}
          {(p.triggers || []).length > 0 && (
            <div className="tp-trig">
              <b className="small">Terminy ewakuacji (model pożaru, bez działań gaśniczych)</b>
              <ul className="small">{p.triggers!.map((x) => (
                <li key={x.place}><b>{x.place}</b> (ok. {x.pop} os.): ogień ok. {hm(x.fire_at)} · decyzja najpóźniej {hm(x.latest)} — {left(x.latest)}
                  <span className="muted"> · do: {x.shelter}</span></li>))}</ul>
            </div>
          )}
          {p.sites && <>
            <Sites title="Stanowisko dowodzenia — warianty (SD1–3 na mapie)" items={p.sites.sd} />
            <Sites title="Punkt przyjęcia sił — warianty (PPS1–3 na mapie)" items={p.sites.pps} />
          </>}
          <details className="small tp-assume">
            <summary>Metoda i założenia</summary>
            <p>Trasy: graf dróg OSM (skrzyżowania, jednokierunkowe, limity masy i wysokości, brody), prędkości wg klasy drogi, profil pojazdu
              (masa i wysokość — wartości typowe, założenie). Zamknięcia: strefy z mapy, „droga zamknięta”, zgłoszenia „blokuje drogę”
              (niepotwierdzone — kara czasu), hazmat, zasięg pożaru 1 h (zakaz) i 3 h (kara), zalew z satelity.
              Linia wzroku SD — po rzeźbie terenu, bez drzew i budynków.</p>
            {p.assumptions && <ul>{Object.entries(p.assumptions).filter(([k]) => ASSUME_PL[k]).map(([k, v]) => <li key={k}>{ASSUME_PL[k]}: <b>{String(v)}</b></li>)}</ul>}
          </details>
        </>
      )}
    </section>
  );
}
