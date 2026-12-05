import React, { useEffect, useRef, useState } from "react";
import { cleanName } from "../ui";
import { useLive, ago, type AiEvent, type AiMeta, type NearUnit, type Proposal } from "./store";

/** Warstwa AI w interfejsie: asystent (czat ze strumieniem), propozycje do akceptacji, szkic meldunku.
 *  Zasada widoczna wszędzie: AI proponuje, człowiek decyduje — każda decyzja trafia do dziennika zmian. */

const SOURCE: Record<string, string> = { obserwator: "obserwator akcji", chat: "czat", agent: "agent", "człowiek": "człowiek",
  watek: "wątek", scenariusz: "ćwiczenie" };
const srcLabel = (s: string) => (s.startsWith("meldunek") ? "odczyt meldunku" : SOURCE[s] || s);

export function useAiMeta() {
  const { source, available } = useLive();
  const [m, setM] = useState<AiMeta | null>(null);
  useEffect(() => { if (available) source.ai.meta().then(setM).catch(() => setM(null)); }, [source, available]);
  return m;
}

/** Karta propozycji: co, dlaczego, skąd — i decyzja: Przyjmij / Zmień / Odrzuć (z powodem). */
export function ProposalCard({ p, compact }: { p: Proposal; compact?: boolean }) {
  const { source, canWrite, bump } = useLive();
  const [mode, setMode] = useState<"" | "edit" | "reject">("");
  const [text, setText] = useState<string>(p.params?.text || "");
  const [note, setNote] = useState("");
  const [unit, setUnit] = useState<string>("");
  const [near, setNear] = useState<NearUnit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const open = p.status === "oczekuje";
  const site = (p.kind === "miejsce_sd" || p.kind === "miejsce_pps") && Array.isArray(p.params?.options);
  const [opt, setOpt] = useState<number>(p.params?.option || 1);
  const editable = p.kind === "wpis" || p.kind === "komunikat" || (p.kind === "dysponowanie" && p.incident_id) || site;
  const decide = async (accept: boolean, extra: any = {}) => {
    setBusy(true); setErr(null);
    try { await source.ai.decide(p.id, { accept, ...extra }); setMode(""); bump(); }
    catch (e: any) { setErr(e?.message || String(e)); bump(); } finally { setBusy(false); }
  };
  const startEdit = () => {
    setMode("edit");
    if (p.kind === "dysponowanie" && p.incident_id && !near) {
      source.nearest(p.incident_id, { limit: 6 }).then((r) => { setNear(r); setUnit(p.params?.unit_id || r[0]?.id || ""); }).catch(() => setNear([]));
    }
  };
  return (
    <li className={`prop st-${p.status}`} data-proposal={p.id}>
      <span className="eyebrow"><span className="ai-tag">AI</span> propozycja · {p.kind_label} · {srcLabel(p.source)} · {ago(p.at)}</span>
      <b className="prop-title">{p.title}</b>
      {p.reason && !compact && <span className="small prop-why">{p.reason}</span>}
      {!open && <span className="small muted">{p.status}{p.decided_by_name ? ` — ${cleanName(p.decided_by_name)}` : ""}
        {p.decision_note ? ` (${p.decision_note})` : ""}</span>}
      {open && canWrite && mode === "" && (
        <div className="prop-btns">
          <button className="btn primary small" disabled={busy} onClick={() => decide(true)}>Przyjmij</button>
          {editable && <button className="btn small" disabled={busy} onClick={startEdit}>Zmień</button>}
          <button className="btn small" disabled={busy} onClick={() => setMode("reject")}>Odrzuć</button>
        </div>
      )}
      {open && mode === "edit" && (
        <div className="prop-edit">
          {site ? (
            <fieldset className="prop-opts small"><legend>Wariant (numery jak na mapie)</legend>
              {(p.params.options as { rank: number; why: string[]; dist_m: number; drive_min: number | null }[]).map((o) => (
                <label key={o.rank}><input type="radio" name={`opt-${p.id}`} checked={opt === o.rank} onChange={() => setOpt(o.rank)} />
                  {" "}<b>{o.rank}.</b> {o.why.slice(0, 3).join("; ")}</label>))}
            </fieldset>
          ) : p.kind === "dysponowanie" ? (
            near == null ? <span className="small muted">…</span> : (
              <label className="small">Jednostka <select value={unit} onChange={(e) => setUnit(e.target.value)}>
                {near.map((u) => <option key={u.id} value={u.id}>{cleanName(u.name)}{u.minutes != null ? ` — ${Math.round(u.minutes)} min` : ""}</option>)}
              </select></label>)
          ) : <textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} aria-label="Treść propozycji" />}
          <div className="prop-btns">
            <button className="btn primary small" disabled={busy || (site ? false : p.kind === "dysponowanie" ? !unit : !text.trim())}
              onClick={() => decide(true, site ? { option: opt } : p.kind === "dysponowanie" ? { unit_id: unit } : { text })}>
              {site ? `Przyjmij wariant ${opt}` : "Przyjmij zmienioną"}</button>
            <button className="btn small" onClick={() => setMode("")}>Anuluj</button>
          </div>
        </div>
      )}
      {open && mode === "reject" && (
        <div className="prop-edit">
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Powód (opcjonalnie) — pomaga dostroić reguły"
            aria-label="Powód odrzucenia" onKeyDown={(e) => { if (e.key === "Enter") decide(false, { note: note || undefined }); }} />
          <div className="prop-btns">
            <button className="btn small" disabled={busy} onClick={() => decide(false, { note: note || undefined })}>Odrzuć</button>
            <button className="btn small" onClick={() => setMode("")}>Anuluj</button>
          </div>
        </div>
      )}
      {err && <span className="small err" role="alert">{err}</span>}
    </li>
  );
}

/** Lista oczekujących propozycji (cały obszar albo jedno zdarzenie). */
export function ProposalList({ incidentId, compact, empty }: { incidentId?: number; compact?: boolean; empty?: React.ReactNode }) {
  const { proposals } = useLive();
  const rows = proposals.filter((p) => p.status === "oczekuje" && (!incidentId || p.incident_id === incidentId));
  if (!rows.length) return <>{empty ?? null}</>;
  return (
    <section className="props">
      <h3>Propozycje AI do decyzji ({rows.length})</h3>
      <ul className="prop-list">{rows.map((p) => <ProposalCard key={p.id} p={p} compact={compact} />)}</ul>
      <p className="small muted">AI tylko proponuje — wykonuje człowiek. Decyzja trafia do dziennika zmian.</p>
    </section>
  );
}

/** Szkic meldunku dla przełożonych z osi czasu — człowiek redaguje i zapisuje. */
export function ReportDraft({ id }: { id: number }) {
  const { source, canWrite, bump } = useLive();
  const [d, setD] = useState<{ text: string; provider: string } | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const load = async () => {
    setBusy(true); setMsg(null);
    try { const x = await source.ai.draft(id); setD(x); setText(x.text); } catch (e: any) { setMsg(e?.message || String(e)); }
    finally { setBusy(false); }
  };
  if (!d) return <button className="btn small" disabled={busy} onClick={load}>{busy ? "Składam szkic…" : "Szkic meldunku"}</button>;
  return (
    <div className="draft card">
      <span className="eyebrow"><span className="ai-tag">AI</span> szkic meldunku · {d.provider === "anthropic" ? "Claude" : "z osi czasu (bez modelu)"} · sprawdź przed wysłaniem</span>
      <textarea rows={9} value={text} onChange={(e) => setText(e.target.value)} aria-label="Szkic meldunku" />
      <div className="prop-btns">
        {canWrite && <button className="btn primary small" disabled={busy || !text.trim()} onClick={async () => {
          setBusy(true);
          try { await source.log(id, text, "uwaga"); setMsg("Dopisano do osi czasu."); setD(null); bump(); }
          catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
        }}>Dopisz do osi czasu</button>}
        <button className="btn small" onClick={() => { navigator.clipboard?.writeText(text); setMsg("Skopiowano."); }}>Kopiuj</button>
        <button className="btn small" onClick={() => setD(null)}>Zamknij</button>
      </div>
      {msg && <span className="small muted">{msg}</span>}
    </div>
  );
}

type Msg = { role: "user" | "assistant"; text: string; tools: string[]; links: any[]; proposals: number[]; provider?: string;
  notice?: string; error?: string; done?: boolean };

/** Prosty zapis: **pogrubienie**, _kursywa_, nowe linie. */
function Rich({ text }: { text: string }) {
  return <>{text.split("\n").map((line, i) => (
    <React.Fragment key={i}>{i > 0 && <br />}
      {line.split(/(\*\*[^*]+\*\*|_[^_]+_)/g).map((s, j) => s.startsWith("**") ? <b key={j}>{s.slice(2, -2)}</b>
        : s.startsWith("_") && s.endsWith("_") && s.length > 2 ? <i key={j}>{s.slice(1, -1)}</i> : s)}
    </React.Fragment>))}</>;
}

/** Asystent: pytania o sytuację, odpowiedzi z danych systemu, odnośniki do mapy, propozycje do decyzji. */
export function Assistant({ incidentId, onFocus, onPickIncident, onPickUnit, onClearIncident }: {
  incidentId: number | null; onFocus: (lat: number, lon: number, zoom?: number) => void; onPickIncident: (id: number, lat?: number, lon?: number) => void;
  onPickUnit: (id: string, lat?: number, lon?: number) => void; onClearIncident: () => void;
}) {
  const live = useLive();
  const { source, incidents, proposals, askAi } = live;
  const meta = useAiMeta();
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const conv = useRef<number | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const inc = incidentId ? incidents.find((i) => i.id === incidentId) : null;
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [msgs]);
  useEffect(() => { inputRef.current?.focus(); }, [askAi?.n]);
  useEffect(() => { if (askAi?.text) send(askAi.text); }, [askAi?.n]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { conv.current = null; setMsgs([]); }, [source]);
  const send = async (q: string) => {
    q = q.trim();
    if (!q || busy) return;
    setText(""); setBusy(true);
    setMsgs((m) => [...m, { role: "user", text: q, tools: [], links: [], proposals: [] },
      { role: "assistant", text: "", tools: [], links: [], proposals: [] }]);
    const upd = (f: (x: Msg) => Msg) => setMsgs((m) => [...m.slice(0, -1), f(m[m.length - 1])]);
    try {
      await source.ai.chat({ text: q, incident_id: incidentId, conversation_id: conv.current }, (e: AiEvent) => {
        if (e.type === "start") conv.current = e.conversation_id;
        else if (e.type === "text") upd((x) => ({ ...x, text: x.text + e.text }));
        else if (e.type === "tool") upd((x) => ({ ...x, tools: [...x.tools, e.label] }));
        else if (e.type === "link") upd((x) => ({ ...x, links: [...x.links, e] }));
        else if (e.type === "proposal") upd((x) => ({ ...x, proposals: [...x.proposals, e.id] }));
        else if (e.type === "notice") upd((x) => ({ ...x, notice: e.text }));
        else if (e.type === "error") upd((x) => ({ ...x, error: e.text }));
        else if (e.type === "done") upd((x) => ({ ...x, provider: e.provider, done: true }));
      });
    } catch (e: any) {
      upd((x) => ({ ...x, error: e?.message || String(e), done: true }));
    } finally {
      setBusy(false); live.bump();
    }
  };
  const sugg = source.ai.suggestions?.(incidentId) ?? (incidentId
    ? [`Podsumuj stan akcji #${incidentId}`, `Najbliższe wolne zastępy do #${incidentId}`, `Obiekty w pobliżu #${incidentId}`,
      `Zaproponuj zastęp do #${incidentId}`]
    : ["Jakie akcje są otwarte?", "Zagrożenia i ostrzeżenia w moim obszarze", "Wodowskazy blisko stanów ostrzegawczych", "Najważniejsze zadania"]);
  const pend = proposals.filter((p) => p.status === "oczekuje");
  const linkClick = (l: any) => {
    if (l.kind === "op") onPickIncident(+l.id, l.lat, l.lon);
    else if (l.kind === "unit") onPickUnit(l.id, l.lat, l.lon);
    else if (l.lat != null) onFocus(l.lat, l.lon, 13);
  };
  return (
    <section className="assistant">
      <div className="ai-head">
        <span className="eyebrow"><span className="ai-tag">AI</span> asystent dyżurnego</span>
        {meta && <span className={`chip ai-prov${meta.provider === "anthropic" ? " on" : ""}`} title={meta.note}>
          {meta.provider === "anthropic" ? "Claude" : live.player ? "ćwiczenie — z zapisu" : "bez modelu"}</span>}
      </div>
      {inc ? <p className="small ai-ctx">Kontekst: <button className="link" onClick={() => onPickIncident(inc.id, inc.lat, inc.lon)}>#{inc.id} {inc.title}</button>
        {" "}<button className="link small" onClick={onClearIncident}>(cały obszar)</button></p>
        : <p className="small muted ai-ctx">Kontekst: obszar Twojego konta{incidents.length ? " — otwórz zdarzenie, by pytać o nie" : ""}.</p>}
      <ProposalList compact />
      <div className="chat" aria-live="polite">
        {!msgs.length && <p className="small muted">Pytaj zwykłym tekstem. Odpowiedzi pochodzą z danych systemu (narzędzia tylko do odczytu);
          działania asystent może jedynie zaproponować.{meta && meta.provider !== "anthropic" && !live.player ? ` ${meta.note}` : ""}</p>}
        {msgs.map((m, i) => m.role === "user" ? <div key={i} className="msg user"><span>{m.text}</span></div> : (
          <div key={i} className="msg ai">
            <span className="eyebrow"><span className="ai-tag">AI</span> {m.provider === "anthropic" ? "Claude" : m.provider === "player" ? "z zapisu ćwiczenia" : m.done ? "reguły" : "…"} · sprawdź przed decyzją</span>
            {m.tools.length > 0 && <span className="ai-steps small muted">{[...new Set(m.tools)].join(" · ")}{!m.done ? "…" : ""}</span>}
            {m.notice && <span className="small ai-notice">{m.notice}</span>}
            {m.text ? <div className="msg-text"><Rich text={m.text} /></div> : !m.done && <span className="small muted typing">pisze…</span>}
            {m.links.filter((l) => l.kind !== "area").length > 0 && <div className="ai-links">
              {m.links.filter((l) => l.kind !== "area").map((l) => <button key={l.kind + l.id} className="chip link-chip" onClick={() => linkClick(l)}
                title="Pokaż na mapie">{l.kind === "op" ? "◆ " : l.kind === "unit" ? "▲ " : "● "}{l.label}</button>)}</div>}
            {m.proposals.length > 0 && <span className="small">Utworzono propozycje: {m.proposals.map((id) => {
              const p = pend.find((x) => x.id === id);
              return <b key={id}>{p ? p.title : `#${id}`} </b>;
            })} — decyzja wyżej.</span>}
            {m.error && <span className="small err">{m.error}</span>}
          </div>))}
        <div ref={endRef} />
      </div>
      <div className="ai-sugg">{sugg.map((s) => <button key={s} className="chip" disabled={busy} onClick={() => send(s)}>{s}</button>)}</div>
      <div className="log-input ai-input">
        <textarea ref={inputRef} rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="Zapytaj asystenta… (Enter wysyła)"
          aria-label="Pytanie do asystenta" onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(text); } }} />
        <button className="btn primary" disabled={busy || !text.trim()} onClick={() => send(text)}>{busy ? "…" : "Zapytaj"}</button>
      </div>
    </section>
  );
}
