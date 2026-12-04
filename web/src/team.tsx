import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { STATIC, get, post } from "./api";
import { useAuth } from "./auth";
import { cleanName } from "./ui";
import { Arrow, Check, Comment, Diamond, Swap, Truck } from "./icons";
import { useTier1Count } from "./Teraz";
import { useApp } from "./context";

/** Praca zespołowa: strumień zdarzeń (SSE /api/team/stream), skrzynka (dzwonek), toasty na żywo,
 *  wątek zadania (wykonawca + komentarze z @wzmiankami). W demo — przykładowe zdarzenia kont demo, bez strumienia. */

export type TeamEvent = { id: number; at: string; kind: string; kind_label: string; area_id: string | null; actor_id: number | null;
  actor_name?: string | null; target_user_id: number | null; ref_type: string | null; ref_id: string | null; text: string };
type Inbox = { mine: any[]; events: TeamEvent[]; unread: number; seen: number };
type TeamCtx = { live: boolean; connected: boolean; inbox: Inbox; reload: () => void; markSeen: () => void };

const EMPTY: Inbox = { mine: [], events: [], unread: 0, seen: 0 };
const Ctx = createContext<TeamCtx>({ live: false, connected: false, inbox: EMPTY, reload: () => {}, markSeen: () => {} });
export const useTeam = () => useContext(Ctx);
export const TEAM_EVENT = "pozoga:team";
const KIND_SVG: Record<string, (p: any) => React.ReactElement> = { issue: Diamond, reco_status: Check, assign: Arrow, comment: Comment,
  unit_status: Truck, handover: Swap, handover_ack: Swap };
/** Ikona rodzaju zdarzenia zespołu (wzmianka — „@”). */
export function KindIcon({ kind }: { kind: string }) {
  const C = KIND_SVG[kind];
  return C ? <C /> : <span>{kind === "mention" ? "@" : "•"}</span>;
}
export const when = (s: string) => new Date(s).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** Nasłuch zdarzeń zespołu w dowolnym komponencie (np. odświeżenie wątku, tablicy Sztabu, statusów). */
export function useTeamEvents(fn: (e: TeamEvent) => void, deps: any[] = []) {
  useEffect(() => {
    const h = (e: Event) => fn((e as CustomEvent).detail);
    window.addEventListener(TEAM_EVENT, h);
    return () => window.removeEventListener(TEAM_EVENT, h);
  }, deps);   // eslint-disable-line react-hooks/exhaustive-deps
}

const QUIET = new Set(["incident_log", "proposal"]);

export function TeamProvider({ children }: { children: React.ReactNode }) {
  const auth = useAuth();
  const [inbox, setInbox] = useState<Inbox>(EMPTY);
  const [connected, setConnected] = useState(false);
  const [toasts, setToasts] = useState<TeamEvent[]>([]);
  const live = !STATIC && auth.enabled && !!auth.user;
  const me = auth.user?.id;
  const reload = useCallback(() => {
    if (STATIC) {
      get("/api/team/events").then((d) => setInbox({ ...EMPTY, events: [...(d.events || [])].reverse() })).catch(() => setInbox(EMPTY));
      return;
    }
    get("/api/team/inbox").then(setInbox).catch(() => setInbox(EMPTY));
  }, []);
  useEffect(() => { reload(); }, [reload, me]);
  useEffect(() => {
    if (STATIC || !auth.user && auth.enabled) return;
    let es: EventSource | null = new EventSource("/api/team/stream");
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);              // EventSource łączy się ponownie sam (retry 3 s, Last-Event-ID)
    es.addEventListener("team", (m: MessageEvent) => {
      const ev: TeamEvent = JSON.parse(m.data);
      window.dispatchEvent(new CustomEvent(TEAM_EVENT, { detail: ev }));
      setInbox((b) => ({ ...b, events: [ev, ...b.events.filter((x) => x.id !== ev.id)].slice(0, 80),
        unread: b.unread + (ev.actor_id !== me ? 1 : 0) }));
      // własnych działań nie ogłaszamy; meldunki i nowe propozycje AI widać w karcie zdarzenia i na pasku stanu — bez toastów
      if ((ev.actor_id !== me || ev.kind === "issue") && !QUIET.has(ev.kind)) {
        setToasts((t) => [...t.slice(-1), ev]);
        setTimeout(() => setToasts((t) => t.filter((x) => x.id !== ev.id)), 7000);
      }
      if (["assign", "reco_status", "mention"].includes(ev.kind)) reload();   // „moje zadania”
    });
    return () => { es?.close(); es = null; setConnected(false); };
  }, [auth.enabled, me]);   // eslint-disable-line react-hooks/exhaustive-deps
  const markSeen = useCallback(() => {
    const top = Math.max(0, ...inbox.events.map((e) => e.id));
    if (!live || !top) return;
    setInbox((b) => ({ ...b, unread: 0, seen: top }));
    post("/api/team/seen", { upto: top }).catch(() => {});
  }, [inbox.events, live]);
  return (
    <Ctx.Provider value={{ live, connected, inbox, reload, markSeen }}>
      {children}
      {toasts.length > 0 && (
        <div className="toasts" role="status" aria-live="polite">
          {toasts.map((t) => (
            <div key={t.id} className={`toast k-${t.kind}`} onClick={() => setToasts((x) => x.filter((y) => y.id !== t.id))}>
              <span className="toast-icon" aria-hidden><KindIcon kind={t.kind} /></span>
              <span><span className="eyebrow">{t.kind_label}</span><br />{cleanName(t.text)}</span>
            </div>
          ))}
        </div>
      )}
    </Ctx.Provider>
  );
}

/** Dzwonek w nagłówku: liczba nieprzeczytanych, „moje zadania”, ostatnie zdarzenia z obszaru konta. */
export function Bell({ onOpen }: { onOpen: (e: { area?: string | null; rec?: string | null }) => void }) {
  const { live, connected, inbox, markSeen } = useTeam();
  const t1 = useTier1Count();
  const { go } = useApp();
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"mine" | "ev">("ev");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, [open]);
  const toggle = () => { setOpen((o) => !o); if (!open) markSeen(); };
  const title = STATIC ? "Zdarzenia zespołu (demo: przykładowe wpisy kont demo, bez powiadomień na żywo)"
    : live ? `Zdarzenia zespołu${connected ? " · połączono na żywo" : " · łączenie…"}` : "Zdarzenia (instancja bez kont)";
  return (
    <div className="bell" ref={ref}>
      <button className={`bell-btn ${connected ? "on" : ""}`} onClick={toggle} title={title} aria-label={`Powiadomienia: ${inbox.unread} nieprzeczytanych; działaj teraz: ${t1}`} aria-expanded={open}>
        <svg viewBox="0 0 24 24" width="17" height="17" aria-hidden><path d="M12 3a6 6 0 0 0-6 6v3.5L4.5 16h15L18 12.5V9a6 6 0 0 0-6-6zm-2 15a2 2 0 0 0 4 0" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" /></svg>
        {t1 > 0 && <span className="bell-badge t1" title={`Działaj teraz: ${t1}`}>{t1 > 9 ? "9+" : t1}</span>}
        {inbox.unread > 0 && <span className="bell-badge">{inbox.unread > 99 ? "99+" : inbox.unread}</span>}
      </button>
      {open && (
        <div className="bell-pop card">
          {t1 > 0 && <p className="small"><b>Działaj teraz: {t1}</b> — lista z powodami na Pulpicie.{" "}
            <button className="link" onClick={() => { setOpen(false); go("pulpit"); }}>Otwórz Pulpit →</button></p>}
          <div className="seg">
            <button className={tab === "ev" ? "on" : ""} onClick={() => setTab("ev")}>Zdarzenia</button>
            <button className={tab === "mine" ? "on" : ""} onClick={() => setTab("mine")}>Moje zadania ({inbox.mine.length})</button>
          </div>
          {STATIC && <p className="small muted">Demo: przykładowe zdarzenia kont demo. W instalacji z kontami przychodzą na żywo (SSE) z obszaru Twojego konta.</p>}
          {tab === "mine" ? (
            inbox.mine.length === 0 ? <p className="small muted">{live ? "Brak przydzielonych Ci otwartych zadań." : "Zadania przydziela się kontom (instalacja z kontami)."}</p> : (
              <ul className="bell-list">
                {inbox.mine.map((m) => (
                  <li key={m.reco_id} onClick={() => { setOpen(false); onOpen({ area: m.area_id, rec: m.reco_id }); }}>
                    <b>{m.title}</b><br /><span className="muted small">{m.area_name} · {m.status} · przydzielono {when(m.at)}</span>
                  </li>
                ))}
              </ul>)
          ) : (
            inbox.events.length === 0 ? <p className="small muted">Brak zdarzeń.</p> : (
              <ul className="bell-list">
                {inbox.events.slice(0, 40).map((e) => (
                  <li key={e.id} className={e.id > inbox.seen && live && e.kind !== "issue" ? "unread" : ""}
                    onClick={() => { setOpen(false); onOpen({ area: e.area_id, rec: e.ref_type === "reco" ? e.ref_id : null }); }}>
                    <span className="ev-icon" aria-hidden><KindIcon kind={e.kind} /></span>
                    <span><span className="muted small">{when(e.at)} · {e.kind_label}</span><br />{cleanName(e.text)}</span>
                  </li>
                ))}
              </ul>)
          )}
        </div>
      )}
    </div>
  );
}

let threadsDemo: Promise<Record<string, any>> | null = null;

/** Wątek zadania: wykonawca (przydział) i komentarze z @wzmiankami. */
export function RecThread({ r }: { r: any }) {
  const auth = useAuth();
  const [t, setT] = useState<any | null>(null);
  const [body, setBody] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => {
    if (STATIC) {
      threadsDemo ??= get("/api/team/threads").catch(() => ({}));
      threadsDemo.then((all) => setT(all[r.id] || { comments: [], assignee: null, assignable: [] }));
      return;
    }
    get(`/api/team/reco/${encodeURIComponent(r.id)}/thread`).then(setT).catch(() => setT({ comments: [], assignee: null, assignable: [] }));
  }, [r.id]);
  useEffect(() => { load(); }, [load]);
  useTeamEvents((e) => { if (e.ref_type === "reco" && e.ref_id === r.id) load(); }, [r.id, load]);
  if (!t) return null;
  const canWrite = !STATIC && auth.enabled && !!auth.user;
  const canAssign = canWrite && auth.can("reco") && t.assignable.length > 0;    // obszar sprawdza serwer (403 z opisem)
  const canComment = canWrite && auth.can("feedback");
  const send = (path: string, payload: any, after: () => void) => {
    setBusy(true); setErr(null);
    post(`/api/team/reco/${encodeURIComponent(r.id)}/${path}`, payload).then(() => { after(); load(); })
      .catch((e) => setErr(String(e.message || e))).finally(() => setBusy(false));
  };
  const mention = body.match(/@([\w.-]*)$/)?.[1];
  const hints = mention != null ? t.assignable.filter((a: any) => a.login.startsWith(mention.toLowerCase())).slice(0, 5) : [];
  const a = t.assignee;
  return (
    <div className="rec-thread">
      <h4>Wykonawca</h4>
      <div className="assign-row small">
        {a ? <span className={`chip ${a.login === auth.user?.login ? "mine-chip" : ""}`}>Wykonuje: <b>{cleanName(a.display_name)}</b>{a.unit ? ` · ${a.unit}` : ""}</span>
          : <span className="muted">bez wykonawcy</span>}
        {a && <span className="muted"> · przydzielone przez: {cleanName(a.by_name) || "—"}, {when(a.at)}{a.note ? ` — „${a.note}”` : ""}</span>}
        {canAssign && (
          <select aria-label="Przydziel zadanie" value="" disabled={busy}
            onChange={(e) => send("assign", { login: e.target.value === "-" ? null : e.target.value }, () => {})}>
            <option value="">{a ? "Zmień wykonawcę…" : "Przydziel…"}</option>
            {t.assignable.map((x: any) => <option key={x.login} value={x.login}>{cleanName(x.display_name)}{x.login === auth.user?.login ? " (ja)" : ""}</option>)}
            {a && <option value="-">— zwolnij zadanie</option>}
          </select>
        )}
      </div>
      <h4>Komentarze ({t.comments.length})</h4>
      {t.comments.length > 0 && (
        <ul className="comments small">
          {t.comments.map((c: any) => (
            <li key={c.id} className={c.role === "asystent" ? "c-ai" : ""}><span className="muted">{when(c.at)} · {c.role === "asystent" && <span className="ai-tag">AI</span>}<b>{cleanName(c.display_name) || "—"}</b>{c.unit && c.role !== "asystent" ? `, ${c.unit}` : ""}{c.role === "asystent" ? " · sprawdź przed decyzją" : ""}</span><br />
              {c.body.split(/(@[\w.-]+)/g).map((p: string, i: number) => p.startsWith("@") ? <b key={i} className="mention">{p}</b> : p)}</li>
          ))}
        </ul>
      )}
      {STATIC ? <p className="small muted">Demo — tylko odczyt. Komentarze z @wzmiankami, przydział i powiadomienia na żywo działają w instalacji z kontami.</p>
        : !canWrite ? <p className="small muted">Komentarze i przydział — w instalacji z kontami.</p>
          : canComment ? (
            <div className="comment-box">
              <textarea rows={2} maxLength={2000} placeholder="Komentarz dla zespołu; @login powiadamia osobę, @AI — pyta asystenta" value={body}
                onChange={(e) => setBody(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey) && body.trim()) send("comment", { body }, () => setBody("")); }} />
              {hints.length > 0 && (
                <div className="mention-hints">
                  {hints.map((h: any) => <button key={h.login} className="btn small" type="button"
                    onClick={() => setBody(body.replace(/@[\w.-]*$/, `@${h.login} `))}>@{h.login} <span className="muted">{cleanName(h.display_name)}</span></button>)}
                </div>
              )}
              <button className="btn" disabled={busy || !body.trim()} onClick={() => send("comment", { body }, () => setBody(""))}>Dodaj komentarz</button>
            </div>
          ) : <p className="small muted">Rola „{auth.user?.role_label}” — podgląd wątku.</p>}
      {err && <p className="small" style={{ color: "#dc3c3d" }}>{err}</p>}
    </div>
  );
}
