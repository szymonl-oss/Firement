import React, { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../context";
import { cleanName } from "../ui";
import { Plus } from "../icons";
import { ProposalCard } from "./ai";
import { IncidentList } from "./Incidents";
import { ForcesBoard } from "./Forces";
import { CALL_PRIORITY, ago, useLive, type Call, type CallSummary, type Incident } from "./store";

/** Zakładka „Akcje”: zdarzenia, kolejka zgłoszeń masowych i siły w akcji. */
export function LivePanel({ onPick, onFocus, onPickCall, extra }: {
  onPick: (i: Incident) => void; onFocus: (lat: number, lon: number, zoom?: number) => void; onPickCall: (c: Call) => void;
  extra?: { id: string; label: string; body: React.ReactNode }[];
}) {
  const { calls, available, source, incidents } = useLive();
  const openCalls = calls.filter((c) => OPEN.has(c.status)).length;
  const [seg, setSeg] = useState<string>(() => sessionStorage.getItem("pozoga.liveSeg") || "inc");
  useEffect(() => { sessionStorage.setItem("pozoga.liveSeg", seg); }, [seg]);
  useEffect(() => {
    const f = (e: Event) => setSeg((e as CustomEvent).detail);
    window.addEventListener("pozoga:liveSeg", f);
    return () => window.removeEventListener("pozoga:liveSeg", f);
  }, []);
  // ćwiczenie z kolejką: przy pierwszych zgłoszeniach przełącz na kolejkę
  const seen = useRef(false);
  useEffect(() => { if (!seen.current && openCalls > 0 && calls.length === openCalls) { seen.current = true; setSeg("calls"); } }, [openCalls]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!available || !source.calls) return <IncidentList onPick={onPick} onFocus={onFocus} />;
  const { proposals } = useLive();
  const nForces = proposals.filter((p) => p.status === "oczekuje" && (p.kind === "przesuniecie" || p.kind === "podmiana")).length;
  const segs: [string, string][] = [["inc", "Zdarzenia"], ["calls", `Zgłoszenia${openCalls ? ` (${openCalls})` : ""}`],
    ...(source.forces ? [["forces", `Siły${nForces ? ` (${nForces})` : ""}`] as [string, string]] : []),
    ...(extra || []).map((x) => [x.id, x.label] as [string, string])];
  return (
    <>
      <div className="seg live-seg" role="tablist" aria-label="Akcje">
        {segs.map(([id, label]) => <button key={id} role="tab" aria-selected={seg === id} className={seg === id ? "on" : ""}
          onClick={() => setSeg(id)}>{label}</button>)}
      </div>
      {seg === "calls" ? <CallQueue onPickCall={onPickCall} onPick={onPick} onFocus={onFocus} />
        : seg === "forces" && source.forces ? <ForcesBoard onFocus={onFocus} onPickIncident={(id, lat, lon) => {
          const i = incidents.find((x) => x.id === id); if (i) onPick(i); else onFocus(lat, lon, 12); }} />
        : extra?.find((x) => x.id === seg)?.body ?? <IncidentList onPick={onPick} onFocus={onFocus} />}
    </>
  );
}

const OPEN = new Set(["nowe", "przydzielone", "w realizacji"]);
const num = (x: number) => x.toLocaleString("pl-PL", { maximumFractionDigits: x >= 10 ? 0 : 1 });
const shortKp = (n: string) => n.replace(/^Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "KP PSP ").replace(/^KP PSP (.*)$/, (_, x) => `KP PSP ${x}`);
const QUEUE_KINDS = new Set(["przydzial", "scalenie"]);

/** Kolejka zgłoszeń: szybkie przyjmowanie serią, propozycje AI (scal, przydziel) z przyjęciem pakietem, zgłoszenia
 *  nowe od najpilniejszych i trasy zastępów w terenie. */
export function CallQueue({ onPickCall, onPick, onFocus }: { onPickCall: (c: Call) => void; onPick: (i: Incident) => void;
  onFocus: (lat: number, lon: number, zoom?: number) => void }) {
  const { calls, proposals, canWrite, source, bump, version, player, incidents } = useLive();
  const { mode } = useApp();
  const exercise = player || !!mode;
  const [form, setForm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [showDone, setShowDone] = useState(false);
  const [sum, setSum] = useState<CallSummary | null>(null);
  useEffect(() => { source.calls?.summary(exercise ? "exercise" : undefined).then(setSum).catch(() => setSum(null)); },
    [source, version, exercise]);
  const props = proposals.filter((p) => p.status === "oczekuje" && QUEUE_KINDS.has(p.kind));
  const assigns = props.filter((p) => p.kind === "przydzial");
  const notices = proposals.filter((p) => p.status === "oczekuje" && p.kind === "komunikat" && p.source === "kolejka");
  const fresh = calls.filter((c) => c.status === "nowe").sort((a, b) => a.priority - b.priority || b.score - a.score);
  const routes = useMemo(() => {
    const m = new Map<string, Call[]>();
    for (const c of calls) if ((c.status === "przydzielone" || c.status === "w realizacji") && c.unit_id) {
      if (!m.has(c.unit_id)) m.set(c.unit_id, []);
      m.get(c.unit_id)!.push(c);
    }
    for (const v of m.values()) v.sort((a, b) => +(b.status === "w realizacji") - +(a.status === "w realizacji") || (a.route_seq ?? 0) - (b.route_seq ?? 0));
    return [...m.entries()];
  }, [calls]);
  const closed = calls.filter((c) => !OPEN.has(c.status));
  const batch = async (ids: number[]) => {
    setBusy(true); setMsg(null);
    try {
      const r = await source.ai.decideBatch(ids, true);
      setMsg(`Przyjęto ${r.done.length}` + (r.skipped.length ? `, pominięto ${r.skipped.length} (${r.skipped[0].why})` : ""));
      bump();
    } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const plan = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await source.calls!.plan(exercise ? "exercise" : "real");
      setMsg(r.proposals.length ? `Planer: ${r.proposals.length} propozycji` : r.unassigned ? `Brak wolnych zastępów dla ${r.unassigned} zgłoszeń`
        : "Nic do przydzielenia");
      bump();
    } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const act = async (f: () => Promise<any>) => {
    setMsg(null);
    try { await f(); bump(); } catch (e: any) { setMsg(e?.message || String(e)); }
  };
  const byStatus = sum?.by_status;
  const above = sum?.model.filter((m) => m.above) || [];
  return (
    <section className="call-queue">
      <div className="live-head">
        <span className="eyebrow">kolejka · nowe {fresh.length} · w terenie {calls.filter((c) => c.status !== "nowe" && OPEN.has(c.status)).length}
          {byStatus ? ` · załatwione ${byStatus["załatwione"]}` : ""}</span>
        {canWrite && !form && source.calls?.create && <button className="btn primary small" onClick={() => setForm(true)}><Plus /> Zgłoszenia</button>}
      </div>
      {sum && sum.model.length > 0 && (
        <div className={`call-model${above.length ? " above" : ""}`}>
          {sum.model.map((m) => (
            <span key={m.kppsp_id} className="small" title="Model skutków Delty: spodziewana liczba interwencji wiatrowych na dziś (przedział 80%)">
              <b>{shortKp(m.name)}</b>: {m.calls} zgł. · model skutków Delty na dziś {num(m.n)} (do {num(m.n_hi)})
              {m.above ? " — zgłoszeń więcej niż przewiduje model" : ""}
            </span>))}
        </div>
      )}
      {form && <QuickCalls exercise={exercise} onClose={() => setForm(false)} />}
      {msg && <p className="small call-msg" role="status">{msg}</p>}
      {(props.length > 0 || notices.length > 0) && (
        <section className="props">
          <div className="live-head">
            <h3>Propozycje AI dla kolejki ({props.length})</h3>
            {canWrite && props.length > 1 && <button className="btn primary small" disabled={busy}
              onClick={() => batch(props.map((p) => p.id))}>Przyjmij wszystkie ({props.length})</button>}
          </div>
          {canWrite && assigns.length > 1 && assigns.length < props.length && <button className="link small" disabled={busy}
            onClick={() => batch(assigns.map((p) => p.id))}>przyjmij tylko przydziały ({assigns.length})</button>}
          <ul className="prop-list">{[...notices, ...props].map((p) => <ProposalCard key={p.id} p={p} compact={props.length > 4} />)}</ul>
          <p className="small muted">Przydział to trasa zastępu: zgłoszenia po kolei, czas szacowany z odległości. Przyjęcie — pierwsze zgłoszenie
            staje się zdarzeniem z zadysponowanym zastępem, następne ruszają po „Załatwione”.</p>
        </section>
      )}
      {canWrite && fresh.length > 0 && <button className="btn small" disabled={busy} onClick={plan}>Zaplanuj przydziały</button>}
      <h3 className="call-h">Nowe ({fresh.length})</h3>
      {!fresh.length && <p className="small muted">Brak zgłoszeń czekających na przydział.</p>}
      <ul className="call-list">
        {fresh.map((c) => <CallRow key={c.id} c={c} onClick={() => onPickCall(c)}
          actions={canWrite ? <button className="link small" onClick={(e) => { e.stopPropagation(); act(() => source.calls!.status(c.id, "odrzucone")); }}>odrzuć</button> : null} />)}
      </ul>
      {routes.length > 0 && <h3 className="call-h">W terenie — trasy zastępów ({routes.length})</h3>}
      {routes.map(([uid, cs]) => (
        <div key={uid} className="call-route card">
          <div className="live-head"><b>{cleanName(cs[0].unit_name || uid)}</b><span className="small muted">{cs.length} zgł.</span></div>
          <ol className="call-list">
            {cs.map((c) => {
              const inc = c.incident_id ? incidents.find((i) => i.id === c.incident_id) : null;
              return <CallRow key={c.id} c={c} onClick={() => (inc ? onPick(inc) : onPickCall(c))} actions={canWrite ? (
                c.status === "w realizacji" ? <button className="btn small" onClick={(e) => { e.stopPropagation(); act(() => source.calls!.done(c.id)); }}>Załatwione</button>
                  : <button className="link small" onClick={(e) => { e.stopPropagation(); act(() => source.calls!.unassign(c.id)); }}>zdejmij</button>) : null} />;
            })}
          </ol>
        </div>
      ))}
      {closed.length > 0 && (
        <>
          <button className="link small" onClick={() => setShowDone((v) => !v)}>{showDone ? "Ukryj" : "Pokaż"} załatwione, scalone i odrzucone ({closed.length})</button>
          {showDone && <ul className="call-list closed">{closed.map((c) => <CallRow key={c.id} c={c} onClick={() => onFocus(c.lat, c.lon, 13)} />)}</ul>}
        </>
      )}
    </section>
  );
}

export function CallRow({ c, onClick, actions }: { c: Call; onClick: () => void; actions?: React.ReactNode }) {
  return (
    <li className={`call-row p${c.priority} cs-${c.status.replace(" ", "-")}`} onClick={onClick} tabIndex={0} data-call={c.id}
      onKeyDown={(e) => { if (e.key === "Enter") onClick(); }}>
      <span className={`call-pr p${c.priority}`} title={c.reason || ""}>{CALL_PRIORITY[c.priority]}</span>
      <span className="inc-main">
        <b>#{c.id} {c.category_label}{c.reporters > 1 ? ` · ${c.reporters}×` : ""}</b>
        <span className="small call-text">{c.text}</span>
        <span className="small muted">{c.status !== "nowe" ? `${c.status} · ` : ""}{c.reason}{c.gmina ? ` · ${c.gmina}` : ""} · {ago(c.at)}</span>
      </span>
      {actions && <span className="call-act">{actions}</span>}
    </li>
  );
}

/** Szybkie przyjmowanie serii zgłoszeń: treść → punkt na mapie → Enter; formularz zostaje otwarty na następne. */
function QuickCalls({ exercise, onClose }: { exercise: boolean; onClose: () => void }) {
  const { source, pickPoint, bump } = useLive();
  const [text, setText] = useState("");
  const [address, setAddress] = useState("");
  const [pt, setPt] = useState<[number, number] | null>(null);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [last, setLast] = useState<Call[]>([]);
  const ta = useRef<HTMLTextAreaElement>(null);
  const cancel = useRef<(() => void) | null>(null);
  const pick = () => {
    if (!pickPoint) { setErr("Mapa niedostępna — otwórz widok Mapa"); return; }
    cancel.current?.();
    setPicking(true);
    cancel.current = pickPoint((lat, lon) => { cancel.current = null; setPt([lat, lon]); setPicking(false); ta.current?.focus(); },
      "Kliknij na mapie miejsce zgłoszenia.");
  };
  useEffect(() => { pick(); return () => cancel.current?.(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    if (!pt) { setErr("Wskaż miejsce na mapie"); return; }
    if (text.trim().length < 2) { setErr("Wpisz treść zgłoszenia"); return; }
    setBusy(true); setErr(null);
    try {
      const c = await source.calls!.create!({ text: text.trim(), lat: pt[0], lon: pt[1], address: address || undefined,
        mode: exercise ? "exercise" : "real" });
      setLast((l) => [c, ...l].slice(0, 3));
      setText(""); setAddress(""); setPt(null); bump();
      pick();
    } catch (e: any) { setErr(e?.message || String(e)); } finally { setBusy(false); }
  };
  return (
    <div className="inc-form card call-form">
      <h3>Zgłoszenia serią{exercise ? " (ćwiczenie)" : ""}</h3>
      <label>Treść (jak od zgłaszającego)<textarea ref={ta} rows={2} value={text} onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(); } }}
        placeholder="np. Drzewo na drodze do Wąglikowic, nie da się przejechać" aria-label="Treść zgłoszenia" /></label>
      <label>Adres / opis miejsca<input value={address} onChange={(e) => setAddress(e.target.value)} placeholder="opcjonalnie"
        onKeyDown={(e) => { if (e.key === "Enter") save(); }} /></label>
      <div className="inc-pt">
        {pt ? <span className="small">Miejsce: {pt[0].toFixed(4)}, {pt[1].toFixed(4)}</span>
          : <span className="small muted">{picking ? "Kliknij na mapie miejsce zgłoszenia…" : "Nie wskazano miejsca"}</span>}
        <button className="link small" type="button" onClick={pick}>{pt ? "zmień" : "wskaż na mapie"}</button>
      </div>
      {err && <p className="small err">{err}</p>}
      <div className="row-btns">
        <button className="btn primary" disabled={busy || !pt || text.trim().length < 2} onClick={save}>Zapisz i następne (Enter)</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      {last.length > 0 && (
        <ul className="call-last small">
          {last.map((c) => <li key={c.id}>#{c.id}: <b>{CALL_PRIORITY[c.priority]} {c.category_label}</b>{c.flag_labels.length ? ` (${c.flag_labels.join(", ")})` : ""}
            {c.provider === "offline" ? " · odczyt słownikiem" : c.provider === "anthropic" ? " · odczyt: Claude" : ""}</li>)}
        </ul>
      )}
      <p className="small muted">AI odczytuje kategorię i zagrożenia, nadaje priorytet (życie, linia energetyczna, droga krajowa, dojazd do
        szpitala) i wskazuje duplikaty. Przydział proponuje planer — decyzja należy do dyżurnego.</p>
    </div>
  );
}

/** Karta zgłoszenia (klik na mapie). */
export function CallCard({ id, onPickIncident }: { id: number; onPickIncident: (iid: number) => void }) {
  const { calls, proposals, canWrite, source, bump } = useLive();
  const c = calls.find((x) => x.id === id);
  const [err, setErr] = useState<string | null>(null);
  if (!c) return <p className="small muted">Zgłoszenie #{id} — brak w kolejce (zamknięte ponad dobę temu albo spoza obszaru).</p>;
  const act = async (f: () => Promise<any>) => { setErr(null); try { await f(); bump(); } catch (e: any) { setErr(e?.message || String(e)); } };
  const near = c.near || {};
  const mine = proposals.filter((p) => p.status === "oczekuje" && ((p.params?.calls || []).includes(c.id) || p.params?.call_id === c.id || p.params?.into === c.id));
  return (
    <section className="inc-card call-card">
      <span className="eyebrow">zgłoszenie #{c.id} · {ago(c.at)}{c.mode === "exercise" ? " · ćwiczenie" : ""}</span>
      <h2 className="inc-title">{CALL_PRIORITY[c.priority]} · {c.category_label}</h2>
      <p className="call-text">„{c.text}”</p>
      <div className="inc-meta">
        <span className={`chip call-pr p${c.priority}`}>{CALL_PRIORITY[c.priority]}</span>
        <span className="chip">{c.status}</span>
        {c.flag_labels.map((f) => <span key={f} className="chip">{f}</span>)}
        {c.reporters > 1 && <span className="chip">{c.reporters} zgłaszających</span>}
      </div>
      <p className="small"><b>Pilność:</b> {c.reason} <span className="muted">(punkty {c.score})</span></p>
      {near.road && <p className="small">Droga w miejscu zgłoszenia: <b>{near.road.ref || near.road.name || near.road.kind}</b> ({near.road.m} m)</p>}
      {near.sensitive?.length > 0 && <p className="small">W pobliżu: {near.sensitive.map((s: any) => `${s.label}${s.name ? " " + s.name : ""} (${s.m} m)`).join("; ")}</p>}
      {c.need && <p className="small">Potrzebny sprzęt: <b>{c.need}</b></p>}
      {c.unit_name && <p className="small">Zastęp: <b>{cleanName(c.unit_name)}</b>{c.route_seq ? ` · ${c.route_seq}. na trasie` : ""}</p>}
      {c.incident_id && <button className="link small" onClick={() => onPickIncident(c.incident_id!)}>Zdarzenie #{c.incident_id} →</button>}
      {c.duplicate_of && <p className="small muted">Scalone z #{c.duplicate_of}</p>}
      {mine.length > 0 && <ul className="prop-list">{mine.map((p) => <ProposalCard key={p.id} p={p} />)}</ul>}
      {canWrite && (
        <div className="row-btns">
          {c.status === "w realizacji" && <button className="btn primary small" onClick={() => act(() => source.calls!.done(c.id))}>Załatwione</button>}
          {c.status === "przydzielone" && <button className="btn small" onClick={() => act(() => source.calls!.unassign(c.id))}>Zdejmij z trasy</button>}
          {c.status === "nowe" && <button className="btn small" onClick={() => act(() => source.calls!.status(c.id, "odrzucone"))}>Odrzuć</button>}
          {c.status === "odrzucone" && <button className="btn small" onClick={() => act(() => source.calls!.status(c.id, "nowe"))}>Przywróć</button>}
        </div>
      )}
      {err && <p className="small err" role="alert">{err}</p>}
    </section>
  );
}
