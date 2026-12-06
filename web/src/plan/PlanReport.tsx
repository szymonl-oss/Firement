/** Gotowy plan: raport (3 zdania na górze, sekcje z „Na podstawie”, etykiety) dla zagrożenia z prognozy 72 h albo dla
 *  trwającego zdarzenia. Ten sam komponent rysuje wersję do druku (A4). */
import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { BasisView } from "../live/ai";
import { fmt } from "../api";
import { Close } from "../icons";

const LABEL_WARN = new Set(["dane przykładowe", "założenie", "ćwiczenie", "prognoza niepewna", "dane niekompletne"]);

function Sec({ title, basis, labels, children, id }: { title: string; basis?: any[]; labels?: string[]; children: React.ReactNode; id: string }) {
  return (
    <section className="plan-sec" data-sec={id}>
      <h3>{title}</h3>
      {children}
      {basis !== undefined && <BasisView basis={basis} labels={labels} />}
    </section>
  );
}

const n = (x: any) => (x == null ? "—" : fmt(x));

function DeltaBody({ p, onDecision }: { p: any; onDecision?: (id: string) => void }) {
  const s = p.situation, im = p.impact, f = p.forces;
  return (
    <>
      <Sec id="sytuacja" title="Sytuacja" basis={s.basis}>
        <p><b>{s.hazard_name}: {s.level_name}</b>{s.mech_name ? ` (${s.mech_name})` : ""} · szczyt {s.peak_when} ({s.peak})
          · okno {s.window?.[0]} – {s.window?.[1]} · {n(s.cells)} komórek strefy, {n(s.cells_l3)} ≥ wysokie</p>
        {s.prob && <p className="small">Prawdopodobieństwo: do {Math.round(s.prob.max * 100)}% — {s.prob.opis}.</p>}
        {s.reasons?.length > 0 && <ul className="small">{s.reasons.slice(0, 8).map((r: string) => <li key={r}>{r}</li>)}</ul>}
        {s.sources?.length > 0 && <p className="small muted">Świeżość źródeł: {s.sources.map((x: any) => `${x.name} — ${x.status}`).join(" · ")}</p>}
      </Sec>
      <Sec id="skutki" title="Skutki — ludzie, obiekty, infrastruktura" basis={im.basis}>
        <p>Ludność w strefie: <b>ok. {n(im.people)}</b> · budynki: {n(im.evidence?.["budynki_w_strefie"])}
          {im.evidence?.["budynki_w_strefie_ISOK_Q1"] != null ? ` · w strefie zalewowej Q 1%: ${n(im.evidence["budynki_w_strefie_ISOK_Q1"])} bud.` : ""}</p>
        {im.objects.categories.length > 0 ? (
          <table className="plan-table small"><thead><tr><th>kategoria</th><th>obiekty</th><th>najczęstsze</th></tr></thead><tbody>
            {im.objects.categories.map((c: any) => (
              <tr key={c.id}><td><i className="plan-swatch" style={{ background: c.kolor }} />{c.nazwa}</td>
                <td>{c.n}{c.n_q1 != null ? ` (Q 1%: ${c.n_q1})` : ""}{c.uczniowie ? ` · ${n(c.uczniowie)} uczniów` : ""}</td>
                <td>{c.rodzaje.slice(0, 3).map((r: any) => `${r.rodzaj} ${r.n}`).join(", ")}</td></tr>))}
          </tbody></table>) : <p className="small muted">Brak obiektów z katalogu PSP w komórkach strefy.</p>}
        {im.infra?.n > 0 && <p className="small">Infrastruktura krytyczna: <b>{im.infra.n}</b> obiektów — {im.infra.title}</p>}
      </Sec>
      <Sec id="sily" title="Siły i środki" basis={f.basis} labels={f.labels}>
        <p>{f.n_psp} JRG PSP z dojazdem do strefy ≤ {f.reach_min} min · {f.n_osp} OSP KSRG w strefie i obok · gotowe zastępy: {f.ready_units}</p>
        {f.balance?.length > 0 && <table className="plan-table small"><thead><tr><th>sprzęt</th><th>potrzeba (założenie)</th><th>gotowy w zasięgu</th><th>brak</th></tr></thead><tbody>
          {f.balance.map((b: any) => <tr key={b.type} className={b.short ? "short" : ""}><td>{b.name}</td><td>{b.need}</td><td>{b.ready}</td><td>{b.short || "—"}</td></tr>)}
        </tbody></table>}
        {f.moves?.length > 0 && <ul className="small">{f.moves.map((m: any, k: number) => <li key={k}>Przesunięcie: {m.unit} — {m.type_name || m.type} ×{m.count}, {Math.round(m.minutes)} min</li>)}</ul>}
        {f.gaps?.length > 0 && <ul className="small">{f.gaps.map((g: any) => <li key={g.rec_id}>{g.title}</li>)}</ul>}
      </Sec>
      <Sec id="dzialania" title="Działania według faz" basis={p.phases.flatMap((ph: any) => ph.basis)}>
        {p.phases.map((ph: any) => (
          <div key={ph.id} className="plan-phase"><h4>{ph.name}</h4>
            <ol>{ph.items.map((i: any, k: number) => <li key={k}>{i.text}</li>)}</ol></div>))}
      </Sec>
      <Sec id="decyzje" title="Decyzje do podjęcia">
        <ul className="plan-decisions">{p.decisions.map((d: any) => (
          <li key={d.id}><span className={`chip st-${(d.status || "nowa").replace(" ", "-")}`}>{d.status}</span>{" "}
            {onDecision ? <button className="link" onClick={() => onDecision(d.id)}>{d.title}</button> : d.title}</li>))}</ul>
        <p className="small muted">Przyjmij / Odrzuć / Później — na karcie rekomendacji (te same statusy co w „Do decyzji”).</p>
      </Sec>
    </>
  );
}

function IncidentBody({ p }: { p: any }) {
  const r = p.recon, c = p.conditions, h = p.hazards, f = p.forces, pe = p.people, t = p.terrain;
  return (
    <>
      <Sec id="rozpoznanie" title="Rozpoznanie" basis={r.basis}>
        <p><b>{r.kind_label}</b>{r.ewid ? ` · ${r.ewid}` : ""}{r.size?.label ? ` · ${r.size.label}` : ""} · status: {r.status}</p>
        {r.object && <p className="small">Obiekt: {r.object.name}{r.object.persons ? ` · osób: ${r.object.persons}` : ""}{r.object.floors ? ` · kondygnacje: ${r.object.floors}` : ""}</p>}
      </Sec>
      <Sec id="warunki" title="Warunki" basis={c.basis}>
        <p>Wiatr {c.wind_kmh ?? "—"} km/h z {c.wind_from ?? "—"}°{c.t != null ? ` · temp. ${c.t} °C` : ""}{c.rh != null ? ` · wilg. ${Math.round(c.rh)}%` : ""} — {c.source}</p>
        {c.brief && <p className="small">{c.brief}</p>}
      </Sec>
      <Sec id="zagrozenia" title="Zagrożenia" basis={h.basis}>
        {h.warnings.length ? <ul>{h.warnings.map((w: any) => <li key={w.code} className={w.level === "critical" ? "crit" : ""}>{w.text}</li>)}</ul>
          : <p className="small muted">Brak ostrzeżeń mapy taktycznej.</p>}
        {h.spread?.length > 0 && <p className="small">Rozprzestrzenianie (poglądowo): {h.spread.map((s: any) => `${s.hours} h — ${n(s.ha)} ha, ${n(s.buildings)} bud.`).join(" · ")}</p>}
        {h.hazmat && <p className="small">Substancja: {h.hazmat.un ? `UN ${h.hazmat.un}` : ""} {h.hazmat.kemler ? `Kemler ${h.hazmat.kemler}` : ""} {h.hazmat_zones.map((z: any) => `${z.label}: ${n(z.population)} os.`).join(" · ")}</p>}
      </Sec>
      <Sec id="sily" title="Siły wg wytycznych" basis={f.basis} labels={f.labels}>
        <p>{f.summary || f.why || "Wymagania nieustalone."}</p>
        {f.missing?.length > 0 && <p><b>Brakuje:</b> {f.missing.join(", ")}</p>}
        {f.dispatched?.length > 0 && <ul className="small">{f.dispatched.map((d: any, k: number) => <li key={k}>{d.unit} — {d.status}{d.minutes ? `, ${Math.round(d.minutes)} min` : ""}</li>)}</ul>}
        {f.osp_warnings?.map((w: string) => <p key={w} className="small warn">{w}</p>)}
      </Sec>
      <Sec id="ludzie" title="Ludzie i obiekty" basis={pe.basis}>
        {pe.zones.map((z: any) => <p key={z.id} className="small"><b>{z.label}</b>: {n(z.ha)} ha, ok. {n(z.population)} os., {n(z.buildings)} bud.{z.objects.length ? ` · ${z.objects.join(", ")}` : ""}</p>)}
        {pe.objects && <p className="small">Obiekty PSP ≤ {pe.objects.promien_km} km: {pe.objects.liczba} — {Object.entries(pe.objects.wg_kategorii || {}).map(([k, v]) => `${k} ${v}`).join(", ")}</p>}
        {pe.casualties?.total > 0 && <p className="small">Poszkodowani: {pe.casualties.total}</p>}
      </Sec>
      <Sec id="woda" title="Woda" basis={p.water.basis}>
        {p.water.items.length ? <ul className="small">{p.water.items.slice(0, 6).map((w: any) => <li key={w.id}>{w.kind}{w.name ? ` ${w.name}` : ""} — {w.m} m{w.diameter ? `, DN${w.diameter}` : ""}</li>)}</ul>
          : <p className="small muted">Brak punktów wody w promieniu.</p>}
      </Sec>
      <Sec id="teren" title="Dojazd, ewakuacja, SD/PPS" basis={t.basis}>
        {!t.available ? <p className="small muted">{t.note}</p> : <>
          {t.routes.map((x: any, k: number) => <p key={k} className="small">Dojazd {x.unit_name}: ok. {Math.round(x.eta_min)} min{x.streets?.length ? ` — ${x.streets.join(" → ")}` : ""}</p>)}
          {t.sd?.[0] && <p className="small">SD: miejsce nr 1, {t.sd[0].dist_m} m od zdarzenia — {(t.sd[0].why || []).slice(0, 2).join("; ")}</p>}
          {t.evac_groups?.length > 0 && <p className="small">Ewakuacja: {t.evac_groups.length} grup(y)</p>}
        </>}
      </Sec>
      <Sec id="dzialania" title="Lista działań" basis={p.actions.basis}>
        <ol>{p.actions.items.map((a: any) => <li key={a.code} className={a.done ? "done" : ""}>{a.done ? "✓ " : ""}{a.text}</li>)}</ol>
        {p.actions.hint && <p className="small">{p.actions.hint}</p>}
      </Sec>
      <Sec id="decyzje" title="Decyzje do podjęcia">
        {p.decisions.length ? <ul>{p.decisions.map((d: any) => <li key={d.id}>{d.title}</li>)}</ul>
          : <p className="small muted">Brak oczekujących propozycji AI.</p>}
      </Sec>
    </>
  );
}

export function PlanBody({ plan, onDecision }: { plan: any; onDecision?: (id: string) => void }) {
  const labels = [...new Set<string>((plan.limits || []).map((l: any) => l.label))];
  return (
    <div className="plan-body" data-plan={plan.id}>
      <div className="plan-labels">{labels.map((l) => <span key={l} className={`basis-lab${LABEL_WARN.has(l) ? " warn" : ""}`}>{l}</span>)}</div>
      <div className="plan-summary" data-testid="plan-summary">{(plan.summary || []).map((s: string, k: number) => <p key={k}>{s}</p>)}</div>
      {plan.kind === "delta" ? <DeltaBody p={plan} onDecision={onDecision} /> : <IncidentBody p={plan} />}
      <Sec id="ograniczenia" title="Ograniczenia danych">
        <ul className="small">{(plan.limits || []).map((l: any, k: number) => <li key={k}><span className={`basis-lab${LABEL_WARN.has(l.label) ? " warn" : ""}`}>{l.label}</span> {l.text}</li>)}</ul>
        <p className="small muted">Plan złożony automatycznie z danych systemu ({plan.provider}); wspiera decyzję, nie zastępuje jej.</p>
      </Sec>
    </div>
  );
}

export default function PlanReport({ plan, err, loading, onClose, onShow, onDecision, mapImage }: {
  plan: any | null; err?: string | null; loading?: boolean; onClose: () => void; onShow?: () => void; onDecision?: (id: string) => void;
  mapImage?: () => string | null;
}) {
  const [print, setPrint] = useState<string | null | false>(false);
  return (
    <aside className="plan-panel" role="complementary" aria-label="Gotowy plan" data-testid="plan-panel">
      <div className="plan-head">
        <span className="eyebrow">{plan?.kind === "incident" ? `Plan działań · zdarzenie #${plan.incident_id}` : "Plan reagowania · prognoza 72 h"}
          {plan?.scenario ? " · ĆWICZENIE" : ""}</span>
        <button className="icon" onClick={onClose} aria-label="Zamknij plan"><Close /></button>
      </div>
      {loading && <p className="small muted">Składam plan z danych…</p>}
      {err && <p className="small err" role="alert">{err}</p>}
      {plan && <>
        <h2 className="plan-title">{plan.title}</h2>
        <div className="plan-actions no-print">
          {onShow && <button className="btn small" onClick={onShow}>Pokaż na mapie</button>}
          <button className="btn small" data-testid="plan-print" onClick={() => setPrint(mapImage?.() ?? null)}>Drukuj / PDF</button>
        </div>
        <PlanBody plan={plan} onDecision={onDecision} />
      </>}
      {plan && print !== false && <PlanPrint plan={plan} map={print} onClose={() => setPrint(false)} />}
    </aside>
  );
}

function PlanPrint({ plan, map, onClose }: { plan: any; map: string | null; onClose: () => void }) {
  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <article className="print-page plan-print">
        <header>
          <div className="eyebrow">Pożoga · {plan.kind === "incident" ? "plan działań zdarzenia" : `plan reagowania · wydanie ${plan.issued}`}</div>
          <h1>{plan.title}</h1>
          {plan.scenario && <div className="print-label">ĆWICZENIE — dane syntetyczne</div>}
        </header>
        {map && <figure><img src={map} alt="Mapa planu w chwili wydruku" /><figcaption>Mapa w chwili wydruku: strefa planu, obiekty, siły.</figcaption></figure>}
        <PlanBody plan={plan} />
        <footer className="small">Wydrukowano {new Date().toLocaleString("pl-PL")}. Plan wspiera decyzję, nie zastępuje jej.</footer>
      </article>
    </div>,
    document.body,
  );
}
