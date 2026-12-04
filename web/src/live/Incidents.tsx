import React, { useEffect, useState } from "react";
import { useApp } from "../context";
import { Plus } from "../icons";
import { KINDS, PRIORITY, useLive, ago, type Incident } from "./store";

/** Zakładka „Akcje” prawego panelu: otwarte zdarzenia (od najpilniejszych), nowe zgłoszenie z punktem wskazanym na mapie. */
export function IncidentList({ onPick, onFocus }: { onPick: (i: Incident) => void; onFocus: (lat: number, lon: number) => void }) {
  const { incidents, available, canWrite, error, player } = useLive();
  const [form, setForm] = useState(false);
  const [showClosed, setShowClosed] = useState(false);
  if (!available) {
    return <section className="live-empty"><p className="small muted">
      Dziennik akcji działa na instancji z kontami (praca na żywo). W demo uruchom <b>ćwiczenie na żywo</b> z menu trybu pracy.</p></section>;
  }
  const open = incidents.filter((i) => i.status !== "zakończone");
  const closed = incidents.filter((i) => i.status === "zakończone");
  return (
    <section className="live-list">
      <div className="live-head">
        <span className="eyebrow">akcje w toku · {open.length}</span>
        {canWrite && !form && <button className="btn primary small" onClick={() => setForm(true)}><Plus /> Zgłoszenie</button>}
      </div>
      {error && <p className="small err">{error}</p>}
      {form && <NewIncident onDone={(i) => { setForm(false); if (i) { onPick(i); onFocus(i.lat, i.lon); } }} exercise={player} />}
      {!open.length && !form && <p className="small muted">Brak otwartych zdarzeń{canWrite ? " — „Zgłoszenie” zakłada nowe." : "."}</p>}
      <ul className="inc-list">
        {open.map((i) => <IncidentRow key={i.id} i={i} onClick={() => { onPick(i); onFocus(i.lat, i.lon); }} />)}
      </ul>
      {closed.length > 0 && (
        <>
          <button className="link small" onClick={() => setShowClosed((v) => !v)}>{showClosed ? "Ukryj" : "Pokaż"} zakończone z ostatniej doby ({closed.length})</button>
          {showClosed && <ul className="inc-list closed">{closed.map((i) => <IncidentRow key={i.id} i={i} onClick={() => onPick(i)} />)}</ul>}
        </>
      )}
    </section>
  );
}

export function IncidentRow({ i, onClick }: { i: Incident; onClick: () => void }) {
  return (
    <li className={`inc-row st-${i.status.replace(" ", "-")}`} onClick={onClick} tabIndex={0}
      onKeyDown={(e) => { if (e.key === "Enter") onClick(); }}>
      <span className={`inc-dot st-${i.status.replace(" ", "-")}`} aria-hidden />
      <span className="inc-main">
        <b>#{i.id} {i.title}</b>{i.mode === "exercise" && <span className="chip exercise-chip">ćwiczenie</span>}
        <span className="small muted">{i.status} · {PRIORITY[i.priority]} · {i.units_active ?? 0} zast. · {ago(i.last_log_at || i.created_at)}</span>
      </span>
    </li>
  );
}

function NewIncident({ onDone, exercise }: { onDone: (i: Incident | null) => void; exercise: boolean }) {
  const { source, pickPoint, bump } = useLive();
  const { mode } = useApp();
  const [kind, setKind] = useState("pozar_budynku");
  const [priority, setPriority] = useState(2);
  const [note, setNote] = useState("");
  const [address, setAddress] = useState("");
  const [pt, setPt] = useState<[number, number] | null>(null);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const asExercise = exercise || !!mode;
  const cancel = React.useRef<(() => void) | null>(null);
  const pick = () => {
    if (!pickPoint) { setErr("Mapa niedostępna — otwórz widok Mapa"); return; }
    cancel.current?.();
    setPicking(true);
    cancel.current = pickPoint((lat, lon) => { cancel.current = null; setPt([lat, lon]); setPicking(false); });
  };
  useEffect(() => { pick(); return () => cancel.current?.(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    if (!pt) { setErr("Wskaż miejsce zdarzenia na mapie"); return; }
    setBusy(true); setErr(null);
    try {
      const d = await source.create({ kind, lat: pt[0], lon: pt[1], note: note || undefined, address: address || undefined, priority,
        mode: asExercise ? "exercise" : "real" });
      bump(); onDone(d);
    } catch (e: any) { setErr(e?.message || String(e)); } finally { setBusy(false); }
  };
  return (
    <div className="inc-form card">
      <h3>Nowe zgłoszenie{asExercise ? " (ćwiczenie)" : ""}</h3>
      <label>Rodzaj<select value={kind} onChange={(e) => setKind(e.target.value)}>
        {Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Priorytet<span className="seg">{[1, 2, 3].map((p) => <button key={p} type="button" className={priority === p ? "on" : ""}
        aria-pressed={priority === p} onClick={() => setPriority(p)}>{PRIORITY[p]}</button>)}</span></label>
      <label>Opis zgłoszenia<textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)}
        placeholder="Co się dzieje, kto zgłasza, zagrożeni ludzie…" /></label>
      <label>Adres / opis miejsca<input value={address} onChange={(e) => setAddress(e.target.value)} placeholder="np. Wąglikowice 12" /></label>
      <div className="inc-pt">
        {pt ? <span className="small">Miejsce: {pt[0].toFixed(4)}, {pt[1].toFixed(4)}</span>
          : <span className="small muted">{picking ? "Kliknij na mapie miejsce zdarzenia…" : "Nie wskazano miejsca"}</span>}
        <button className="link small" type="button" onClick={pick}>{pt ? "zmień" : "wskaż na mapie"}</button>
      </div>
      {err && <p className="small err">{err}</p>}
      <div className="row-btns">
        <button className="btn primary" disabled={busy || !pt} onClick={save}>Zapisz zgłoszenie</button>
        <button className="btn" onClick={() => onDone(null)}>Anuluj</button>
      </div>
    </div>
  );
}
