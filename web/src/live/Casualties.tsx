import React, { useState } from "react";
import { useLive, type Casualty, type CasualtyIn, type CasStats, type Detail } from "./store";

/** Poszkodowani: segregacja START (kreator albo szybki kolor), MDR, ewakuacja, przekazanie ZRM — bez danych osobowych
 *  (P1, P2… jak w karcie KPP). Z kart liczą się pkt 22–24 IzZ, klasa MZ i wiersz wytycznych dysponowania. */
export const COLORS: Record<string, string> = { czerwony: "T1 natychmiast", "żółty": "T2 pilny", zielony: "T3 odroczony", czarny: "T4" };
const OUTCOME: Record<string, string> = { na_miejscu: "na miejscu", zrm: "zabrany przez ZRM", odmowa: "odmowa po MCR", smierc: "ofiara śmiertelna" };
const PERSON: Record<string, string> = { inna: "inna osoba", ratownik: "ratownik", strazak: "strażak" };

type Ans = { walks?: boolean; breathes?: boolean; breathes_after_airway?: boolean; rr_over_30?: boolean; perfusion_bad?: boolean; obeys?: boolean };
/** START (lustro casualties.start): kolor albo następne pytanie. */
export function startStep(a: Ans): { color?: string; why?: string; ask?: keyof Ans; q?: string } {
  if (a.walks === undefined) return { ask: "walks", q: "Czy poszkodowany chodzi samodzielnie?" };
  if (a.walks) return { color: "zielony", why: "chodzi samodzielnie" };
  if (a.breathes === undefined) return { ask: "breathes", q: "Czy oddycha?" };
  if (a.breathes === false) {
    if (a.breathes_after_airway === undefined) return { ask: "breathes_after_airway", q: "Udrożnij drogi oddechowe. Czy teraz oddycha?" };
    return a.breathes_after_airway ? { color: "czerwony", why: "oddycha dopiero po udrożnieniu dróg oddechowych" }
      : { color: "czarny", why: "nie oddycha mimo udrożnienia dróg oddechowych" };
  }
  if (a.rr_over_30 === undefined) return { ask: "rr_over_30", q: "Czy oddech jest szybszy niż 30/min?" };
  if (a.rr_over_30) return { color: "czerwony", why: "oddech powyżej 30/min" };
  if (a.perfusion_bad === undefined) return { ask: "perfusion_bad", q: "Nawrót kapilarny > 2 s albo brak tętna na t. promieniowej?" };
  if (a.perfusion_bad) return { color: "czerwony", why: "zaburzenia krążenia" };
  if (a.obeys === undefined) return { ask: "obeys", q: "Czy spełnia proste polecenia?" };
  return a.obeys ? { color: "żółty", why: "nie chodzi, oddech i krążenie w normie, spełnia polecenia" }
    : { color: "czerwony", why: "nie spełnia prostych poleceń" };
}

function AddForm({ onSave, busy }: { onSave: (b: CasualtyIn) => void; busy: boolean }) {
  const [ans, setAns] = useState<Ans>({});
  const [color, setColor] = useState<string | null>(null);
  const [extra, setExtra] = useState<CasualtyIn>({ person: "inna" });
  const st = color ? { color, why: "wybrany ręcznie" } : startStep(ans);
  const reset = () => { setAns({}); setColor(null); setExtra({ person: "inna" }); };
  return (
    <div className="cas-add">
      {!st.color ? (
        <div className="cas-q" aria-live="polite">
          <span className="eyebrow">segregacja START</span>
          <p><b>{st.q}</b></p>
          <div className="row-btns">
            <button className="btn small" onClick={() => setAns({ ...ans, [st.ask!]: true })}>Tak</button>
            <button className="btn small" onClick={() => setAns({ ...ans, [st.ask!]: false })}>Nie</button>
            {Object.keys(ans).length > 0 && <button className="btn small ghost" onClick={() => setAns({})}>od początku</button>}
          </div>
          <div className="row-btns cas-quick"><span className="small muted">albo kolor od razu:</span>
            {Object.keys(COLORS).map((c) => <button key={c} className={`btn small cas-c c-${c}`} onClick={() => setColor(c)}>{c}</button>)}</div>
        </div>
      ) : (
        <div className="cas-q">
          <p><span className={`cas-dot c-${st.color}`} aria-hidden /> <b>{st.color}</b> ({COLORS[st.color]}) — <span className="muted">{st.why}</span></p>
          <div className="cas-fields">
            <label className="small">Osoba <select value={extra.person} onChange={(e) => setExtra({ ...extra, person: e.target.value as any })}>
              {Object.entries(PERSON).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            <label className="small">Wiek <input type="number" min={0} max={120} value={extra.age ?? ""}
              onChange={(e) => setExtra({ ...extra, age: e.target.value === "" ? null : Number(e.target.value) })} /></label>
            <label className="small">Płeć <select value={extra.sex ?? ""} onChange={(e) => setExtra({ ...extra, sex: (e.target.value || null) as any })}>
              <option value="">—</option><option value="K">K</option><option value="M">M</option></select></label>
            <label className="small chk"><input type="checkbox" checked={!!extra.mdr_ff} onChange={(e) => setExtra({ ...extra, mdr_ff: e.target.checked })} /> KPP/MDR przez strażaków</label>
            <label className="small chk"><input type="checkbox" checked={!!extra.evacuated} onChange={(e) => setExtra({ ...extra, evacuated: e.target.checked })} /> ewakuowany ze strefy</label>
          </div>
          <div className="row-btns">
            <button className="btn small primary" disabled={busy}
              onClick={() => { onSave({ ...extra, ...(color ? { color } : { start: ans as any }) }); reset(); }}>Zapisz kartę</button>
            <button className="btn small" onClick={reset}>Anuluj</button>
          </div>
        </div>
      )}
    </div>
  );
}

export function CasSection({ d, act, busy, closed }: { d: Detail; act: (f: () => Promise<Detail>) => void; busy: boolean; closed: boolean }) {
  const { source, canWrite } = useLive();
  const [adding, setAdding] = useState(false);
  const items = d.cas?.items ?? [];
  const s = d.cas?.stats;
  const write = canWrite && !!source.casualty && !closed;
  if (!write && !items.length) return null;
  const upd = (c: Casualty, b: CasualtyIn) => act(() => source.casualty!(d.id, b, c.id));
  return (
    <details className="cas" open={items.length > 0 && !closed}>
      <summary><span className="cas-sum">Poszkodowani: <b>{items.length}</b>
        {s && Object.entries(s.colors).filter(([, n]) => n).map(([c, n]) => <span key={c} className={`chip cas-chip c-${c}`}>{c} {n}</span>)}
        {!!s?.to_hand.length && <span className="small muted"> · do przekazania ZRM: {s.to_hand.join(", ")}</span>}</span></summary>
      <div className="cas-body">
        {items.length > 0 && (
          <table className="cas-table small">
            <thead><tr><th>karta</th><th>START</th><th>osoba</th><th>MDR</th><th>stan</th></tr></thead>
            <tbody>{items.map((c) => (
              <tr key={c.id}>
                <td><b>{c.code}</b>{c.age != null ? ` · ${c.age} l.` : ""}{c.sex ? ` ${c.sex}` : ""}{c.child ? " · dziecko" : ""}</td>
                <td>{write ? <select aria-label={`Kolor ${c.code}`} className={`cas-sel c-${c.color}`} value={c.color ?? ""} disabled={busy}
                  onChange={(e) => upd(c, { color: e.target.value || null })}><option value="">—</option>
                  {Object.keys(COLORS).map((k) => <option key={k} value={k}>{k}</option>)}</select>
                  : <span className={`chip cas-chip c-${c.color}`}>{c.color ?? "—"}</span>}</td>
                <td>{PERSON[c.person]}{c.evacuated ? " · ewak." : ""}</td>
                <td>{c.mdr_ff ? "strażacy" : c.mdr ? "tak" : "—"}</td>
                <td>{write ? <select aria-label={`Stan ${c.code}`} value={c.outcome} disabled={busy} onChange={(e) => upd(c, { outcome: e.target.value as any })}>
                  {Object.entries(OUTCOME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select> : OUTCOME[c.outcome]}</td>
              </tr>))}</tbody>
          </table>
        )}
        {s && s.total > 0 && (
          <p className="small muted">pkt 22 MDR: na terenie {s.p22.na_terenie}, w tym strażacy {s.p22.w_tym_strazacy}, przekazano {s.p22.przekazano},
            ewakuowano {s.p22.ewakuowano} · pkt 23: ranni {s.p23.ranni.ratownicy + s.p23.ranni.inne} (dzieci {s.p23.ranni.w_tym_dzieci}),
            śmiertelni {s.p23.smiertelni.ratownicy + s.p23.smiertelni.inne}</p>
        )}
        {write && (adding ? <AddForm busy={busy} onSave={(b) => act(() => source.casualty!(d.id, b))} />
          : <button className="btn small" onClick={() => setAdding(true)}>+ Poszkodowany (START)</button>)}
        <p className="small muted">Bez nazwisk — oznaczenia P1, P2… jak w karcie udzielonej KPP; dane osobowe zostają w dokumentacji medycznej.</p>
      </div>
    </details>
  );
}

/** Liczniki pkt 22–24 (lustro casualties.stats) — odtwarzacz ćwiczenia liczy je bez serwera. */
export function casStats(rows: Casualty[]): CasStats {
  const dead = rows.filter((r) => r.outcome === "smierc"), inj = rows.filter((r) => r.outcome === "zrm" || r.outcome === "odmowa");
  const split = (xs: Casualty[]) => {
    const resc = xs.filter((x) => x.person !== "inna"), other = xs.filter((x) => x.person === "inna");
    return { ratownicy: resc.length, w_tym_strazacy: resc.filter((x) => x.person === "strazak").length, inne: other.length,
      w_tym_dzieci: other.filter((x) => x.child).length };
  };
  return { total: rows.length, colors: Object.fromEntries(Object.keys(COLORS).map((c) => [c, rows.filter((r) => r.color === c).length])),
    unsorted: rows.filter((r) => !r.color).length,
    p22: { na_terenie: rows.filter((r) => r.mdr).length, w_tym_strazacy: rows.filter((r) => r.mdr_ff).length,
      przekazano: rows.filter((r) => r.mdr && (r.outcome === "zrm" || r.outcome === "odmowa")).length, ewakuowano: rows.filter((r) => r.evacuated).length },
    p23: { ranni: split(inj), smiertelni: split(dead) },
    p24: rows.filter((r) => r.outcome !== "na_miejscu").map((r) => ({ code: r.code, age: r.age, sex: r.sex, rodzaj: r.outcome === "smierc" ? "Ś" : "R", person: r.person })),
    to_hand: rows.filter((r) => (r.color === "czerwony" || r.color === "żółty") && r.outcome === "na_miejscu").map((r) => r.code) };
}

/** Karta poszkodowanego z danych formularza (odtwarzacz): kolor z kreatora START, dziecko z wieku, MDR przez strażaków ⇒ MDR. */
export function casApply(cur: Casualty | null, b: CasualtyIn, id: number, code: string): Casualty {
  const { start, ...rest } = b;
  let color = rest.color !== undefined ? rest.color : cur?.color ?? null;
  if (start) { const st = startStep(start as any); if (!st.color) throw new Error("START: odpowiedz na wszystkie pytania"); color = st.color; }
  const c: Casualty = { id, code, person: "inna", child: false, age: null, sex: null, mdr: false, mdr_ff: false, evacuated: false,
    outcome: "na_miejscu", note: null, ...(cur || {}), ...rest, color } as Casualty;
  if (rest.age != null && rest.child === undefined) c.child = rest.age < 18;
  if (c.mdr_ff) c.mdr = true;
  if (!cur && c.color === "czarny" && rest.outcome === undefined) c.outcome = "smierc";
  return c;
}
