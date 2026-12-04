import React, { useEffect, useState } from "react";
import { useApp } from "../context";
import { cleanName } from "../ui";
import { ProposalCard } from "./ai";
import { ago, useLive, type Board, type Coverage } from "./store";

/** Siły w akcji: kto gdzie i jak długo, podmiany po czasie pracy, pokrycie rejonu i przesunięcia (propozycje AI). */
const KINDS = new Set(["przesuniecie", "podmiana"]);
const n0 = (x: number) => Math.round(x).toLocaleString("pl-PL");
const dur = (m: number | null) => (m == null ? "—" : m >= 60 ? `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")} min` : `${m} min`);

export function ForcesBoard({ onPickIncident, onFocus }: { onPickIncident: (id: number, lat: number, lon: number) => void;
  onFocus: (lat: number, lon: number, zoom?: number) => void }) {
  const { source, version, proposals, canWrite, bump, player, setCov } = useLive();
  const { mode: appMode } = useApp();
  const mode = player || appMode ? "exercise" : "real";
  const [b, setB] = useState<Board | null>(null);
  const [cov, setLocalCov] = useState<Coverage[] | null>(null);
  const [showMap, setShowMap] = useState(true);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    if (!source.forces) return;
    source.forces.board(mode).then(setB).catch((e) => setMsg(String(e?.message || e)));
    source.forces.coverage(mode).then(setLocalCov).catch(() => setLocalCov([]));
  }, [source, version, mode]);
  useEffect(() => { setCov(showMap && cov ? cov.map((c, i) => ({ ...c, moves: i === 0 ? b?.moves : [] })) : null); },
    [cov, showMap, b]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => setCov(null), []);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!source.forces) return <p className="small muted">Tablica sił działa na serwerze z kontami.</p>;
  if (!b) return <p className="small muted">…</p>;
  const props = proposals.filter((p) => p.status === "oczekuje" && KINDS.has(p.kind));
  const batch = async () => {
    setBusy(true); setMsg(null);
    try { const r = await source.ai.decideBatch(props.map((p) => p.id), true); setMsg(`Przyjęto ${r.done.length}` + (r.skipped.length ? `, pominięto ${r.skipped.length}` : "")); bump(); }
    catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const units = [...b.units].sort((x, y) => (y.on_scene ?? -1) - (x.on_scene ?? -1));
  return (
    <section className="forces-board">
      <div className="live-head"><span className="eyebrow">w akcji {b.counts.in_action} · na miejscu {b.counts.on_scene}
        {b.counts.routes ? ` · trasy z kolejki ${b.counts.routes}` : ""} · przesunięcia {b.counts.moves}</span></div>
      {msg && <p className="small call-msg">{msg}</p>}
      {props.length > 0 && (
        <section className="props">
          <div className="live-head"><h3>Propozycje AI dla sił ({props.length})</h3>
            {canWrite && props.length > 1 && <button className="btn primary small" disabled={busy} onClick={batch}>Przyjmij wszystkie ({props.length})</button>}</div>
          <ul className="prop-list">{props.map((p) => <ProposalCard key={p.id} p={p} />)}</ul>
        </section>
      )}
      <h3 className="call-h">Pokrycie rejonu (dojazd wolnego zastępu KSRG ≤ {cov?.[0]?.threshold_min ?? 15} min)</h3>
      {!cov ? <p className="small muted">…</p> : !cov.length ? <p className="small muted">Żadna komenda w obszarze nie ma zajętych zastępów.</p> : (
        <>
          {cov.map((c) => {
            const pb = c.pop_base || 1;
            return (
              <div key={c.kppsp_id} className={`cov-row${c.pop_lost > 0 ? " lost" : ""}`}>
                <b>{c.name}</b>
                <div className="cov-bar" role="img" aria-label={`W zasięgu ${n0(c.pop_now)} z ${n0(c.pop_base)} osób`}>
                  <span className="cov-now" style={{ width: `${Math.min(100, (100 * c.pop_now) / pb)}%` }} />
                </div>
                <span className="small">teraz {n0(c.pop_now)} os. w zasięgu, przed akcją {n0(c.pop_base)}
                  {c.pop_lost > 0 ? <> — <b className="err">luka {n0(c.pop_lost)} os.</b></> : " — bez luki"} · zajęte zastępy: {c.busy}</span>
              </div>
            );
          })}
          <label className="small cov-toggle"><input type="checkbox" checked={showMap} onChange={(e) => setShowMap(e.target.checked)} /> pokaż pokrycie na mapie
            (zielone — w zasięgu, czerwone — luka, szare — poza zasięgiem także przed akcją)</label>
        </>
      )}
      <h3 className="call-h">Kto gdzie ({units.length})</h3>
      {!units.length && <p className="small muted">Żaden zastęp nie jest w akcji.</p>}
      <ul className="board-list">
        {units.map((u) => (
          <li key={`${u.unit_id}-${u.incident_id}`} className={`board-row${u.rotate ? " rotate" : ""}`}
            onClick={() => onPickIncident(u.incident_id, u.lat, u.lon)} tabIndex={0}
            onKeyDown={(e) => { if (e.key === "Enter") onPickIncident(u.incident_id, u.lat, u.lon); }}>
            <span className="inc-main"><b>{cleanName(u.unit_name)}</b>
              <span className="small">#{u.incident_id} {u.title}</span>
              <span className="small muted">{u.status} · zadysponowany {dur(u.since_dispatch)} temu{u.on_scene != null ? ` · na miejscu ${dur(u.on_scene)}` : ""}</span></span>
            {u.rotate && <span className="chip rot-chip" title={`Na miejscu ponad ${b.rotate_min / 60} h — czas na podmianę`}>podmiana</span>}
          </li>
        ))}
      </ul>
      {b.routes.length > 0 && (
        <>
          <h3 className="call-h">Trasy z kolejki zgłoszeń</h3>
          <ul className="board-list">{b.routes.map((r) => <li key={r.unit_id} className="board-row"><span className="inc-main"><b>{cleanName(r.unit_name)}</b>
            <span className="small muted">{r.n} zgł. na trasie{r.active ? " · w realizacji" : ""}</span></span></li>)}</ul>
        </>
      )}
      <h3 className="call-h">Przesunięcia ({b.moves.length})</h3>
      {!b.moves.length && <p className="small muted">Brak — AI zaproponuje przesunięcie, gdy zajęte zastępy zostawią lukę w pokryciu.</p>}
      <ul className="board-list">
        {b.moves.map((m) => (
          <li key={m.id} className="board-row" onClick={() => onFocus(m.to_lat, m.to_lon, 10)}>
            <span className="inc-main"><b>{cleanName(m.unit_name)}</b><span className="small">→ {cleanName(m.to_name || "")} · {ago(m.at)}</span>
              {m.note && <span className="small muted">{m.note}</span>}</span>
            {canWrite && <button className="btn small" onClick={(e) => { e.stopPropagation(); source.forces!.endMove(m.id).then(bump).catch((x) => setMsg(String(x?.message || x))); }}>Zakończ</button>}
          </li>
        ))}
      </ul>
      <p className="small muted">Pokrycie: graf drogowy dla PSP, odległość dla OSP, + czas wyjazdu (PSP 2 min, OSP 7 min); bez korków.
        Przesunięcie nie zmienia statusu w rejestrze — zastęp jest gotowy, stoi w innej strażnicy.</p>
    </section>
  );
}
