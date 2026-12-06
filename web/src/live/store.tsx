import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { STATIC, get, post, csrfHeaders } from "../api";
import { useAuth } from "../auth";
import { useTeamEvents } from "../team";
import type { Ewid } from "./psp";
import type { Wym } from "./dispatchRules";

/** Dziennik akcji na żywo po stronie przeglądarki: lista zdarzeń, szczegóły, zapis (zgłoszenie, meldunek, dysponowanie).
 *  Źródło danych jest wymienne: API (instancja z kontami — zmiany przychodzą strumieniem zespołu) albo odtwarzacz
 *  ćwiczenia w demo (live/player.tsx). Komponenty widzą ten sam interfejs. */

export const KINDS: Record<string, string> = { pozar_budynku: "pożar budynku", pozar_lasu: "pożar lasu / traw",
  mz_drogowe: "zdarzenie drogowe", podtopienie: "podtopienie / powódź", wichura: "wichura / drzewa",
  chemiczne: "zagrożenie chemiczne", co_gaz: "tlenek węgla / ulatnianie gazu", budowlane: "katastrofa budowlana",
  woda_lod: "ratownictwo wodne / lodowe", poszukiwania: "poszukiwanie osób zaginionych", medyczne: "zdarzenie medyczne (IZRM)",
  cbrne: "CBRNE / przesyłka / ładunek", inne: "inne" };
export const STATUS = ["zgłoszone", "w toku", "opanowane", "zakończone"];
export const STAGES = ["zadysponowany", "w drodze", "na miejscu", "powrót", "zakończony"];
export const PRIORITY: Record<number, string> = { 1: "pilne", 2: "zwykłe", 3: "niskie" };
export const STATUS_RGB: Record<string, [number, number, number]> = { "zgłoszone": [200, 32, 47], "w toku": [239, 125, 22],
  "opanowane": [245, 197, 24], "zakończone": [120, 128, 138] };

export type Incident = { id: number; kind: string; kind_label: string; title: string; lat: number; lon: number; h3?: string;
  address?: string | null; area_id: string | null; kppsp_id?: string | null; woj_id?: string | null; priority: number;
  priority_label: string; status: string; mode: string; created_at: string; updated_at: string; closed_at?: string | null;
  units_active?: number; last_log_at?: string | null; created_by_name?: string | null; category?: string | null;
  category_label?: string };
export type LogEntry = { id: number; at: string; author_kind: string; author_name: string; kind: string; kind_label: string;
  text: string; data?: any; retracted_at?: string | null };
export type Dispatch = { id: number; unit_id: string; unit_name: string; unit_kind: string; status: string; minutes: number | null;
  dispatched_at: string; enroute_at?: string | null; onscene_at?: string | null; returning_at?: string | null; done_at?: string | null;
  equipment?: Record<string, number>; note?: string | null; staff?: number | null; groups?: string[] };
export type Casualty = { id: number; code: string; color: string | null; color_label?: string; person: "inna" | "ratownik" | "strazak";
  child: boolean; age: number | null; sex: "M" | "K" | null; mdr: boolean; mdr_ff: boolean; evacuated: boolean;
  outcome: "na_miejscu" | "zrm" | "odmowa" | "smierc"; outcome_label?: string; handed_at?: string | null; note?: string | null; created_at?: string };
type Split = { ratownicy: number; w_tym_strazacy: number; inne: number; w_tym_dzieci: number };
export type CasStats = { total: number; colors: Record<string, number>; unsorted: number;
  p22: { na_terenie: number; w_tym_strazacy: number; przekazano: number; ewakuowano: number };
  p23: { ranni: Split; smiertelni: Split }; p24: { code: string; age: number | null; sex: string | null; rodzaj: string; person: string }[];
  to_hand: string[] };
export type CasualtyIn = Partial<Omit<Casualty, "id" | "code" | "color_label" | "outcome_label" | "handed_at" | "created_at">> & {
  start?: Record<string, boolean | null> };
export type Report = { incident_id: number; status: "szkic" | "zatwierdzona"; values: Record<string, any>; origin: Record<string, string>;
  manual: Record<string, any>; errors: string[]; warnings: string[]; category: string | null; approved_at: string | null;
  updated_at: string | null; title: string; kind_label: string };
export type ReportSource = { get(id: number): Promise<Report>; save(id: number, fields: Record<string, any>): Promise<Report>;
  approve(id: number): Promise<Report>; csv?(id: number): string };
export type Detail = Incident & { log: LogEntry[]; dispatches: Dispatch[]; ewid?: Ewid; wym?: Wym;
  cas?: { items: Casualty[]; stats: CasStats }; actions?: Actions; object?: IncObject;
  within?: { id: string; kind: string; label: string; name?: string | null; crit: number; area_km2?: number | null; ss?: string | null }[] };
/** Karta operacyjna obiektu najbliższa zdarzeniu (do 75 m) — widok Służba → Obiekty. */
export type IncObject = { id: number; name: string; address: string | null; object_code: string | null; object_label: string | null;
  floors: number | null; height_m: number | null; persons: number | null; zl: string | null; access: string | null; hydrants: string | null;
  connections: string | null; cutoffs: string | null; substances: string[] | null; hazards: string | null;
  phones: { function: string; phone: string }[] | null; notes: string | null; status: string; distance_m: number };
/** Lista działań (pkt 16) i podpowiedzi specjalistyczne (live/Actions.tsx). */
export type Actions = { done: { code: string; at: string; author?: string | null }[]; suggested: string[];
  special: { p18: string[]; groups: string[]; hint: string;
    pumps?: { PNP: number; AGR: number; note: string; units: { id: string; name: string; minutes: number | null; PNP: number; AGR: number }[] } } | null };
export type EwidIn = { category?: string; subtype?: string | null; mz_types?: string[]; af_type?: string | null; flags?: string[];
  params?: Record<string, any> };
export type NearUnit = { id: string; name: string; kind: string; status: string; minutes: number | null; lat: number; lon: number;
  equipment: Record<string, number>; estimated?: boolean };
export type NewIncident = { kind: string; lat: number; lon: number; title?: string; address?: string; note?: string;
  priority?: number; mode?: string };

/** Zgłoszenie z kolejki (zjawiska masowe): jedno zdanie z punktem, odczytane i uszeregowane przez AI. */
export type Call = { id: number; at: string; text: string; lat: number; lon: number; address?: string | null; area_id: string | null;
  kppsp_id?: string | null; gmina?: string | null; category: string; category_label: string; flags: string[]; flag_labels: string[];
  priority: number; score: number; reason: string | null; near?: any; status: string; duplicate_of?: number | null; reporters: number;
  unit_id?: string | null; unit_name?: string | null; unit_lat?: number | null; unit_lon?: number | null; route_seq?: number | null;
  incident_id?: number | null; mode: string; provider?: string | null; need?: string | null; done_at?: string | null };
export type CallSummary = { by_status: Record<string, number>; by_category: Record<string, number>; open: number;
  model: { kppsp_id: string; name: string; calls: number; n: number; n_lo: number; n_hi: number; above: boolean }[] };
export type NewCall = { text: string; lat: number; lon: number; address?: string; mode?: string };
export interface CallsSource {
  list(): Promise<Call[]>;
  /** brak = źródło nie przyjmuje nowych zgłoszeń (ćwiczenie: zgłoszenia ze scenariusza) */
  create?(b: NewCall): Promise<Call>;
  status(id: number, status: string, note?: string): Promise<Call>;
  done(id: number): Promise<Call>;
  unassign(id: number): Promise<Call>;
  plan(mode: string): Promise<{ proposals: Proposal[]; unassigned: number }>;
  summary(mode?: string): Promise<CallSummary>;
}
/** Mapa taktyczna zdarzenia (live/Tactical.tsx). */
export type Geom = { type: "Point" | "LineString" | "Polygon"; coordinates: any };
export type Exposure = { ha: number; population: number; buildings: number; buildings_wui: number;
  objects: { id: string; kind: string; label: string; name: string | null; lat: number; lon: number }[];
  seveso: { id: string; kind: string; name: string | null }[]; roads: { kind: string; label: string; name: string | null }[];
  evac: { id: number; label: string }[] };
export type TacFeature = { id: number; kind: string; kind_label: string; label: string | null; geom: Geom; at: string; author?: string | null;
  analysis?: Exposure; props?: { status?: string; team?: string | null; pct?: number; wstepna?: boolean; basis?: string } | null;
  /** obiekt postawiony przez AI samodzielnie, jeszcze niepotwierdzony przez człowieka (numer czynności AI) */
  ai_pending?: number | null };
export type HzZone = { kind: "hz_zone" | "hz_evac"; label: string; geom: Geom; toward?: number; analysis: Exposure };
export type Hazmat = { un: string | null; name: string | null; kemler: string | null; adr_class: string | null; zone_m: number | null;
  evac_m: number | null; sector_deg: number; note: string | null; at: string; by?: string | null; evac_ordered: string[];
  kemler_info: { code: string; valid: boolean; water: boolean; text: string } | null; adr_label: string | null; zones: HzZone[]; note_rules: string };
export type HazmatIn = { un?: string; kemler?: string; adr_class?: string; name?: string; zone_m?: number; evac_m?: number; sector_deg?: number; note?: string };
export type SearchSum = { n: number; by_status: Record<string, number>; pct: number; km2: number; unassigned: string[] };
export type SearchIn = { radius_m: number; mode: "pierscienie" | "siatka"; rings?: number; cell_m?: number; replace?: boolean };
export type Conditions = { source: string; date: string | null; wind_kmh: number; wind_from: number; isi: number; fwi: number | null;
  landcover: string; forest: number; override: any };
export type Tactical = { incident_id: number; kind: string; conditions: Conditions; features: TacFeature[];
  spread: { type: "Feature"; geometry: Geom; properties: { hours: number; fuel: string; ros_m_min: number; head_m: number; back_m: number;
    area_ha: number; exposure: Exposure } }[];
  water: { id: string; kind: string; name: string | null; lat: number; lon: number; m: number }[];
  seveso: { id: string; kind: string; name: string | null; lat: number; lon: number; m: number; label: string }[];
  warnings: { code: string; level: string; text: string; hours?: number }[]; spread_note: string; local?: boolean;
  hazmat?: Hazmat | null; search?: SearchSum | null; terrain?: TerrainPlan | null; swarm?: SwarmFacts | null };
/** Co rój wie o zdarzeniu (fakty z tablicy) — mapa taktyczna i widok KDR. */
export type Wind = { kmh: number; from: number; gust?: number | null };
export type SwarmFacts = {
  wiatr_za_60?: { now: Wind; t60: Wind; shift_deg: number; eta_min: number | null; significant: boolean; source: string; text?: string };
  ogien_za_60?: { geometry: AnyGeom; text: string; wind_kmh?: number; wind_from?: number };
  burza_eta?: { eta_min: number; level?: number; text: string };
  woda_min?: { minutes: number | null; litres: number; use_lpm: number; streams: number; text: string };
  potrzeby_woda?: { cisterns: number; text: string };
  plan_sil?: { text?: string };
};
/** Plan terenowy (AI): trasy dojazdu sił, zamknięcia, ewakuacja, terminy ewakuacji, miejsca SD / PPS — backend routing/plan.py. */
export type AnyGeom = { type: string; coordinates: any };
export type TerrainRoute = { unit_id: string; unit_name: string; unit_kind?: string; stage: string; profile: string; profile_label: string;
  geometry?: AnyGeom; time_min?: number; turnout_min?: number; eta_min?: number; length_km?: number;
  streets?: { name: string; m: number; named?: boolean }[]; warnings?: { kind: string; text: string }[]; detour_min?: number; error?: string };
export type TerrainSite = { rank: number; lon: number; lat: number; score: number; max_score: number; dist_m: number; drive_min: number | null;
  elev_m: number | null; rel_m: number | null; why: string[] };
export type TerrainShelter = { label: string; name: string | null; lon: number; lat: number; capacity: number; capacity_known: boolean; dist_km: number };
export type TerrainGroup = { shelter: TerrainShelter; pop: number; vehicles: number; queue_min: number; travel_p50_min: number; travel_max_min: number;
  clearance_min: [number, number]; main_route: { geometry: AnyGeom; streets: string[]; length_km: number }; over_capacity: boolean };
export type TerrainTrigger = { place: string; lon: number; lat: number; pop: number; fire_min: number; fire_at: string; latest: string;
  left_min: number; clearance_min: [number, number]; shelter: string };
export type TerrainClosure = { kind: string; label: string; mode: "block" | "penalty"; penalty_s: number; ref: string | null; geometry: AnyGeom; edges: number };
export type TerrainPlan = { available: boolean; reason?: string; computed_at?: string; graph?: string; took_s?: number;
  approach?: { target: { lon: number; lat: number; label: string }; upwind: { on: boolean; wind_from?: number; sector_deg?: number; radius_m?: number };
    routes: TerrainRoute[] };
  closures?: TerrainClosure[];
  evacuation?: { zone: AnyGeom; zone_label: string; population: number; clusters: number; clearance_min?: [number, number]; groups: TerrainGroup[];
    corridors: { features: { geometry: AnyGeom; properties: { pop: number } }[] } | null; conflicts: { unit_name: string; text: string }[];
    unreached: number; note?: string } | null;
  triggers?: TerrainTrigger[];
  sites?: { sd: TerrainSite[]; pps: TerrainSite[]; weights?: any; note?: string };
  spread_model?: { fuel?: string; dem?: boolean; res_m?: number } | null; assumptions?: Record<string, any> | null };
export interface TacticalSource {
  get(iid: number): Promise<Tactical>;
  addFeature(iid: number, b: { kind: string; geom: Geom; label?: string }): Promise<Tactical>;
  removeFeature(iid: number, fid: number): Promise<Tactical>;
  conditions?(iid: number, b: { wind_kmh?: number; wind_from?: number; isi?: number; landcover?: string; note?: string }): Promise<Tactical>;
  hazmat?(iid: number, b: HazmatIn): Promise<Tactical>;
  search?(iid: number, b: SearchIn): Promise<Tactical>;
  sector?(iid: number, fid: number, b: { status?: string; team?: string; pct?: number }): Promise<Tactical>;
  /** „AI: plan terenowy” — przelicz teraz (serwer z grafem drogowym) */
  terrain?(iid: number): Promise<Tactical>;
  /** gotowy plan działań zdarzenia (raport + mapa) */
  plan?(iid: number): Promise<any>;
}
export const apiTactical: TacticalSource = {
  get: (iid) => get(`/api/live/incidents/${iid}/tactical`),
  addFeature: (iid, b) => post(`/api/live/incidents/${iid}/features`, b),
  removeFeature: async (iid, fid) => {
    const r = await fetch(`/api/live/incidents/${iid}/features/${fid}`, { method: "DELETE", credentials: "same-origin", headers: csrfHeaders() });
    if (!r.ok) { let m = `${r.status}`; try { m = (await r.json()).detail || m; } catch { /* */ } throw new Error(m); }
    return r.json();
  },
  conditions: (iid, b) => post(`/api/live/incidents/${iid}/conditions`, b),
  hazmat: (iid, b) => post(`/api/live/incidents/${iid}/hazmat`, b),
  search: (iid, b) => post(`/api/live/incidents/${iid}/search`, b),
  sector: (iid, fid, b) => post(`/api/live/incidents/${iid}/sectors/${fid}`, b),
  terrain: async (iid) => { await post(`/api/live/incidents/${iid}/terrain`, {}); return get(`/api/live/incidents/${iid}/tactical`); },
  plan: (iid) => get(`/api/plans/incident/${iid}`),
};

/** Siły w akcji (live/Forces.tsx). */
export type BoardUnit = { unit_id: string; unit_name: string; unit_kind: string; status: string; incident_id: number; title: string;
  inc_kind: string; kppsp_id: string | null; lat: number; lon: number; dispatched_at: string; onscene_at: string | null;
  since_dispatch: number; on_scene: number | null; rotate: boolean };
export type Move = { id: number; unit_id: string; unit_name: string; unit_kind: string; to_name: string | null; to_lat: number; to_lon: number;
  from_lat: number; from_lon: number; kppsp_id: string | null; mode: string; at: string; note: string | null };
export type Board = { units: BoardUnit[]; routes: { unit_id: string; unit_name: string; unit_kind: string; n: number; active: number }[];
  moves: Move[]; rotate_min: number; counts: { in_action: number; on_scene: number; rotate: number; routes: number; moves: number } };
export type Coverage = { kppsp_id: string; name: string; mode: string; pop: number; pop_base: number; pop_now: number; pop_lost: number;
  threshold_min: number; busy: number; moves?: Move[]; cells: { h3: string; pop: number; base: number | null; now: number | null; state: "ok" | "luka" | "poza" }[] };
export interface ForcesSource {
  board(mode: string): Promise<Board>;
  coverage(mode: string): Promise<Coverage[]>;
  endMove(id: number): Promise<any>;
}
export const apiForces: ForcesSource = {
  board: (mode) => get(`/api/live/forces?mode=${mode}`),
  coverage: (mode) => get(`/api/live/coverage?mode=${mode}`),
  endMove: (id) => post(`/api/live/moves/${id}/end`, {}),
};

export const CALL_PRIORITY: Record<number, string> = { 1: "P1", 2: "P2", 3: "P3" };
export const CALL_RGB: Record<number, [number, number, number]> = { 1: [200, 32, 47], 2: [239, 125, 22], 3: [92, 116, 140] };

export type Proposal = { id: number; at: string; incident_id: number | null; area_id: string | null; kind: string; kind_label: string;
  title: string; params: any; reason: string | null; source: string; status: string; decided_by_name?: string | null;
  decided_at?: string | null; decision_note?: string | null; provider?: string | null;
  /** rój: agent (podpis), ryzyko (low = autopilot może wykonać sam), priorytet, uwagi Krytyka, unieważnienie przez plan */
  agent?: string | null; agent_name?: string | null; risk?: "low" | "ops" | "never"; priority?: number; auto?: boolean;
  critique?: Critique[] | null; superseded_by?: number | null;
  /** autonomia „z oknem Cofnij”: czynność wykonana przez AI czeka na potwierdzenie człowieka do `confirm_by` */
  confirm_by?: string | null; confirmed_at?: string | null; confirmed_by_name?: string | null; awaiting_confirm?: boolean;
  effects_text?: string | null; effects?: { features?: number[]; dispatch?: { incident_id: number; unit_id: string }[] } | null;
  /** „Na podstawie”: rekordy danych, z których wynika propozycja (bez nich backend ją odrzuca) + etykiety */
  basis?: BasisRec[] | null; labels?: string[] | null };
export type BasisRec = { zrodlo: string; rekord?: string; czas?: string; wartosc?: string; metoda?: string; typ?: string; source_id?: string };
export type Critique = { agent: string; level: "konflikt" | "ryzyko" | "uwaga" | string; text: string; ref?: number | null };
/** Rój agentów: karty agentów z poziomem autonomii i „co widzi”, strumień czynności, fakty. */
export type SwarmLevel = "auto" | "auto_low" | "propose" | "off";
export type SwarmAgent = { id: string; name: string; role: string; icon: string; scope: "incident" | "area"; order: number;
  level: SwarmLevel; level_label: string; last_tick: string | null; last_ms: number | null; last_error: string | null;
  pending: number; total: number; auto: number; sees: string[] };
export type SwarmFeed = { id: number; at: string; agent: string | null; agent_name: string | null; kind: string; kind_label: string;
  title: string; status: string; auto: boolean; critique: Critique[] | null; incident_id: number | null };
export type SwarmStatus = { incident_id: number | null; agents: SwarmAgent[]; feed: SwarmFeed[]; facts: any[];
  levels: Record<SwarmLevel, string>; note: string };
export interface SwarmSource {
  incident(iid: number): Promise<SwarmStatus>;
  area?(): Promise<SwarmStatus>;
  setLevel?(agent: string, level: SwarmLevel, iid: number): Promise<unknown>;
  /** poziom dla obszaru (KP / KW / kraj); agent „*” — wszyscy; „inherit” — jak obszar nadrzędny */
  setAreaLevel?(agent: string, level: SwarmLevel | "inherit", areaId: string): Promise<unknown>;
  undo(pid: number): Promise<unknown>;
  confirm?(pid: number): Promise<unknown>;
  confirmAll?(iid: number): Promise<unknown>;
}
export const apiSwarm: SwarmSource = {
  incident: (iid) => get(`/api/swarm/incidents/${iid}`),
  area: () => get("/api/swarm/area"),
  setLevel: (agent, level, iid) => post("/api/swarm/autonomy", { agent, level, incident_id: iid }),
  setAreaLevel: (agent, level, areaId) => post("/api/swarm/autonomy", { agent, level, area_id: areaId }),
  undo: (pid) => post(`/api/swarm/proposals/${pid}/undo`, {}),
  confirm: (pid) => post(`/api/swarm/proposals/${pid}/confirm`, {}),
  confirmAll: (iid) => post("/api/swarm/confirm-all", { incident_id: iid }),
};
export type AiEvent = { type: "start" | "tool" | "text" | "link" | "proposal" | "notice" | "error" | "done"; [k: string]: any };
export type AiMeta = { provider: string; configured: string; model: string | null; daily_limit: number; used_today: number;
  over_limit: boolean; note: string };
export interface AiSource {
  meta(): Promise<AiMeta>;
  proposals(incidentId?: number): Promise<Proposal[]>;
  decide(id: number, b: { accept: boolean; note?: string; unit_id?: string; text?: string; option?: number; selected?: number[] }): Promise<Proposal>;
  /** decyzja pakietem („Przyjmij wszystkie”) — każda propozycja osobno w dzienniku zmian */
  decideBatch(ids: number[], accept: boolean, note?: string): Promise<{ done: Proposal[]; skipped: { id: number; why: string }[] }>;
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
  decideBatch: (ids, accept, note) => post("/api/ai/proposals/decide-batch", { ids, accept, note }),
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
  /** ewidencja PSP: rodzaj P/MZ/AF, podrodzaj, rodzaje MZ, flagi, parametry wielkości */
  ewid?(id: number, b: EwidIn): Promise<Detail>;
  /** dobór sił wg ramowych wytycznych → propozycja do decyzji */
  proposeWg?(id: number): Promise<unknown>;
  /** poszkodowani: karty P1… (START, MDR, ZRM) */
  casualty?(id: number, b: CasualtyIn, cid?: number): Promise<Detail>;
  action?(id: number, code: string, on: boolean): Promise<Detail>;
  /** Informacja ze zdarzenia (IzZ) */
  report?: ReportSource;
  /** kolejka zgłoszeń masowych (brak = źródło jej nie obsługuje) */
  calls?: CallsSource;
  /** mapa taktyczna zdarzenia */
  tactical?: TacticalSource;
  /** siły w akcji: tablica, pokrycie, przesunięcia */
  forces?: ForcesSource;
  /** rój agentów: stan, poziomy autonomii, „Cofnij” czynności autopilota */
  swarm?: SwarmSource;
}

export const apiCalls: CallsSource = {
  list: () => get("/api/live/calls"),
  create: (b) => post("/api/live/calls", b),
  status: (id, status, note) => post(`/api/live/calls/${id}/status`, { status, note }),
  done: (id) => post(`/api/live/calls/${id}/done`, {}),
  unassign: (id) => post(`/api/live/calls/${id}/unassign`, {}),
  plan: (mode) => post("/api/live/calls/plan", { mode }),
  summary: (mode) => get(`/api/live/calls/summary${mode ? `?mode=${mode}` : ""}`),
};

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
  ewid: (id, b) => post(`/api/live/incidents/${id}/ewid`, b),
  proposeWg: (id) => post(`/api/live/incidents/${id}/requirements/propose`, {}),
  casualty: (id, b, cid) => post(`/api/live/incidents/${id}/casualties${cid ? `/${cid}` : ""}`, b),
  action: (id, code, on) => post(`/api/live/incidents/${id}/actions`, { code, on }),
  report: {
    get: (id) => get(`/api/live/incidents/${id}/report`),
    save: (id, fields) => post(`/api/live/incidents/${id}/report`, { fields }),
    approve: (id) => post(`/api/live/incidents/${id}/report/approve`, {}),
    csv: (id) => `/api/live/incidents/${id}/report.csv`,
  },
  ai: apiAi,
  calls: apiCalls,
  tactical: apiTactical,
  forces: apiForces,
  swarm: apiSwarm,
};

/** Wskazanie punktu: zwraca funkcję anulowania (np. zamknięcie formularza w trakcie wskazywania). */
/** Rysowanie na mapie: punkt, linia albo obszar (klik — wierzchołek, Enter / dwuklik — koniec, Esc — anuluj). */
export type PickShape = ((type: "Point" | "LineString" | "Polygon", cb: (g: Geom) => void, label?: string) => () => void) | null;
export type PickPoint = ((cb: (lat: number, lon: number) => void, label?: string) => () => void) | null;
type Ctx = {
  available: boolean; canWrite: boolean; source: LiveSource; incidents: Incident[]; version: number; reload: () => void;
  bump: () => void; error: string | null;
  /** wskazanie punktu na mapie (rejestruje mapa sytuacyjna) */
  pickPoint: PickPoint; setPickPoint: (f: PickPoint) => void;
  pickShape: PickShape; setPickShape: (f: PickShape) => void;
  /** obraz taktyczny otwartej karty zdarzenia (rysuje go mapa) */
  tac: Tactical | null; setTac: (t: Tactical | null) => void;
  /** pokrycie rejonu pokazywane na mapie (panel „Siły”) */
  cov: Coverage[] | null; setCov: (c: Coverage[] | null) => void;
  /** odtwarzacz ćwiczenia (demo) podmienia źródło */
  setSource: (s: LiveSource | null) => void; player: boolean;
  /** ćwiczenie na żywo w demo: id nagrania (odtwarza live/player.tsx) */
  exercise: string | null; startExercise: (id: string) => void; stopExercise: () => void;
  /** oczekujące propozycje AI w obszarze konta */
  proposals: Proposal[];
  /** kolejka zgłoszeń masowych (otwarte + z ostatniej doby) */
  calls: Call[];
  /** prośba o otwarcie asystenta (z kontekstem zdarzenia) — obsługuje mapa sytuacyjna */
  askAi: { incidentId: number | null; text?: string; n: number } | null; openAi: (incidentId: number | null, text?: string) => void;
};
const LiveCtx = createContext<Ctx | null>(null);
export const useLive = () => useContext(LiveCtx)!;
export const LIVE_KINDS = new Set(["incident", "incident_log", "dispatch", "proposal", "proposal_decision", "ai", "call", "tactical", "forces"]);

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
  const [pickShape, setPickShapeRaw] = useState<PickShape>(null);
  const setPickShape = useCallback((f: PickShape) => setPickShapeRaw(() => f), []);
  const [tac, setTac] = useState<Tactical | null>(null);
  const [cov, setCov] = useState<Coverage[] | null>(null);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [calls, setCalls] = useState<Call[]>([]);
  const [askAi, setAskAi] = useState<Ctx["askAi"]>(null);
  const [exercise, setExercise] = useState<string | null>(null);
  const startExercise = useCallback((id: string) => setExercise(id), []);
  const stopExercise = useCallback(() => { setExercise(null); setCustom(null); setClock(null); }, []);
  const openAi = useCallback((incidentId: number | null, text?: string) => setAskAi((a) => ({ incidentId, text, n: (a?.n ?? 0) + 1 })), []);
  const setPickPoint = useCallback((f: PickPoint) => setPickPointRaw(() => f), []);
  const srcRef = useRef(source);
  srcRef.current = source;
  const reload = useCallback(() => {
    if (!available) { setIncidents([]); setCalls([]); return; }
    srcRef.current.list(true).then((r) => { setIncidents(r); setError(null); }).catch((e) => setError(String(e?.message || e)));
    srcRef.current.ai.proposals().then(setProposals).catch(() => setProposals([]));
    if (srcRef.current.calls) srcRef.current.calls.list().then(setCalls).catch(() => setCalls([]));
    else setCalls([]);
  }, [available]);
  useEffect(() => { reload(); }, [reload, source, auth.user?.id]);
  const bump = useCallback(() => { setVersion((v) => v + 1); reload(); }, [reload]);
  useTeamEvents((e) => { if (LIVE_KINDS.has(e.kind) && !custom) bump(); }, [bump, custom]);
  const value = useMemo(() => ({ available, canWrite, source, incidents, version, reload, bump, error, pickPoint, setPickPoint, pickShape, setPickShape, tac, setTac, cov, setCov,
    setSource: setCustom, player: !!custom, proposals, calls, askAi, openAi, exercise, startExercise, stopExercise }),
  [available, canWrite, source, incidents, version, reload, bump, error, pickPoint, setPickPoint, pickShape, setPickShape, tac, cov, custom, proposals, calls, askAi, openAi,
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
