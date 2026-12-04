import React, { useEffect, useState } from "react";
import { useLive, type Detail } from "./store";
import { DISP } from "./dispatchRules";

/** Wymagania wg ramowych wytycznych dysponowania (tabela 1 — pożary, tabela 2 — MZ): wiersz tabeli (dobrany z rodzaju,
 *  kodu obiektu, kondygnacji, powierzchni, liczby zagrożonych osób albo wybrany ręcznie), potwierdzone okoliczności,
 *  pokrycie przez zadysponowane zastępy i dobór brakujących sił jako propozycja do decyzji. */
export function WymSection({ d, act, busy, closed }: { d: Detail; act: (f: () => Promise<Detail>) => void; busy: boolean; closed: boolean }) {
  const { source, canWrite, bump } = useLive();
  const w = d.wym;
  const params = d.ewid?.params ?? {};
  const [floors, setFloors] = useState<string>(params.floors ?? "");
  const [persons, setPersons] = useState<string>(params.persons ?? "");
  const [msg, setMsg] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  useEffect(() => { setFloors(params.floors ?? ""); setPersons(params.persons ?? ""); setMsg(null); },
    [d.id, params.floors, params.persons]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!w || !d.ewid) return null;
  const write = canWrite && !!source.ewid && !closed;
  const cat = d.ewid.category;
  const save = (p: Record<string, any>) => act(() => source.ewid!(d.id, { params: p }));
  const circ = w.circ || [];
  const req = w.requirement, cov = w.cover;
  const rows = DISP.wiersze.filter((r) => r.tab === cat);
  const propose = async () => {
    setAsking(true); setMsg(null);
    try { await source.proposeWg!(d.id); bump(); setMsg("Propozycja doboru sił czeka na decyzję (u góry karty)."); }
    catch (e: any) { setMsg(e?.message || String(e)); } finally { setAsking(false); }
  };
  const state = !w.row ? "—" : w.ok ? "spełnione" : "braki";
  return (
    <details className="wym" open={!closed && !!w.row && !w.ok}>
      <summary><span className="wym-sum">Wymagania wg wytycznych: <span className={`chip wym-chip ${w.ok ? "ok" : w.row ? "miss" : ""}`}>
        {w.row ? <><b>{w.row.id}</b> · {state}</> : "brak wiersza"}</span>
        {w.row && !w.ok && w.summary && <span className="small muted"> {w.summary.split(" — ")[1]}</span>}</span></summary>
      <div className="wym-body">
        {w.row ? <p className="small"><b>{w.row.grupa}</b> — {w.row.obiekt}{w.row.warunek ? ` (${w.row.warunek})` : ""}
          <br /><span className="muted">Dobór wiersza: {w.why}</span></p>
          : <p className="small muted">{w.why}</p>}
        {(cat === "P" || cat === "MZ") && (
          <div className="wym-pick">
            <label className="small">Wiersz tabeli {cat === "P" ? "1 (pożary)" : "2 (MZ)"}
              <select value={params.row ?? ""} disabled={!write || busy} onChange={(e) => save({ row: e.target.value || null })}>
                <option value="">automatycznie{w.auto && w.row ? ` (${w.row.id})` : ""}</option>
                {rows.map((r) => <option key={r.id} value={r.id}>{r.id} — {r.obiekt}{r.warunek ? `, ${r.warunek}` : ""}</option>)}
              </select></label>
            {cat === "P" && <label className="small">Kondygnacje nadziemne
              <input type="number" min={0} value={floors} disabled={!write} onChange={(e) => setFloors(e.target.value)} /></label>}
            {cat === "MZ" && <label className="small">Osoby zagrożone
              <input type="number" min={0} value={persons} disabled={!write} onChange={(e) => setPersons(e.target.value)} /></label>}
            {write && (String(floors) !== String(params.floors ?? "") || String(persons) !== String(params.persons ?? "")) &&
              <button className="btn small" disabled={busy} onClick={() => save(cat === "P" ? { floors: floors === "" ? null : Number(floors) }
                : { persons: persons === "" ? null : Number(persons) })}>Zastosuj</button>}
          </div>
        )}
        {w.circ_available && Object.keys(w.circ_available).length > 0 && (
          <fieldset className="wym-circ"><legend className="small">Okoliczności potwierdzone (siły dodatkowe)</legend>
            {Object.entries(w.circ_available).map(([k, v]) => (
              <label key={k} className="small chk"><input type="checkbox" disabled={!write || busy} checked={circ.includes(k)}
                onChange={(e) => save({ circ: e.target.checked ? [...circ, k] : circ.filter((c) => c !== k) })} /> {v}</label>))}
          </fieldset>
        )}
        {req && cov && (
          <ul className="wym-grid" aria-label="Wymagania i pokrycie">
            {Object.entries(req.vehicles).map(([t, n]) => {
              const have = cov.vehicles[t] ?? 0;
              return <li key={t} className={have >= n ? "ok" : "miss"} title={DISP.pojazdy[t] ?? t}>
                <b>{t}</b> {have}/{n}</li>;
            })}
            {req.groups.map((g) => <li key={g} className={cov.groups.includes(g) ? "ok" : "miss"} title={DISP.grupy[g] ?? g}>
              <b>{g}</b> {cov.groups.includes(g) ? "jest" : "brak"}</li>)}
            {req.kits.map((k) => <li key={k} className={cov.kits.includes(k) ? "ok" : "miss"} title={DISP.zestawy[k] ?? k}>
              <b>{k}</b> {cov.kits.includes(k) ? "jest" : "brak"}</li>)}
            <li className={cov.rescuers == null ? "" : cov.rescuers_missing ? "miss" : "ok"}>
              <b>ratownicy</b> {cov.rescuers ?? "?"}/{req.rescuers}</li>
          </ul>
        )}
        {!!w.osp_warnings?.length && <ul className="small wym-warn" role="alert">{w.osp_warnings.map((x) => <li key={x}>{x}</li>)}</ul>}
        {!!req?.notes.length && <ul className="small muted wym-notes">{req.notes.map((x, i) => <li key={i}>{x}</li>)}</ul>}
        {write && source.proposeWg && w.row && !w.ok && (
          <button className="btn small primary" disabled={busy || asking} onClick={propose}>Dobierz siły wg wytycznych</button>)}
        {msg && <p className="small" role="status">{msg}</p>}
        <p className="small muted">Wzorzec: ramowe wytyczne dysponowania (tabele 1–2, gov.pl) — komenda może dostosować plik.
          Pokrycie zakłada, że zadysponowana jednostka wysyła potrzebny sprzęt ze swojego wyposażenia, a ratownicy = obsada gotowa
          w rejestrze; GCBA może zastąpić brakujący GBA, nie odwrotnie.</p>
      </div>
    </details>
  );
}
