import React, { useEffect, useState } from "react";
import { cleanName } from "../ui";
import { Close } from "../icons";
import { STATUS, STAGES, PRIORITY, useLive, useIncident, ago, hm, type Detail, type NearUnit } from "./store";
import { ProposalList, ReportDraft, StartPackage } from "./ai";
import { TacticalSection } from "./Tactical";
import { EwidSection, SizeChip } from "./Ewid";
import { WymSection } from "./Wym";
import { CasSection } from "./Casualties";
import { ReportSection } from "./Report";
import { ActionsSection } from "./Actions";
import { ObjectSection, WithinLine } from "./ObjectCard";
import { SwarmSection } from "./Swarm";
import { WxObjSection } from "./WxObj";
import { useApp } from "../context";
import { incidentPlanId } from "../plan/planApi";

const NEXT_STAGE: Record<string, string | undefined> = { "zadysponowany": "w drodze", "w drodze": "na miejscu", "na miejscu": "powrót",
  "powrót": "zakończony" };

/** Karta zdarzenia: stan i czas trwania, zastępy z etapami, najbliższe wolne jednostki, oś czasu i pole meldunku.
 *  `extra` — miejsce na propozycje AI i asystenta (dokładane przez warstwę AI). */
export default function IncidentCard({ id, onClose, onFocus, extra }: { id: number; onClose: () => void;
  onFocus: (lat: number, lon: number, zoom?: number) => void; extra?: (d: Detail) => React.ReactNode }) {
  const { source, canWrite, bump, openAi } = useLive();
  const { go } = useApp();
  const { d, setD, err } = useIncident(id);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [near, setNear] = useState<NearUnit[] | null>(null);
  const [eq, setEq] = useState("");
  const act = async (f: () => Promise<Detail>) => {
    setBusy(true); setMsg(null);
    try { const x = await f(); setD(x); bump(); } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  useEffect(() => {
    if (!d || d.status === "zakończone") { setNear(null); return; }
    source.nearest(id, { equipment: eq || undefined, limit: 6 }).then(setNear).catch(() => setNear([]));
  }, [id, eq, d?.dispatches.length, d?.status, source]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (err) return <section><p className="small err">{err}</p><button className="btn" onClick={onClose}>Zamknij</button></section>;
  if (!d) return <p className="small muted">…</p>;
  const closed = d.status === "zakończone";
  const send = () => { const t = text.trim(); if (!t) return; setText(""); act(() => source.log(id, t)); };
  return (
    <section className={`inc-card st-${d.status.replace(" ", "-")}`}>
      <div className="inc-card-head">
        <span className="eyebrow">zdarzenie #{d.id} · {d.kind_label}{d.mode === "exercise" ? " · ĆWICZENIE" : ""}</span>
        <button className="icon" onClick={onClose} aria-label="Zamknij kartę zdarzenia"><Close /></button>
      </div>
      <h2 className="inc-title"><button className="link" onClick={() => onFocus(d.lat, d.lon, 12)}>{d.title}</button></h2>
      <div className="inc-meta small">
        <span className={`chip inc-st st-${d.status.replace(" ", "-")}`}>{d.status}</span>
        <span className="chip">{PRIORITY[d.priority]}</span>
        <SizeChip e={d.ewid} />
        <span className="muted">zgłoszone {hm(d.created_at)} ({ago(d.created_at)}){d.address ? ` · ${d.address}` : ""}</span>
      </div>
      {canWrite && !closed && (
        <div className="seg inc-status" role="group" aria-label="Status zdarzenia">
          {STATUS.map((s) => <button key={s} className={d.status === s ? "on" : ""} aria-pressed={d.status === s} disabled={busy}
            onClick={() => d.status !== s && act(() => source.status(id, s))}>{s}</button>)}
        </div>
      )}
      {msg && <p className="small err" role="alert">{msg}</p>}
      <StartPackage incidentId={id} />
      <ProposalList incidentId={id} exclude="wstepny" />
      <div className="row-btns inc-ai">
        <button className="btn small" onClick={() => openAi(id)}><span className="ai-tag">AI</span> Zapytaj asystenta</button>
        <ReportDraft id={id} />
        {!closed && <button className="btn small kdr-link" title="Widok dowódcy na miejscu: mapa na cały ekran, 3 najważniejsze propozycje, wskaźniki, szybki meldunek"
          onClick={() => go("mapa", { keepParams: true, params: { kdr: String(id), op: String(id) } })}>Widok KDR</button>}
      </div>
      <SwarmSection id={id} />
      {extra?.(d)}
      <WithinLine d={d} />
      <ObjectSection d={d} />
      <WxObjSection d={d} />
      <EwidSection d={d} act={act} busy={busy} closed={closed} />
      <WymSection d={d} act={act} busy={busy} closed={closed} />
      <CasSection d={d} act={act} busy={busy} closed={closed} />
      <div className="inc-plan"><button className="btn small primary" data-testid="inc-plan"
        onClick={() => go("mapa", { keepParams: true, params: { plan: incidentPlanId(id) } })}>Plan działań: raport i mapa →</button>
        <button className="btn small" data-testid="inc-dep" title="Pierwsze 60 sekund: obiekt, niebezpieczne w 300 m, woda, wiatr, zagrożenia — do kabiny i do druku"
          onClick={() => go("mapa", { keepParams: true, params: { wyjazd: `inc:${id}` } })}>Karta wyjazdowa →</button></div>
      <ActionsSection d={d} act={act} busy={busy} closed={closed} />

      <h3>Zastępy ({d.dispatches.filter((x) => x.status !== "zakończony").length} w akcji)</h3>
      {!d.dispatches.length && <p className="small muted">Nikt nie jest zadysponowany.</p>}
      <ul className="disp-list">
        {d.dispatches.map((x) => (
          <li key={x.id} className={`disp st-${x.status.replace(" ", "-")}`}>
            <span className="disp-main"><b>{cleanName(x.unit_name || x.unit_id)}</b>
              <span className="small muted">{x.status} · zadysp. {hm(x.dispatched_at)}{x.onscene_at ? ` · na miejscu ${hm(x.onscene_at)}` : ""}
                {x.minutes != null && !x.onscene_at ? ` · dojazd ok. ${Math.round(x.minutes)} min` : ""}</span>
              <span className="small muted">{Object.entries(x.equipment || {}).map(([t, n]) => `${t}×${n}`).join(" ")}</span>
            </span>
            {canWrite && NEXT_STAGE[x.status] && (
              <button className="btn small" disabled={busy} onClick={() => act(() => source.stage(id, x.unit_id, NEXT_STAGE[x.status]!))}>
                → {NEXT_STAGE[x.status]}</button>)}
          </li>
        ))}
      </ul>

      {canWrite && !closed && near && (
        <details className="near" open={!d.dispatches.length}>
          <summary>Najbliższe wolne jednostki</summary>
          <label className="small">Sprzęt <select value={eq} onChange={(e) => setEq(e.target.value)}>
            <option value="">dowolny</option>{["GBA", "GCBA", "SLRt", "SRt", "SCRt", "SCD", "GPr", "R1", "HYD", "POM", "PNP", "AGR", "PIL", "SRw", "ZBW"].map((t) => <option key={t}>{t}</option>)}
          </select></label>
          {!near.length && <p className="small muted">Brak wolnych jednostek w zasięgu.</p>}
          <ul className="near-list">
            {near.map((u) => (
              <li key={u.id}>
                <span><b>{cleanName(u.name)}</b> <span className="small muted">{u.kind} · {u.minutes != null ? `${Math.round(u.minutes)} min${u.estimated ? " (szac.)" : ""}` : "—"}
                  · {Object.entries(u.equipment || {}).map(([t, n]) => `${t}×${n}`).join(" ")}</span></span>
                <button className="btn small" disabled={busy} onClick={() => act(() => source.dispatch(id, u.id))}>Zadysponuj</button>
              </li>
            ))}
          </ul>
        </details>
      )}

      <TacticalSection id={id} closed={closed} />
      <ReportSection d={d} />

      <h3>Oś czasu</h3>
      {canWrite && !closed && (
        <div className="log-input">
          <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="Dopisz meldunek… (Ctrl+Enter wysyła)"
            aria-label="Meldunek" onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); } }} />
          <button className="btn" disabled={busy || !text.trim()} onClick={send}>Dopisz</button>
        </div>
      )}
      <ol className="timeline">
        {[...d.log].reverse().map((l) => (
          <li key={l.id} className={`tl k-${l.kind} a-${l.author_kind}${l.retracted_at ? " retracted" : ""}`}>
            <span className="tl-time">{hm(l.at)}</span>
            <span className="tl-body"><span className="eyebrow">{l.kind_label} · {cleanName(l.author_name)}{l.author_kind === "ai" ? " · AI" : ""}</span>
              <span className={l.retracted_at ? "struck" : ""}>{l.text}</span>
              {l.retracted_at && <span className="small muted">cofnięte {hm(l.retracted_at)} — czynność autopilota wycofana</span>}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

export { STAGES };
