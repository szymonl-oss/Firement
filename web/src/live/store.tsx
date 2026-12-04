import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { STATIC, get, post, csrfHeaders } from "../api";
import { useAuth } from "../auth";
import { useTeamEvents } from "../team";

/** Dziennik akcji na żywo po stronie przeglądarki: lista zdarzeń, szczegóły, zapis (zgłoszenie, meldunek, dysponowanie).
 *  Źródło danych jest wymienne: API (instancja z kontami — zmiany przychodzą strumieniem zespołu) albo odtwarzacz
 *  ćwiczenia w demo (live/player.tsx). Komponenty widzą ten sam interfejs. */

export const KINDS: Record<string, string> = { pozar_budynku: "pożar budynku", pozar_lasu: "pożar lasu / traw",
  mz_drogowe: "zdarzenie drogowe", podtopienie: "podtopienie / powódź", wichura: "wichura / drzewa",
  chemiczne: "zagrożenie chemiczne", inne: "inne" };
export const STATUS = ["zgłoszone", "w toku", "opanowane", "zakończone"];
export const STAGES = ["zadysponowany", "w drodze", "na miejscu", "powrót", "zakończony"];
export const PRIORITY: Record<number, string> = { 1: "pilne", 2: "zwykłe", 3: "niskie" };
export const STATUS_RGB: Record<string, [number, number, number]> = { "zgłoszone": [200, 32, 47], "w toku": [239, 125, 22],
  "opanowane": [245, 197, 24], "zakończone": [120, 128, 138] };

export type Incident = { id: number; kind: string; kind_label: string; title: string; lat: number; lon: number; h3?: string;
  address?: string | null; area_id: string | null; kppsp_id?: string | null; woj_id?: string | null; priority: number;
  priority_label: string; status: string; mode: string; created_at: string; updated_at: string; closed_at?: string | null;
  units_active?: number; last_log_at?: string | null; created_by_name?: string | null };
export type LogEntry = { id: number; at: string; author_kind: string; author_name: string; kind: string; kind_label: string;
  text: string; data?: any };
export type Dispatch = { id: number; unit_id: string; unit_name: string; unit_kind: string; status: string; minutes: number | null;
  dispatched_at: string; enroute_at?: string | null; onscene_at?: string | null; returning_at?: string | null; done_at?: string | null;
  equipment?: Record<string, number>; note?: string | null };
export type Detail = Incident & { log: LogEntry[]; dispatches: Dispatch[] };
export type NearUnit = { id: string; name: string; kind: string; status: string; minutes: number | null; lat: number; lon: number;
  equipment: Record<string, number>; estimated?: boolean };
export type NewIncident = { kind: string; lat: number; lon: number; title?: string; address?: string; note?: string;
  priority?: number; mode?: string };

export type Proposal = { id: number; at: string; incident_id: number | null; area_id: string | null; kind: string; kind_label: string;
  title: string; params: any; reason: string | null; source: string; status: string; decided_by_name?: string | null;
  decided_at?: string | null; decision_note?: string | null; provider?: string | null };
export type AiEvent = { type: "start" | "tool" | "text" | "link" | "proposal" | "notice" | "error" | "done"; [k: string]: any };
export type AiMeta = { provider: string; configured: string; model: string | null; daily_limit: number; used_today: number;
  over_limit: boolean; note: string };
export interface AiSource {
  meta(): Promise<AiMeta>;
  proposals(incidentId?: number): Promise<Proposal[]>;
  decide(id: number, b: { accept: boolean; note?: string; unit_id?: string; text?: string }): Promise<Proposal>;
  chat(b: { text: string; incident_id?: number | null; conversation_id?: number | null }, on: (e: AiEvent) => void): Promise<void>;
  draft(incidentId: number): Promise<{ text: string; provider: string }>;
  /** podpowiadane pytania (odtwarzacz ćwiczenia ma odpowiedzi tylko na nie) */
  suggestions?: (incidentId?: number | null) => string[];
}

/** Czat: POST + strumień SSE (EventSource obsługuje tylko GET). */
async function sseChat(body: any, on: (e: AiEvent) => void) {
  const r = await fetch("/api/ai/chat", { method: "POST", credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...csrfHeaders() }, body: JSON.stringify(body) });
  if (!r.ok || !r.body) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail || msg; } catch { /* brak treści */ }
    throw new Error(msg);
  }
  const rd = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await rd.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const data = block.split("\n").find((l) => l.startsWith("data: "));
      if (data) { try { on(JSON.parse(data.slice(6))); } catch { /* niepełny blok */ } }
    }
  }
}

export const apiAi: AiSource = {
  meta: () => get("/api/ai/meta"),
  proposals: (iid) => get(`/api/ai/proposals${iid ? `?incident_id=${iid}` : ""}`),
  decide: (id, b) => post(`/api/ai/proposals/${id}/decide`, b),
  chat: sseChat,
  draft: (iid) => post(`/api/ai/incidents/${iid}/draft`, {}),
};

export interface LiveSource {
  kind: "api" | "player";
  ai: AiSource;
  list(closed?: boolean): Promise<Incident[]>;
  detail(id: number): Promise<Detail>;
  create(b: NewIncident): Promise<Detail>;
  log(id: number, text: string, kind?: string): Promise<Detail>;
  status(id: number, status: string, note?: string): Promise<Detail>;
  dispatch(id: number, unitId: string, note?: string): Promise<Detail>;
  stage(id: number, unitId: string, stage: string): Promise<Detail>;
  nearest(id: number, o?: { equipment?: string; limit?: number }): Promise<NearUnit[]>;
}

export const apiSource: LiveSource = {
  kind: "api",
  list: (closed) => get(`/api/live/incidents${closed ? "?closed=1" : ""}`),
  detail: (id) => get(`/api/live/incidents/${id}`),
  create: (b) => post("/api/live/incidents", b),
  log: (id, text, kind = "meldunek") => post(`/api/live/incidents/${id}/log`, { text, kind }),
  status: (id, status, note) => post(`/api/live/incidents/${id}/status`, { status, note }),
  dispatch: (id, unit_id, note) => post(`/api/live/incidents/${id}/dispatch`, { unit_id, note }),
  stage: (id, unitId, stage) => post(`/api/live/incidents/${id}/units/${encodeURIComponent(unitId)}`, { stage }),
  nearest: (id, o = {}) => get(`/api/live/incidents/${id}/nearest?limit=${o.limit ?? 8}${o.equipment ? `&equipment=${o.equipment}` : ""}`),
  ai: apiAi,
};

type PickPoint = ((cb: (lat: number, lon: number) => void) => void) | null;
type Ctx = {
  available: boolean; canWrite: boolean; source: LiveSource; incidents: Incident[]; version: number; reload: () => void;
  bump: () => void; error: string | null;
  /** wskazanie punktu na mapie (rejestruje mapa sytuacyjna) */
  pickPoint: PickPoint; setPickPoint: (f: PickPoint) => void;
  /** odtwarzacz ćwiczenia (demo) podmienia źródło */
  setSource: (s: LiveSource | null) => void; player: boolean;
  /** ćwiczenie na żywo w demo: id nagrania (odtwarza live/player.tsx) */
  exercise: string | null; startExercise: (id: string) => void; stopExercise: () => void;
  /** oczekujące propozycje AI w obszarze konta */
  proposals: Proposal[];
  /** prośba o otwarcie asystenta (z kontekstem zdarzenia) — obsługuje mapa sytuacyjna */
  askAi: { incidentId: number | null; text?: string; n: number } | null; openAi: (incidentId: number | null, text?: string) => void;
};
const LiveCtx = createContext<Ctx | null>(null);
export const useLive = () => useContext(LiveCtx)!;
export const LIVE_KINDS = new Set(["incident", "incident_log", "dispatch", "proposal", "proposal_decision", "ai"]);

export function LiveProvider({ children }: { children: React.ReactNode }) {
  const auth = useAuth();
  const [custom, setCustom] = useState<LiveSource | null>(null);
  const source = custom ?? apiSource;
  const available = !!custom || (!STATIC && (!auth.enabled || !!auth.user));
  const canWrite = !!custom || (!STATIC && auth.enabled && auth.can("live"));
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [pickPoint, setPickPointRaw] = useState<PickPoint>(null);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [askAi, setAskAi] = useState<Ctx["askAi"]>(null);
  const [exercise, setExercise] = useState<string | null>(null);
  const startExercise = useCallback((id: string) => setExercise(id), []);
  const stopExercise = useCallback(() => { setExercise(null); setCustom(null); setClock(null); }, []);
  const openAi = useCallback((incidentId: number | null, text?: string) => setAskAi((a) => ({ incidentId, text, n: (a?.n ?? 0) + 1 })), []);
  const setPickPoint = useCallback((f: PickPoint) => setPickPointRaw(() => f), []);
  const srcRef = useRef(source);
  srcRef.current = source;
  const reload = useCallback(() => {
    if (!available) { setIncidents([]); return; }
    srcRef.current.list(true).then((r) => { setIncidents(r); setError(null); }).catch((e) => setError(String(e?.message || e)));
    srcRef.current.ai.proposals().then(setProposals).catch(() => setProposals([]));
  }, [available]);
  useEffect(() => { reload(); }, [reload, source, auth.user?.id]);
  const bump = useCallback(() => { setVersion((v) => v + 1); reload(); }, [reload]);
  useTeamEvents((e) => { if (LIVE_KINDS.has(e.kind) && !custom) bump(); }, [bump, custom]);
  const value = useMemo(() => ({ available, canWrite, source, incidents, version, reload, bump, error, pickPoint, setPickPoint,
    setSource: setCustom, player: !!custom, proposals, askAi, openAi, exercise, startExercise, stopExercise }),
  [available, canWrite, source, incidents, version, reload, bump, error, pickPoint, setPickPoint, custom, proposals, askAi, openAi,
    exercise, startExercise, stopExercise]);
  return <LiveCtx.Provider value={value}>{children}</LiveCtx.Provider>;
}

/** Szczegóły zdarzenia, odświeżane po każdej zmianie (strumień zespołu albo odtwarzacz). */
export function useIncident(id: number | null) {
  const { source, version } = useLive();
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (id == null) { setD(null); return; }
    let live = true;
    source.detail(id).then((x) => { if (live) { setD(x); setErr(null); } }).catch((e) => live && setErr(String(e?.message || e)));
    return () => { live = false; };
  }, [id, source, version]);
  return { d, setD, err };
}

/** Zegar „teraz” dla „x min temu” — w ćwiczeniu biegnie z prędkością odtwarzania. */
let clock: (() => number) | null = null;
export const setClock = (f: (() => number) | null) => { clock = f; };
export const nowMs = () => (clock ? clock() : Date.now());
export const ago = (iso?: string | null) => {
  if (!iso) return "";
  const m = Math.max(0, Math.round((nowMs() - new Date(iso).getTime()) / 60000));
  return m < 1 ? "przed chwilą" : m < 60 ? `${m} min temu` : `${Math.floor(m / 60)} h ${m % 60} min temu`;
};
export const hm = (iso?: string | null) => (iso ? new Date(iso).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" }) : "—");
