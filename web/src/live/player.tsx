import React, { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../context";
import { PSP, ewidLocal, type Ewid } from "./psp";
import { evaluate as wymLocal } from "./dispatchRules";
import { casApply, casStats } from "./Casualties";
import { KINDS, PRIORITY, setClock, useLive, type AiEvent, type AiSource, type Board, type Call, type CallSummary, type Coverage,
  type Detail, type Dispatch, type EwidIn, type Incident, type LiveSource, type LogEntry, type Move, type NearUnit, type Proposal, type TacFeature,
  type Tactical, type Casualty, type Actions, type Report, type SwarmAgent, type SwarmLevel, type SwarmSource, type SwarmStatus } from "./store";

/** Ćwiczenie na żywo w demo (bez serwera): odtwarzacz nagranego przebiegu (`python -m pozoga.live_record`).
 *  Stan składany od nowa z nagranych zdarzeń do bieżącej chwili ćwiczenia + działania oglądającego. Zdarzenia zależne
 *  od decyzji (`requires`) startują dopiero po przyjęciu propozycji, `unless` — gdy jej nie przyjęto. Skutki przyjęcia
 *  (dysponowanie, etap, status, wpis) odtwarzacz składa z parametrów propozycji — decyzje naprawdę zmieniają przebieg. */

type RecEv = { t: number; type: "create" | "log" | "stage" | "status" | "proposal" | "call" | "tactical" | "ewid" | "cas" | "act" | "report"
    | "swarm" | "critique" | "supersede" | "undo" | "confirm" | "level" | "plan"; iid?: number; requires?: number; area?: string; agent?: string;
  level?: string;
  dt?: number; unless?: number; incident?: any; nearest?: NearUnit[]; entry?: any; unit_id?: string; stage?: string; status?: string;
  dispatch?: any; p?: any; c?: Call; snap?: any; plan?: any; data?: any; pid?: number; by?: number; note?: string; critique?: any[] };
/** Macierz dojazdów zastępów KSRG do komórek komendy (z nagrania) — pokrycie „teraz” liczone po decyzjach oglądającego. */
type CoverRec = { kppsp_id: string; name: string; cells: { h3: string; pop: number }[];
  units: { id: string; name: string; kind: string; kppsp_id: string | null; lat: number; lon: number; ready: boolean }[];
  T: number[][]; moves: Record<string, number[]> };
export type Recording = { id: string; title: string; description: string; area_id?: string; duration_s: number; recorded_at: string;
  provider: string; user_name: string; events: RecEv[]; chats: Record<string, { t: number; events: AiEvent[] }[]>;
  questions: { q: string; incident: number | null }[]; cover?: CoverRec[]; agents?: SwarmAgent[];
  /** poziom autonomii nagrania (domyślny dla agentów): „auto” — pakiet startowy przy zdarzeniu, „auto_low” — stary autopilot */
  autonomy?: string;
  settings?: { work_min: Record<string, number>; incident_kind: Record<string, string>; rotate_min: number; cover_min: number; cover_lost: number } };
type Local = { s: number; type: "log" | "status" | "dispatch" | "stage" | "create" | "decide" | "call_status" | "call_done" | "call_unassign"
    | "feat_add" | "feat_del" | "move_end" | "ewid" | "cas" | "act" | "report" | "undo" | "level" | "confirm";
  /** poziom: agent „*” — wszyscy; bez `iid` — dla całego obszaru ćwiczenia (KP / KW) */
  agent?: string; level?: SwarmLevel | "inherit"; area?: string; auto?: boolean; iid?: number; text?: string; kind?: string; status?: string; unit?: any; stage?: string; note?: string; pid?: number; accept?: boolean;
  inc?: any; data?: any; cid?: number; feat?: TacFeature; fid?: number; mid?: number };

/** Trasy z kolejki w ćwiczeniu: czas przejazdu i pracy zastępu skrócony (inaczej jedno zgłoszenie trwałoby godzinę). */
export const CALL_SPEEDUP = 10;
const CALL_INC = 1000;          // zdarzenie z kolejki w ćwiczeniu: id = 1000 + numer zgłoszenia
const OPEN_CALL = new Set(["nowe", "przydzielone", "w realizacji"]);
const FEAT_LABEL: Record<string, string> = { strefa: "strefa zagrożenia", sektor: "sektor / odcinek bojowy", linia: "linia obrony",
  ewakuacja: "droga ewakuacji", pps: "punkt przyjęcia sił (PPS)", sd: "stanowisko dowodzenia", woda: "punkt czerpania wody",
  zamkniecie: "droga zamknięta", zbiorka: "miejsce zbiórki ewakuowanych", trasa: "trasa dojazdu" };
const TERRAIN_KINDS = new Set(["miejsce_sd", "miejsce_pps", "plan_ewakuacji", "ewakuacja_termin", "trasa"]);
/** Obiekty mapy z przyjętej propozycji planu terenowego (jak routing/plan.py na serwerze). */
function terrainFeatures(p: Proposal, prm: any, at: string): TacFeature[] {
  const f = (k: number, kind: string, geom: any, label: string): TacFeature =>
    ({ id: 950000 + p.id * 10 + k, kind, kind_label: FEAT_LABEL[kind] || kind, label, geom, at, author: ME });
  if (p.kind === "miejsce_sd" || p.kind === "miejsce_pps") {
    const opts = prm.options || [];
    const o = opts[Math.max(0, Math.min(opts.length - 1, (+prm.option || 1) - 1))];
    if (!o) return [];
    const sd = p.kind === "miejsce_sd";
    return [f(0, sd ? "sd" : "pps", { type: "Point", coordinates: [o.lon, o.lat] }, `${sd ? "Stanowisko dowodzenia" : "PPS"} (wariant ${o.rank})`)];
  }
  if (p.kind === "plan_ewakuacji") return (prm.groups || []).flatMap((g: any, i: number) => {
    const nm = g.shelter.name || g.shelter.label;
    return [f(2 * i + 1, "zbiorka", { type: "Point", coordinates: [g.shelter.lon, g.shelter.lat] }, `zbiórka: ${nm}`),
      f(2 * i + 2, "ewakuacja", g.route, `ewakuacja → ${nm}`)];
  });
  if (p.kind === "trasa" && prm.geometry) return [f(0, "trasa", prm.geometry, `trasa: ${prm.unit_name}`)];
  return [];
}
/** Strefa wstępna z pakietu startowego AI (okrąg / klin / izochrona) → obiekty „strefa” na mapie. */
function zoneFeatures(p: Proposal, at: string): TacFeature[] {
  return (p.params?.zones || []).map((z: any, k: number) => ({ id: 940000 + p.id * 10 + k, kind: "strefa", kind_label: FEAT_LABEL.strefa,
    label: z.label, geom: z.geom, at, author: ME, props: { wstepna: true, basis: p.params.basis } }));
}
function terrainLog(kind: string, prm: any, tag: string): string {
  if (kind === "miejsce_sd" || kind === "miejsce_pps") {
    const o = (prm.options || [])[(+prm.option || 1) - 1] || prm.options?.[0];
    return `${kind === "miejsce_sd" ? "Stanowisko dowodzenia" : "PPS"}: wariant ${o?.rank ?? 1} — ${(o?.why || []).slice(0, 4).join("; ")} (${tag})`;
  }
  if (kind === "plan_ewakuacji") return `Plan ewakuacji (${prm.zone_label}): ok. ${prm.population} os., miejsca zbiórki: ` +
    `${(prm.groups || []).map((g: any) => g.shelter.name || g.shelter.label).join("; ")}; szacunek ${prm.clearance_min?.[0]}–${prm.clearance_min?.[1]} min (${tag})`;
  if (kind === "ewakuacja_termin") return `Decyzja: ewakuacja ${prm.place} (ok. ${prm.pop} os.) do: ${prm.shelter} (${tag})`;
  return `Zmiana trasy ${prm.unit_name}: ${(prm.via || []).join(", ")} (ok. ${Math.round(prm.eta_min)} min) — powód: ${prm.reason} (${tag})`;
}
type Leg = { cid: number; leg: number; at: number };
type Route = { unit_id: string; unit_name: string; unit_kind: string; equipment?: Record<string, number>; start?: [number, number];
  queue: Leg[]; cur: (Leg & { start: number; onscene: number; end: number }) | null; free: number;
  done: (Leg & { start: number; onscene: number; end: number })[] };

const STAGE_COL: Record<string, keyof Dispatch> = { "zadysponowany": "dispatched_at", "w drodze": "enroute_at", "na miejscu": "onscene_at",
  "powrót": "returning_at", "zakończony": "done_at" };
const STAGES = ["zadysponowany", "w drodze", "na miejscu", "powrót", "zakończony"];
const ME = "Ty (ćwiczenie)";
const LOG_LABEL: Record<string, string> = { zgloszenie: "zgłoszenie", meldunek: "meldunek", dysponowanie: "dysponowanie", status: "status",
  uwaga: "uwaga", ai: "asystent AI" };

class Player {
  rec: Recording;
  wall0 = Date.now();          // czas ćwiczenia 0 s = chwila startu (zegar ćwiczenia biegnie z prędkością odtwarzania)
  offset = 0; t0 = performance.now(); speed = 4; running = true;
  local: Local[] = [];
  seq = 0;
  constructor(rec: Recording) { this.rec = rec; }
  now() { return Math.min(this.rec.duration_s + 120, this.offset + (this.running ? (performance.now() - this.t0) / 1000 * this.speed : 0)); }
  setSpeed(x: number) { this.offset = this.now(); this.t0 = performance.now(); this.speed = x; }
  toggle() { this.offset = this.now(); this.t0 = performance.now(); this.running = !this.running; }
  at(s: number) { return new Date(this.wall0 + s * 1000).toISOString(); }

  /** Stan na chwilę `s`: zdarzenia, propozycje, kiedy propozycję „spełniono” (przyjęcie albo ręczne dysponowanie tej jednostki). */
  fold(s = this.now()) {
    const inc = new Map<number, Detail>();
    const near = new Map<number, NearUnit[]>();
    const props = new Map<number, Proposal & { rule?: string }>();
    const decisions = new Map<number, Local>();
    for (const l of this.local) if (l.type === "decide") decisions.set(l.pid!, l);
    const recProps = this.rec.events.filter((e) => e.type === "proposal").map((e) => e.p);
    const sat = new Map<number, number>();
    for (const [pid, d] of decisions) if (d.accept) sat.set(pid, d.s);
    for (const l of this.local) {
      if (l.type !== "dispatch") continue;
      for (const p of recProps) if (p.kind === "dysponowanie" && p.incident_id === l.iid && p.params.unit_id === l.unit.unit_id && !sat.has(p.id)) sat.set(p.id, l.s);
    }
    const te = (e: RecEv): number | null => {
      if (e.requires != null) { const x = sat.get(e.requires); return x == null ? null : x + (e.dt ?? 0); }
      if (e.unless != null) { const x = sat.get(e.unless); if (x != null && x <= e.t) return null; }
      return e.t;
    };
    // rój: poziom agenta ustawiony przez oglądającego — „wyłączony” ukrywa jego późniejsze propozycje, „tylko propozycje”
    // zamienia czynność autopilota w propozycję do decyzji (wpis nie trafia sam do osi czasu)
    const items: { s: number; o: number; rec?: RecEv; loc?: Local }[] = [];
    const lvAt = (iid: number, agent: string, x: number) => this.levelAt(iid, agent, x);
    const offP = new Set<number>(), demoted = new Set<number>();
    for (const e of this.rec.events) {
      if (e.type !== "proposal" || !e.p.agent || e.p.incident_id == null) continue;
      const x = te(e);
      if (x == null) continue;
      const lv = lvAt(e.p.incident_id, e.p.agent, x);
      if (lv === "off") offP.add(e.p.id);
      else if (e.p.auto && (lv === "propose" || (lv === "auto_low" && e.p.risk !== "low"))) demoted.add(e.p.id);
    }
    // czynności operacyjne wykonane przez AI w nagraniu (siły, strefa wstępna, SD/PPS…) — odtwarzacz składa ich skutki
    // sam (jak przy „Przyjmij”), żeby oglądający mógł je cofnąć; wpisy z nich są w nagraniu (data.proposal)
    const undoneAt = this.undoneAt(te);
    this.rec.events.forEach((e, i) => {
      if (e.type !== "proposal" || !e.p.auto || e.p.risk !== "ops" || offP.has(e.p.id) || demoted.has(e.p.id)) return;
      const x = te(e);
      if (x == null || x > s) return;
      // zaraz po zdarzeniu propozycji w nagraniu (po „create” zdarzenia z tej samej chwili), przed kolejnymi
      items.push({ s: x, o: i + 0.5, loc: { s: x, type: "decide", pid: e.p.id, accept: true, auto: true } as Local });
      if (!sat.has(e.p.id)) sat.set(e.p.id, x);          // zdarzenia nagrania zależne od tej czynności (requires)
      const u = undoneAt.get(e.p.id);
      if (u != null && u <= s) items.push({ s: u, o: 2e6, loc: { s: u, type: "undo", pid: e.p.id } as Local });
    });
    this.rec.events.forEach((e, i) => { const x = te(e); if (x != null && x <= s) items.push({ s: x, o: i, rec: e }); });
    this.local.forEach((l, i) => items.push({ s: l.s, o: 1e6 + i, loc: l }));
    items.sort((a, b) => a.s - b.s || a.o - b.o);
    let lid = 1e7;
    const addLog = (d: Detail, s0: number, e: Partial<LogEntry>) => {
      d.log.push({ id: e.id ?? lid++, at: this.at(s0), author_kind: e.author_kind || "human", author_name: e.author_name || ME,
        kind: e.kind || "meldunek", kind_label: e.kind_label || LOG_LABEL[e.kind || "meldunek"] || e.kind!, text: e.text || "", data: e.data });
      d.updated_at = this.at(s0);
    };
    const setStage = (d: Detail, unit: string, stage: string, s0: number) => {
      const x = d.dispatches.find((y) => y.unit_id === unit);
      if (!x || STAGES.indexOf(x.status) >= STAGES.indexOf(stage)) return false;
      x.status = stage; (x as any)[STAGE_COL[stage]] = this.at(s0);
      if (stage === "na miejscu" && d.status === "zgłoszone") d.status = "w toku";
      return true;
    };
    const setStatus = (d: Detail, st: string, s0: number) => {
      if (d.status === st) return false;
      const from = d.status;
      d.status = st;
      if (st === "zakończone") { d.closed_at = this.at(s0); d.dispatches.forEach((x) => { if (x.status !== "zakończony") { x.status = "zakończony"; x.done_at = this.at(s0); } }); }
      addLog(d, s0, { kind: "status", text: `Status: ${from} → ${st}`, author_name: ME });
      return true;
    };
    const dispatch = (d: Detail, u: any, s0: number, note?: string, aiPid?: number) => {
      if (d.dispatches.some((x) => x.unit_id === u.unit_id && x.status !== "zakończony")) return;
      d.dispatches.push({ id: lid++, unit_id: u.unit_id, unit_name: u.unit_name, unit_kind: u.unit_kind, status: "zadysponowany",
        minutes: u.minutes ?? null, dispatched_at: this.at(s0), equipment: u.equipment, note, ...(aiPid ? { ai_pid: aiPid } : {}) } as Dispatch);
      if (d.status === "zgłoszone") d.status = "w toku";
      if (aiPid) return;                 // czynność AI z nagrania — wpis „Zadysponowano…” jest w nagraniu
      addLog(d, s0, { kind: "dysponowanie", text: `Zadysponowano: ${u.unit_name}${u.minutes ? ` (dojazd ok. ${Math.round(u.minutes)} min)` : ""}${note ? `. ${note}` : ""}` });
    };
    // „Cofnij” czynności AI: zastępy odwołane, zdarzenie wraca do „zgłoszone”, gdy nikt inny nie jedzie
    const recall = (pid: number, s0: number) => {
      for (const d of inc.values()) {
        let hit = false;
        for (const x of d.dispatches) if ((x as any).ai_pid === pid && x.status !== "zakończony" && x.status !== "na miejscu" && x.status !== "powrót") {
          x.status = "zakończony"; x.done_at = this.at(s0); x.note = `${x.note || ""} [odwołany]`.trim(); hit = true;
          addLog(d, s0, { kind: "dysponowanie", text: `Odwołano: ${x.unit_name} (cofnięcie czynności AI #${pid})` });
        }
        if (hit && d.status === "w toku" && !d.dispatches.some((x) => x.status !== "zakończony")) d.status = "zgłoszone";
      }
    };
    for (const it of items) {
      const s0 = it.s;
      if (it.rec) {
        const e = it.rec;
        if (e.type === "create") {
          const i = e.incident;
          inc.set(i.id, { ...i, created_at: this.at(s0), updated_at: this.at(s0), closed_at: null, log: [], dispatches: [] });
          near.set(i.id, e.nearest || []);
        } else {
          const d = inc.get(e.iid ?? e.p?.incident_id);
          if (e.type === "proposal") {
            if ((!d && e.p.incident_id) || offP.has(e.p.id)) continue;
            const auto = !!e.p.auto && !demoted.has(e.p.id);
            props.set(e.p.id, { ...e.p, rec_at: e.p.at, auto, at: this.at(s0), status: auto ? "przyjęta" : "oczekuje",
              decided_by_name: auto ? (e.p.risk === "ops" ? "AI samodzielnie (do potwierdzenia)" : "Asystent AI (autopilot)") : null,
              decision_note: null } as any);
          } else if (d) {
            const pr = e.type === "log" ? e.entry?.data?.proposal : undefined;
            if (e.type === "log" && !(pr != null && (offP.has(pr) || demoted.has(pr)))) addLog(d, s0, e.entry);
            else if (e.type === "stage" && setStage(d, e.unit_id!, e.stage!, s0)) addLog(d, s0, { kind: "status", text: `${e.dispatch?.unit_name || e.unit_id}: ${e.stage}`, author_name: this.rec.user_name });
            else if (e.type === "status") setStatus(d, e.status!, s0);
          }
        }
      } else {
        const l = it.loc!;
        if (l.type === "create") { inc.set(l.inc.id, { ...l.inc, created_at: this.at(s0), updated_at: this.at(s0), log: [], dispatches: [] }); near.set(l.inc.id, []);
          addLog(inc.get(l.inc.id)!, s0, { kind: "zgloszenie", text: l.text || "Zgłoszenie" }); continue; }
        if (l.type === "undo") { if (l.pid != null) recall(l.pid, s0); continue; }
        if (l.type === "decide" && l.auto) {      // czynność AI z nagrania: skutki bez wpisów (są w nagraniu)
          const p = props.get(l.pid!);
          const d = p?.incident_id ? inc.get(p.incident_id) : undefined;
          if (!p) continue;
          const note = `AI samodzielnie #${p.id} — do potwierdzenia`;
          if (p.kind === "dysponowanie_plan") {
            for (const k of (p.params.selected ?? (p.params.rows || []).map((_: any, i: number) => i))) {
              const r = (p.params.rows || [])[k]; const d2 = r && inc.get(r.incident_id);
              if (d2) dispatch(d2, { unit_id: r.unit_id, unit_name: r.unit_name, unit_kind: r.unit_kind, minutes: r.minutes }, s0, note, p.id);
            }
          } else if (d && p.kind === "dysponowanie_wg") for (const u of (p.params.units || [])) dispatch(d, u, s0, note, p.id);
          else if (d && p.kind === "dysponowanie") dispatch(d, p.params, s0, note, p.id);
          continue;
        }
        if (l.type === "decide") {
          const p = props.get(l.pid!);
          if (p && l.accept && p.kind === "dysponowanie_plan") {    // plan sił: każdy zaznaczony wiersz do swojego zdarzenia
            const prm = { ...p.params, ...(l.data || {}) };
            const rows: any[] = prm.rows || [];
            const taken = new Set<string>();
            for (const dd of inc.values()) for (const x of dd.dispatches) if (x.status !== "zakończony") taken.add(x.unit_id);
            for (const k of (prm.selected ?? rows.map((_: any, i: number) => i))) {
              const r = rows[k]; const d2 = r && inc.get(r.incident_id);
              if (!d2 || taken.has(r.unit_id)) continue;
              dispatch(d2, { unit_id: r.unit_id, unit_name: r.unit_name, unit_kind: r.unit_kind, minutes: r.minutes }, s0, `plan sił — z propozycji AI #${p.id}`);
              taken.add(r.unit_id);
            }
            continue;
          }
          const d = p?.incident_id ? inc.get(p.incident_id) : undefined;
          if (!p || !l.accept || !d) continue;
          const prm = { ...p.params, ...(l.data || {}) };
          const tag = `z propozycji AI #${p.id}`;
          if (p.kind === "dysponowanie_wg") {     // zestaw wg ramowych wytycznych: każdy zastęp z nagranych parametrów
            for (const u of (p.params.units || [])) dispatch(d, u, s0, `${tag} (wiersz ${p.params.row})`);
          } else if (p.kind === "przypomnienie") addLog(d, s0, { kind: "uwaga", text: `Przyjęto przypomnienie: ${prm.text}` });
          else if (p.kind === "ewakuacja_strefy") addLog(d, s0, { kind: "uwaga", text: `Polecenie: ${p.title}` });
          else if (p.kind === "dysponowanie") {
            const u = prm.unit_id === p.params.unit_id ? prm : { ...prm, ...(near.get(d.id)?.find((x) => x.id === prm.unit_id) ? (() => {
              const x = near.get(d.id)!.find((y) => y.id === prm.unit_id)!; return { unit_name: x.name, unit_kind: x.kind, minutes: x.minutes, equipment: x.equipment }; })() : {}) };
            dispatch(d, u, s0, tag);
          } else if (p.kind === "etap") { if (setStage(d, prm.unit_id, prm.stage, s0)) addLog(d, s0, { kind: "status", text: `${prm.unit_name || prm.unit_id}: ${prm.stage}` }); }
          else if (p.kind === "status_zdarzenia") setStatus(d, prm.status, s0);
          else if (p.kind === "wpis") addLog(d, s0, { kind: prm.log_kind || "uwaga", text: prm.text, data: { proposal: p.id } });
          else if (p.kind === "punkt_wody") {
            const o = (prm.options || [])[Math.max(0, (+prm.option || 1) - 1)];
            if (o) addLog(d, s0, { kind: "uwaga", text: `Zaopatrzenie wodne: ${o.kind}${o.name ? ` „${o.name}”` : ""} — ${o.supply?.text} (${tag})` });
          } else if (p.kind === "korekta_miejsca") addLog(d, s0, { kind: "uwaga",
            text: `Przeniesiono ${prm.kind === "sd" ? "stanowisko dowodzenia" : "punkt przyjęcia sił"}: ${prm.risk}; nowe miejsce — ${(prm.to?.why || []).slice(0, 3).join("; ")} (${tag})` });
          else if (TERRAIN_KINDS.has(p.kind)) addLog(d, s0, { kind: p.kind === "trasa" ? "dysponowanie" : "uwaga", text: terrainLog(p.kind, prm, tag) });
          else if (p.kind === "strefa_wstepna") addLog(d, s0, { kind: "uwaga", text: `Strefa wstępna: ${prm.basis} (${tag})` });
          continue;
        }
        const d = inc.get(l.iid!);
        if (!d) continue;
        if (l.type === "log") addLog(d, s0, { kind: l.kind, text: l.text });
        else if (l.type === "status") setStatus(d, l.status!, s0);
        else if (l.type === "dispatch") dispatch(d, l.unit, s0, l.note);
        else if (l.type === "stage" && setStage(d, l.unit.unit_id, l.stage!, s0)) addLog(d, s0, { kind: "status", text: `${l.unit.unit_name}: ${l.stage}` });
      }
    }
    // kolejka zgłoszeń, trasy zastępów, przesunięcia — z nagranych zgłoszeń i decyzji oglądającego
    const { calls, routes, moves } = this.queue(s, props, decisions);
    for (const r of routes.values()) for (const x of [...r.done, ...(r.cur ? [r.cur] : [])]) {
      const c = calls.get(x.cid)!;
      const d = this.callIncident(c, r, x, s);
      inc.set(d.id, d);
    }
    for (const l of this.local) {          // wpisy dyżurnego do zdarzeń z kolejki
      if (l.s > s || (l.iid ?? 0) < CALL_INC || l.type !== "log") continue;
      const d = inc.get(l.iid!);
      if (d) { addLog(d, l.s, { kind: l.kind, text: l.text }); d.log.sort((a, b) => a.at.localeCompare(b.at)); }
    }
    // mapa taktyczna: ostatni nagrany obraz + rysunek oglądającego
    const tac = new Map<number, Tactical>();
    const at = (e: RecEv) => { const x = te(e); return x != null && x <= s; };   // migawki zależne od decyzji (requires/unless)
    for (const e of this.rec.events) if (e.type === "tactical" && at(e) && inc.has(e.iid!)) tac.set(e.iid!, this.rebase(e.snap!, te(e)!));
    const plans = new Map<number, any>();     // plan działań: ostatnia migawka z nagrania (zmienia się razem z akcją)
    for (const e of this.rec.events) if (e.type === "plan" && at(e) && inc.has(e.iid!)) plans.set(e.iid!, e.plan);
    // propozycje: decyzje oglądającego i wygasanie (sytuacja się zmieniła)
    const busy = new Set<string>();
    for (const d of inc.values()) for (const x of d.dispatches) if (x.status !== "zakończony") busy.add(x.unit_id);
    for (const r of routes.values()) if (r.cur || r.queue.length) busy.add(r.unit_id);
    const cov = this.coverage(busy, moves);
    const moved = new Set(moves.map((m) => m.unit_id));
    for (const p of props.values()) {
      if (p.auto) continue;
      const dec = decisions.get(p.id);
      if (!dec && p.kind === "dysponowanie_plan" && (p.params.rows || []).every((r: any) => busy.has(r.unit_id))) {
        p.status = "wygasła"; p.decision_note = "wszystkie jednostki planu już zadysponowane"; continue;
      }
      if (dec) { p.status = dec.accept ? "przyjęta" : "odrzucona"; p.decided_by_name = ME; p.decision_note = dec.note || null; continue; }
      const q = p.params || {};
      const notNew = (ids: number[]) => { for (const id of ids) { const c = calls.get(+id); if (!c) return "zgłoszenie usunięte";
        if (c.status !== "nowe") return `zgłoszenie #${id} jest już ${c.status}`; } return null; };
      const into = p.kind === "scalenie" ? calls.get(+q.into) : undefined;
      const kp = p.kind === "przesuniecie" ? cov.find((c) => c.kppsp_id === q.kppsp_id) : undefined;
      const qWhy = p.kind === "scalenie" ? notNew([q.call_id]) || (into && !OPEN_CALL.has(into.status) ? `zgłoszenie #${into.id} jest już ${into.status}` : null)
        : p.kind === "przydzial" ? notNew(q.calls || []) || (busy.has(q.unit_id) ? `${q.unit_name || q.unit_id} już w akcji` : null)
        : p.kind === "przesuniecie" ? (busy.has(q.unit_id) ? `${q.unit_name || q.unit_id} już w akcji` : moved.has(q.unit_id) ? "zastęp już przesunięty"
          : !kp || kp.pop_lost < (this.rec.settings?.cover_lost ?? 2000) ? "brak luki pokrycia w tej chwili ćwiczenia" : null) : null;
      if (qWhy) { p.status = "wygasła"; p.decision_note = qWhy; continue; }
      const d = p.incident_id ? inc.get(p.incident_id) : undefined;
      const why = !d ? null : d.status === "zakończone" && p.kind !== "komunikat" ? "zdarzenie zakończone"
        : p.kind === "dysponowanie" && busy.has(p.params.unit_id) ? "jednostka już zadysponowana"
        : p.kind === "dysponowanie_wg" && (p.params.units || []).length && p.params.units.every((u: any) => busy.has(u.unit_id)) ? "zestaw już zadysponowany"
        : p.kind === "dysponowanie" && p.rule === "nodisp" && d.dispatches.length ? "zastęp już zadysponowany"
        : p.kind === "etap" && (() => { const x = d.dispatches.find((y) => y.unit_id === p.params.unit_id); return !x || STAGES.indexOf(x.status) >= STAGES.indexOf(p.params.stage); })() ? "etap już zmieniony"
        : p.kind === "status_zdarzenia" && d.status === p.params.status ? "status już ustawiony" : null;
      if (why) { p.status = "wygasła"; p.decision_note = why; }
    }
    // rój: uwagi Krytyka, propozycje zastąpione planem sił, cofnięte czynności autopilota (nagrane + oglądającego)
    const undone = new Map<number, number>();
    for (const e of this.rec.events) {
      if ((e.type !== "critique" && e.type !== "supersede" && e.type !== "undo") || !at(e)) continue;
      const p = props.get(e.pid!);
      if (e.type === "critique" && p) p.critique = e.critique;
      else if (e.type === "supersede" && p && p.status === "oczekuje") { p.status = "wygasła"; p.superseded_by = e.by; p.decision_note = e.note || null; }
      else if (e.type === "undo") undone.set(e.pid!, te(e)!);
    }
    for (const l of this.local) if (l.type === "undo" && l.s <= s) undone.set(l.pid!, l.s);
    for (const [pid, s0] of undone) {
      const p = props.get(pid);
      if (p) { p.status = "cofnięta"; p.decision_note = "cofnięte"; }
      for (const d of inc.values()) for (const x of d.log) if (x.data?.proposal === pid) x.retracted_at = this.at(s0);
    }
    // okno potwierdzenia czynności AI (jak na serwerze: confirm_by = wykonanie + okno z nagrania)
    const conf = this.confirmedAt();
    for (const p of props.values()) {
      if (!p.auto || p.risk !== "ops") { p.awaiting_confirm = false; continue; }
      const t0 = (Date.parse(p.at) - this.wall0) / 1000;
      const win = p.confirm_by && (p as any).rec_at ? (Date.parse(p.confirm_by) - Date.parse((p as any).rec_at)) / 1000 : 600;
      p.confirm_by = this.at(t0 + win);
      const c = conf.get(p.id);
      p.confirmed_at = c != null && c <= s ? this.at(c) : null;
      p.confirmed_by_name = p.confirmed_at ? ME : null;
      p.awaiting_confirm = p.status === "przyjęta" && !p.confirmed_at;
      p.effects = null;                   // obiekty mapy składa odtwarzacz (własne numery) — znacznik ustawia tactical()
    }
    // ewidencja PSP: nagrane zmiany + zmiany oglądającego, potem rodzaj i wielkość jak na serwerze
    const ew = new Map<number, Partial<Ewid>>();
    const ewItems = [...this.rec.events.filter((e) => e.type === "ewid" && at(e)).map((e) => ({ s: te(e)!, iid: e.iid!, b: e.data as EwidIn })),
      ...this.local.filter((l) => l.type === "ewid" && l.s <= s).map((l) => ({ s: l.s, iid: l.iid!, b: l.data as EwidIn }))].sort((a, b) => a.s - b.s);
    for (const x of ewItems) {
      const d = inc.get(x.iid);
      if (!d) continue;
      const cur = ewidLocal(d.kind, ew.get(x.iid), []);
      const params = { ...cur.params };
      for (const [k, v] of Object.entries(x.b.params || {})) { if (v == null || v === "") delete params[k]; else params[k] = v; }
      const category = x.b.category ?? cur.category;
      ew.set(x.iid, { category, subtype: x.b.subtype !== undefined ? x.b.subtype : category === cur.category ? cur.subtype : null,
        mz_types: category === "MZ" ? x.b.mz_types ?? cur.mz_types : [], af_type: category === "AF" ? x.b.af_type ?? cur.af_type : null,
        flags: x.b.flags ?? cur.flags, params });
    }
    // poszkodowani: nagrana migawka kart (ostatnia ≤ teraz) + zmiany oglądającego
    const cas = new Map<number, Casualty[]>();
    for (const e of this.rec.events) if (e.type === "cas" && at(e) && e.iid != null) cas.set(e.iid, e.data.items);
    for (const l of this.local) if (l.type === "cas" && l.s <= s && l.iid != null) cas.set(l.iid, l.data.items);
    // lista działań: nagrana migawka (podpowiedź dla rodzaju + odhaczone) + odhaczenia oglądającego
    const acts = new Map<number, Actions>();
    for (const e of this.rec.events) if (e.type === "act" && at(e) && e.iid != null) acts.set(e.iid, e.data);
    for (const l of this.local) if (l.type === "act" && l.s <= s && l.iid != null) acts.set(l.iid, l.data);
    for (const d of inc.values()) {
      if (acts.has(d.id)) d.actions = acts.get(d.id);
      const items = cas.get(d.id) || [];
      d.cas = { items, stats: casStats(items) };
      const extra = items.length ? { persons: items.length, fatalities: items.filter((x) => x.outcome === "smierc").length || undefined,
        zrm: items.filter((x) => x.outcome === "zrm" || x.outcome === "odmowa").length || undefined } : {};
      d.ewid = ewidLocal(d.kind, ew.get(d.id), d.dispatches, Object.fromEntries(Object.entries(extra).filter(([, v]) => v != null)));
      d.category = d.ewid.category; d.category_label = d.ewid.label;
      d.wym = wymLocal(d.kind, d.ewid, d.dispatches);
    }
    // Informacja ze zdarzenia: nagrana migawka (ostatnia ≤ teraz) + pola wpisane przez oglądającego
    const reps = new Map<number, Report>();
    for (const e of this.rec.events) if (e.type === "report" && at(e) && e.iid != null) reps.set(e.iid, JSON.parse(JSON.stringify(e.data)));
    for (const l of this.local) if (l.type === "report" && l.s <= s && l.iid != null && reps.has(l.iid)) {
      const r = reps.get(l.iid)!;
      if (l.data.approve) r.status = "zatwierdzona";
      for (const [k, v] of Object.entries(l.data.fields || {})) { r.values[k] = v; r.origin[k] = "ręcznie"; r.manual[k] = v; }
    }
    for (const [iid, r] of reps) {
      const d = inc.get(iid);
      if (d?.status === "zakończone" && d.closed_at) {
        if (!r.values.p10_zakonczenie) { r.values.p10_zakonczenie = d.closed_at; r.origin.p10_zakonczenie = "z osi czasu"; }
        r.errors = r.errors.filter((x) => !x.startsWith("pkt 10:"));
      }
      if (r.values.p31_kdr) r.warnings = r.warnings.filter((x) => !x.startsWith("pkt 31:"));
    }
    return { inc, near, props, busy, calls, routes, moves, tac, plans, cov, reps };
  }

  /** Kolejka w chwili `s`: zgłoszenia z nagrania, scalenia, przydziały (trasy), „załatwione”, zdjęcia z trasy, przesunięcia.
   *  Trasa zastępu: kolejne zgłoszenie rusza po zakończeniu poprzedniego; przejazd i praca skrócone CALL_SPEEDUP razy. */
  queue(s: number, props: Map<number, Proposal>, decisions: Map<number, Local>) {
    const W = this.rec.settings?.work_min || {};
    const calls = new Map<number, Call>();
    for (const e of this.rec.events) if (e.type === "call" && e.t <= s) calls.set(e.c!.id, { ...e.c!, at: this.at(e.t), status: "nowe" });
    const routes = new Map<string, Route>();
    const moves: Move[] = [];
    type Act = { s: number; o: number; f: () => void };
    const acts: Act[] = [];
    let o = 0;
    for (const [pid, d] of decisions) {
      const p = props.get(pid);
      if (!d.accept || !p || d.s > s) continue;
      const q = { ...p.params, ...(d.data || {}) };
      if (d.data?.unit_id && d.data.unit_id !== p.params.unit_id) {      // „Zmień” — inny zastęp
        const u = this.rec.cover?.flatMap((c) => c.units).find((x) => x.id === d.data.unit_id);
        Object.assign(q, { unit_name: u?.name || d.data.unit_id, unit_kind: u?.kind, equipment: undefined, start: u ? [u.lat, u.lon] : q.start });
      }
      if (p.kind === "scalenie") acts.push({ s: d.s, o: o++, f: () => {
        const c = calls.get(+q.call_id), t = calls.get(+q.into);
        if (!c || !t || c.status !== "nowe" || !OPEN_CALL.has(t.status)) return;
        c.status = "scalone"; c.duplicate_of = t.id; t.reporters += c.reporters;
      } });
      else if (p.kind === "przydzial") acts.push({ s: d.s, o: o++, f: () => {
        const cs = (q.calls as number[]).map((x) => calls.get(+x)).filter((c): c is Call => !!c && c.status === "nowe");
        if (!cs.length) return;
        let r = routes.get(q.unit_id);
        if (!r) { r = { unit_id: q.unit_id, unit_name: q.unit_name || q.unit_id, unit_kind: q.unit_kind || "OSP", equipment: q.equipment,
          start: q.start, queue: [], cur: null, free: d.s, done: [] }; routes.set(q.unit_id, r); }
        const seq0 = r.done.length + (r.cur ? 1 : 0) + r.queue.length;
        cs.forEach((c, i) => {
          c.status = "przydzielone"; c.unit_id = r!.unit_id; c.unit_name = r!.unit_name; c.route_seq = seq0 + i + 1;
          c.unit_lat = r!.start?.[0] ?? null; c.unit_lon = r!.start?.[1] ?? null;
          r!.queue.push({ cid: c.id, leg: (q.legs || [])[(q.calls as number[]).indexOf(c.id)] ?? 15, at: d.s });
        });
      } });
      else if (p.kind === "przesuniecie") acts.push({ s: d.s, o: o++, f: () => {
        const u = this.rec.cover?.flatMap((c) => c.units).find((x) => x.id === q.unit_id);
        moves.push({ id: pid, unit_id: q.unit_id, unit_name: q.unit_name || u?.name || q.unit_id, unit_kind: q.unit_kind || u?.kind || "OSP",
          to_name: q.to_name, to_lat: q.to_lat, to_lon: q.to_lon, from_lat: u?.lat ?? q.to_lat, from_lon: u?.lon ?? q.to_lon,
          kppsp_id: q.kppsp_id, mode: "exercise", at: this.at(d.s), note: `z propozycji AI #${pid}` });
      } });
    }
    const advance = (x: number) => {
      for (const r of routes.values()) {
        for (;;) {
          if (r.cur && r.cur.end <= x) {
            const c = calls.get(r.cur.cid)!;
            c.status = "załatwione"; c.done_at = this.at(r.cur.end);
            for (const y of calls.values()) if (y.duplicate_of === c.id && y.status === "scalone") { y.status = "załatwione"; y.done_at = c.done_at; }
            r.free = r.cur.end; r.done.push(r.cur); r.cur = null;
          }
          if (r.cur || !r.queue.length) break;
          const nx = r.queue[0];
          const st = Math.max(r.free, nx.at);
          if (st > x) break;
          r.queue.shift();
          const c = calls.get(nx.cid)!;
          const onscene = st + (nx.leg * 60) / CALL_SPEEDUP;
          r.cur = { ...nx, start: st, onscene, end: onscene + ((W[c.category] ?? 40) * 60) / CALL_SPEEDUP };
          c.status = "w realizacji"; c.incident_id = CALL_INC + c.id;
          for (const y of calls.values()) if (y.duplicate_of === c.id) y.incident_id = c.incident_id;
        }
      }
    };
    for (const l of this.local) {
      if (l.s > s) continue;
      if (l.type === "call_status") acts.push({ s: l.s, o: o++, f: () => {
        const c = calls.get(l.cid!);
        if (c && ((l.status === "odrzucone" && c.status === "nowe") || (l.status === "nowe" && c.status === "odrzucone"))) c.status = l.status!;
      } });
      else if (l.type === "call_unassign") acts.push({ s: l.s, o: o++, f: () => {
        const c = calls.get(l.cid!);
        if (!c || c.status !== "przydzielone") return;
        const r = routes.get(c.unit_id!);
        if (r) r.queue = r.queue.filter((x) => x.cid !== c.id);
        c.status = "nowe"; c.unit_id = null; c.unit_name = null; c.route_seq = null; c.unit_lat = null; c.unit_lon = null;
      } });
      else if (l.type === "call_done") acts.push({ s: l.s, o: o++, f: () => {
        const c = calls.get(l.cid!);
        const r = c?.unit_id ? routes.get(c.unit_id) : undefined;
        if (r?.cur?.cid === c!.id) { r.cur.end = Math.min(r.cur.end, l.s); r.cur.onscene = Math.min(r.cur.onscene, l.s); }
      } });
      else if (l.type === "move_end") acts.push({ s: l.s, o: o++, f: () => {
        const i = moves.findIndex((m) => m.id === l.mid);
        if (i >= 0) moves.splice(i, 1);
      } });
    }
    acts.sort((a, b) => a.s - b.s || a.o - b.o);
    for (const a of acts) { advance(a.s); a.f(); advance(a.s); }
    advance(s);
    return { calls, routes, moves };
  }

  /** Zdarzenie z kolejki (jak calls.start_next na serwerze): zgłoszenie → zdarzenie z zadysponowanym zastępem trasy. */
  callIncident(c: Call, r: Route, x: { start: number; onscene: number; end: number; leg: number }, s: number): Detail {
    const kind = this.rec.settings?.incident_kind?.[c.category] || "wichura";
    const label = c.category_label.replace(/^./, (y) => y.toUpperCase());
    const ended = x.end <= s, there = x.onscene <= s;
    const st = ended ? "zakończony" : there ? "na miejscu" : "w drodze";
    let n = 0;
    const lg = (at: number, kind2: string, text: string, who = this.rec.user_name): LogEntry => ({ id: (CALL_INC + c.id) * 100 + n++, at: this.at(at),
      author_kind: "human", author_name: who, kind: kind2, kind_label: LOG_LABEL[kind2] || kind2, text });
    const log = [lg(x.start, "zgloszenie", c.text),
      lg(x.start, "dysponowanie", `Zadysponowano: ${r.unit_name} (dojazd ok. ${Math.round(x.leg)} min). zgłoszenie #${c.id} z kolejki`)];
    if (there) log.push(lg(x.onscene, "status", `${r.unit_name}: na miejscu`));
    if (ended) log.push(lg(x.end, "status", "Status: w toku → zakończone (zgłoszenie załatwione)"));
    return { id: CALL_INC + c.id, kind, kind_label: KINDS[kind] || kind, title: `${label} — ${c.address || c.gmina || "zgłoszenie"} (zgł. #${c.id})`,
      lat: c.lat, lon: c.lon, h3: undefined, address: c.address ?? null, area_id: c.area_id, kppsp_id: c.kppsp_id ?? null, priority: c.priority,
      priority_label: PRIORITY[c.priority] || "", status: ended ? "zakończone" : "w toku", mode: "exercise", created_at: this.at(x.start),
      updated_at: this.at(ended ? x.end : there ? x.onscene : x.start), closed_at: ended ? this.at(x.end) : null, log,
      dispatches: [{ id: (CALL_INC + c.id) * 10, unit_id: r.unit_id, unit_name: r.unit_name, unit_kind: r.unit_kind, status: st,
        minutes: Math.round(x.leg), dispatched_at: this.at(x.start), enroute_at: this.at(x.start), onscene_at: there ? this.at(x.onscene) : null,
        done_at: ended ? this.at(x.end) : null, equipment: r.equipment, note: `zgłoszenie #${c.id} z kolejki` }] } as Detail;
  }

  /** Pokrycie komend jak forces_live.Cover: najkrótszy dojazd wolnego zastępu; przed akcją vs teraz (zajęte, przesunięte). */
  coverage(busy: Set<string>, moves: Move[]): Coverage[] {
    const lim = this.rec.settings?.cover_min ?? 15;
    const out: Coverage[] = [];
    for (const k of this.rec.cover || []) {
      const mv = moves.filter((m) => k.units.some((u) => u.id === m.unit_id));
      if (!k.units.some((u) => busy.has(u.id) && u.kppsp_id === k.kppsp_id) && !moves.some((m) => m.kppsp_id === k.kppsp_id)) continue;
      const rows = k.T.map((row, i) => { const m = mv.find((x) => x.unit_id === k.units[i].id); return (m && k.moves[String(m.id)]) || row; });
      const best = (T: number[][], use: (i: number) => boolean) => k.cells.map((_, j) => {
        let b = Infinity; T.forEach((row, i) => { if (use(i) && row[j] < b) b = row[j]; }); return b; });
      const base = best(k.T, (i) => k.units[i].ready || busy.has(k.units[i].id));
      const now = best(rows, (i) => k.units[i].ready && !busy.has(k.units[i].id));
      let pop = 0, pb = 0, pn = 0, pl = 0;
      const cells = k.cells.map((c, j) => {
        const okb = base[j] <= lim, okn = now[j] <= lim, lost = okb && !okn;
        pop += c.pop; if (okb) pb += c.pop; if (okn) pn += c.pop; if (lost) pl += c.pop;
        return { h3: c.h3, pop: c.pop, base: isFinite(base[j]) ? base[j] : null, now: isFinite(now[j]) ? now[j] : null,
          state: (lost ? "luka" : okn ? "ok" : "poza") as "ok" | "luka" | "poza" };
      });
      out.push({ kppsp_id: k.kppsp_id, name: k.name, mode: "exercise", pop, pop_base: pb, pop_now: pn, pop_lost: pl, threshold_min: lim,
        busy: k.units.filter((u) => busy.has(u.id) && u.kppsp_id === k.kppsp_id).length, cells });
    }
    return out;
  }

  last: ReturnType<Player["fold"]> | null = null;
  state() { this.last = this.fold(); return this.last; }
  /** Poziom agenta przy zdarzeniu w chwili `x`: ustawienie zdarzenia, potem obszaru (KP/KW), potem nagrany (auto). */
  levelAt(iid: number, agent: string, x: number): SwarmLevel {
    let inc: SwarmLevel | null = null, area: SwarmLevel | null = null, recArea: SwarmLevel | null = null;
    for (const e of this.rec.events) {     // poziom ustawiony w nagraniu dla komendy / województwa (wszystkie zdarzenia ćwiczenia)
      if (e.type !== "level" || e.t > x || (e.agent !== agent && e.agent !== "*")) continue;
      recArea = e.level === "inherit" ? null : (e.level as SwarmLevel);
    }
    for (const l of this.local) {
      if (l.type !== "level" || l.s > x || (l.agent !== agent && l.agent !== "*")) continue;
      const v = l.level === "inherit" ? null : (l.level as SwarmLevel);
      if (l.iid === iid) inc = v; else if (l.iid == null) area = v;
    }
    return inc ?? area ?? recArea ?? (this.rec.autonomy as SwarmLevel) ?? "auto";
  }
  /** Chwila cofnięcia czynności AI (nagranie + oglądający). */
  undoneAt(te: (e: RecEv) => number | null): Map<number, number> {
    const m = new Map<number, number>();
    for (const e of this.rec.events) if (e.type === "undo") { const x = te(e); if (x != null) m.set(e.pid!, x); }
    for (const l of this.local) if (l.type === "undo") m.set(l.pid!, l.s);
    return m;
  }
  confirmedAt(): Map<number, number> {
    const m = new Map<number, number>();
    for (const e of this.rec.events) if (e.type === "confirm") m.set(e.pid!, e.t);
    for (const l of this.local) if (l.type === "confirm") m.set(l.pid!, l.s);
    return m;
  }

  push(l: Omit<Local, "s">) { this.local.push({ ...l, s: this.now() + 0.001 * ++this.seq } as Local); }

  /** Czasy planu terenowego z nagrania (policzono, ogień, termin decyzji) → zegar ćwiczenia oglądającego. */
  rebase(t: Tactical, s: number): Tactical {
    const p = t.terrain;
    if (!p?.computed_at) return t;
    const d = new Date(this.at(s)).getTime() - new Date(p.computed_at).getTime();
    const sh = (iso?: string | null) => (iso ? new Date(new Date(iso).getTime() + d).toISOString() : iso);
    return { ...t, terrain: { ...p, computed_at: sh(p.computed_at)!,
      triggers: (p.triggers || []).map((x) => ({ ...x, fire_at: sh(x.fire_at)!, latest: sh(x.latest)! })) } };
  }

  /** Obraz taktyczny z nagrania + rysunek oglądającego (bez analizy stref — tę liczy serwer). */
  tactical(t: Tactical, iid: number): Tactical {
    const s = this.now();
    const del = new Set(this.local.filter((l) => l.type === "feat_del" && l.iid === iid && l.s <= s).map((l) => l.fid));
    const add = this.local.filter((l) => l.type === "feat_add" && l.iid === iid && l.s <= s).map((l) => l.feat!);
    // przyjęte propozycje planu terenowego (SD / PPS / zbiórka + drogi ewakuacji / trasa) → obiekty na mapie
    const recProps = new Map(this.rec.events.filter((e) => e.type === "proposal").map((e) => [e.p.id, e.p]));
    // czynności AI z nagrania (SD / PPS / trasy / strefa wstępna): obiekty z parametrów, do cofnięcia; niepotwierdzone — znacznik
    const F = this.fold(s);
    for (const p of F.props.values()) {
      if (p.incident_id !== iid || !p.auto || p.risk !== "ops" || p.status !== "przyjęta") continue;
      const fs = p.kind === "strefa_wstepna" ? zoneFeatures(p, p.at) : TERRAIN_KINDS.has(p.kind) ? terrainFeatures(p, p.params, p.at) : [];
      for (const f of fs) add.push(p.awaiting_confirm ? { ...f, author: "AI", ai_pending: p.id } : { ...f, author: "AI" });
    }
    for (const l of this.local) {
      if (l.type !== "decide" || !l.accept || l.s > s) continue;
      const p = recProps.get(l.pid!);
      if (p && p.incident_id === iid && TERRAIN_KINDS.has(p.kind)) add.push(...terrainFeatures(p, { ...p.params, ...(l.data || {}) }, this.at(l.s)));
      if (p && p.incident_id === iid && p.kind === "strefa_wstepna") add.push(...zoneFeatures(p, this.at(l.s)));
      if (p && p.incident_id === iid && p.kind === "punkt_wody") {      // punkt czerpania + linia przetłaczania / dowozu
        const prm = { ...p.params, ...(l.data || {}) };
        const k = Math.max(1, Math.min((prm.options || []).length, +prm.option || 1));
        const o = (prm.options || [])[k - 1];
        if (o) {
          add.push({ id: 960000 + p.id * 10, kind: "woda", kind_label: FEAT_LABEL.woda, label: `${o.kind} (wariant ${k})`,
            geom: { type: "Point", coordinates: [o.lon, o.lat] }, at: this.at(l.s), author: ME });
          if (o.geometry?.coordinates?.length >= 2) add.push({ id: 960001 + p.id * 10, kind: "przetlaczanie", kind_label: "linia przetłaczania / dowozu wody",
            label: o.supply?.mode, geom: o.geometry, at: this.at(l.s), author: ME });
        }
      }
      if (p && p.incident_id === iid && p.kind === "korekta_miejsca") {  // przeniesienie SD / PPS poza zagrożenie
        const prm = p.params;
        del.add(prm.feature_id);
        add.push({ id: 970000 + p.id, kind: prm.kind, kind_label: FEAT_LABEL[prm.kind] || prm.kind,
          label: `${prm.kind === "sd" ? "Stanowisko dowodzenia" : "PPS"} (przeniesione)`, geom: { type: "Point", coordinates: [prm.to.lon, prm.to.lat] },
          at: this.at(l.s), author: ME });
      }
    }
    return JSON.parse(JSON.stringify({ ...t, features: [...t.features, ...add].filter((f) => !del.has(f.id)) }));
  }

  /** Tablica „kto gdzie” ze stanu ćwiczenia (jak forces_live.board). */
  board(): Board {
    const s = this.state();
    const now = this.wall0 + this.now() * 1000;
    const min = (iso?: string | null) => (iso ? Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000)) : null);
    const rot = this.rec.settings?.rotate_min ?? 240;
    const units = [...s.inc.values()].filter((d) => d.status !== "zakończone").flatMap((d) => d.dispatches.filter((x) => x.status !== "zakończony")
      .map((x) => { const on = min(x.onscene_at);
        return { unit_id: x.unit_id, unit_name: x.unit_name, unit_kind: x.unit_kind, status: x.status, incident_id: d.id, title: d.title,
          inc_kind: d.kind, kppsp_id: d.kppsp_id ?? null, lat: d.lat, lon: d.lon, dispatched_at: x.dispatched_at, onscene_at: x.onscene_at ?? null,
          since_dispatch: min(x.dispatched_at) ?? 0, on_scene: on, rotate: on != null && on >= rot }; }));
    const routes = [...s.routes.values()].filter((r) => r.cur || r.queue.length)
      .map((r) => ({ unit_id: r.unit_id, unit_name: r.unit_name, unit_kind: r.unit_kind, n: r.queue.length + (r.cur ? 1 : 0), active: r.cur ? 1 : 0 }));
    return { units, routes, moves: s.moves, rotate_min: rot, counts: { in_action: units.length,
      on_scene: units.filter((u) => u.status === "na miejscu").length, rotate: units.filter((u) => u.rotate).length, routes: routes.length,
      moves: s.moves.length } };
  }

  source(): LiveSource {
    const st = () => this.state();
    const det = (id: number) => { const d = st().inc.get(id); if (!d) throw new Error(`Nie ma zdarzenia #${id}`); return JSON.parse(JSON.stringify(d)) as Detail; };
    const list = (): Incident[] => [...st().inc.values()].map((d) => ({ ...d, units_active: d.dispatches.filter((x) => x.status !== "zakończony").length,
      last_log_at: d.log.length ? d.log[d.log.length - 1].at : null } as Incident))
      .sort((a, b) => +(a.status === "zakończone") - +(b.status === "zakończone") || a.priority - b.priority || b.id - a.id);
    const P = this;
    const ai: AiSource = {
      meta: async () => ({ provider: "player", configured: "player", model: null, daily_limit: 0, used_today: 0, over_limit: false,
        note: "Ćwiczenie — przebieg nagrany, odpowiedzi asystenta z zapisu." }),
      proposals: async (iid) => [...st().props.values()].filter((p) => !iid || p.incident_id === iid).sort((a, b) => b.id - a.id),
      decide: async (id, b) => {
        const p = st().props.get(id);
        if (!p) throw new Error("Nie ma propozycji");
        if (p.status !== "oczekuje") throw new Error(`Propozycja jest już ${p.status}${p.decision_note ? ` (${p.decision_note})` : ""}`);
        P.push({ type: "decide", pid: id, accept: b.accept, note: b.note, data: b.unit_id ? { unit_id: b.unit_id } : b.text ? { text: b.text }
          : b.option ? { option: b.option } : b.selected ? { selected: b.selected } : undefined });
        return st().props.get(id)!;
      },
      decideBatch: async (ids, accept, note) => {
        const done: Proposal[] = [], skipped: { id: number; why: string }[] = [];
        for (const id of ids) {
          try { done.push(await ai.decide(id, { accept, note })); } catch (e: any) { skipped.push({ id, why: e?.message || String(e) }); }
        }
        return { done, skipped };
      },
      chat: async (b, on) => {
        const q = b.text.trim().toLowerCase();
        const key = Object.keys(P.rec.chats).find((k) => k.toLowerCase() === q);
        const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
        on({ type: "start", conversation_id: 0 });
        if (!key) {
          await sleep(250);
          on({ type: "notice", text: "W ćwiczeniu asystent odpowiada na podpowiadane pytania (odpowiedzi z zapisu przebiegu)." });
          on({ type: "text", text: "Wybierz jedno z pytań pod polem. Na serwerze z kontami asystent odpowiada na dowolne pytania, korzystając z narzędzi (dane obszaru, dojazdy, infrastruktura, zdarzenia)." });
          on({ type: "done", provider: "player" });
          return;
        }
        const s = P.now();
        const all = P.rec.chats[key];
        const r = [...all].reverse().find((x) => x.t <= s) || all[0];
        for (const e of r.events) {
          if (e.type === "done") continue;
          if (e.type === "text") { await sleep(28); }
          else if (e.type === "tool") await sleep(220);
          on(e);
        }
        on({ type: "done", provider: "player" });
      },
      draft: async (iid) => ({ text: draftText(det(iid)), provider: "player" }),
      suggestions: (iid) => {
        const have = st().inc;
        const qs = P.rec.questions.filter((x) => (iid ? x.incident === iid : x.incident == null) && (x.incident == null || have.has(x.incident)));
        return qs.length ? qs.map((x) => x.q) : P.rec.questions.filter((x) => x.incident == null).map((x) => x.q);
      },
    };
    const LEVELS: Record<SwarmLevel, string> = { auto: "auto: czynności odwracalne z „Cofnij”", auto_low: "auto: tylko wpisy",
      propose: "tylko propozycje", off: "wyłączony" };
    const swarm: SwarmSource = {
      incident: async (iid) => {
        const now = P.now();
        const S = st();
        let snap: any = null;
        for (const e of P.rec.events) if (e.type === "swarm" && e.iid === iid && e.t <= now) snap = e.snap;
        const mine = [...S.props.values()].filter((p) => p.incident_id === iid || (p.incident_id == null && (p.params?.incidents || []).includes(iid)))
          .sort((a, b) => b.id - a.id);
        const base: SwarmAgent[] = snap?.agents || P.rec.agents || [];
        const agents = base.map((a) => {
          const level = P.levelAt(iid, a.id, now);
          const ps = mine.filter((p) => p.agent === a.id);
          return { ...a, level, level_label: LEVELS[level], pending: ps.filter((p) => p.status === "oczekuje").length, total: ps.length,
            auto: ps.filter((p) => p.auto).length, last_tick: snap ? P.at(Math.min(now, snap.t ?? now)) : null };
        });
        return { incident_id: iid, agents, facts: snap?.facts || [], levels: LEVELS,
          note: (P.rec.autonomy === "auto_low"
            ? "Ćwiczenie nagrane na poziomie „auto wpisy”: AI sam wykonuje wpisy i przypomnienia, siły i strefy proponuje. "
            : "Ćwiczenie: przebieg roju nagrany. Czynności odwracalne (siły, strefa wstępna, SD/PPS, trasy) AI wykonało samo — każda "
              + "„AI — do potwierdzenia” z „Cofnij”; ewakuacja ludności, komunikaty i zakończenie czekają na człowieka. ")
            + "Zmiana poziomu działa od tej chwili ćwiczenia.",
          feed: mine.map((p) => ({ id: p.id, at: p.at, agent: p.agent ?? null, agent_name: p.agent_name ?? null, kind: p.kind, kind_label: p.kind_label,
            title: p.title, status: p.status, auto: !!p.auto, critique: p.critique ?? null, incident_id: p.incident_id })) } as SwarmStatus;
      },
      setLevel: async (agent, level, iid) => { P.push({ type: "level", iid, agent, level }); },
      setAreaLevel: async (agent, level, areaId) => { P.push({ type: "level", agent, level, area: areaId }); },
      undo: async (pid) => {
        const p = st().props.get(pid);
        if (!p?.auto || p.status !== "przyjęta") throw new Error("Cofnąć można tylko czynność wykonaną automatycznie");
        P.push({ type: "undo", pid });
      },
      confirm: async (pid) => {
        const p = st().props.get(pid);
        if (!p?.auto || p.status !== "przyjęta") throw new Error("Potwierdzić można tylko czynność wykonaną automatycznie");
        if (p.awaiting_confirm) P.push({ type: "confirm", pid });
      },
      confirmAll: async (iid) => {
        for (const p of st().props.values()) if (p.incident_id === iid && p.awaiting_confirm) P.push({ type: "confirm", pid: p.id });
      },
    };
    return {
      kind: "player", ai, swarm,
      list: async () => list(),
      detail: async (id) => det(id),
      create: async (b) => {
        const id = 100 + P.local.filter((l) => l.type === "create").length + 1;
        P.push({ type: "create", text: b.note || "Zgłoszenie (ćwiczenie)", inc: { id, kind: b.kind, kind_label: KINDS[b.kind] || b.kind,
          title: `${(KINDS[b.kind] || b.kind).replace(/^./, (c) => c.toUpperCase())} — punkt na mapie`, lat: b.lat, lon: b.lon, address: b.address || null,
          area_id: null, priority: b.priority ?? 2, priority_label: PRIORITY[b.priority ?? 2], status: "zgłoszone", mode: "exercise" } });
        return det(id);
      },
      log: async (id, text, kind = "meldunek") => { det(id); P.push({ type: "log", iid: id, text, kind }); return det(id); },
      status: async (id, status) => {
        det(id);
        if (id >= CALL_INC) {             // zdarzenie z kolejki: zakończenie = zgłoszenie załatwione, zastęp rusza dalej
          if (status !== "zakończone") throw new Error("W ćwiczeniu zdarzenie z kolejki można tylko zakończyć (zgłoszenie załatwione)");
          P.push({ type: "call_done", cid: id - CALL_INC });
        } else P.push({ type: "status", iid: id, status });
        return det(id);
      },
      dispatch: async (id, unitId, note) => {
        const s = st();
        const u = s.near.get(id)?.find((x) => x.id === unitId);
        if (!u) throw new Error("Jednostka spoza listy ćwiczenia");
        if (s.busy.has(unitId)) throw new Error(`${u.name} jest już w akcji`);
        P.push({ type: "dispatch", iid: id, unit: { unit_id: u.id, unit_name: u.name, unit_kind: u.kind, minutes: u.minutes, equipment: u.equipment }, note });
        return det(id);
      },
      stage: async (id, unitId, stage) => {
        const d = det(id);
        if (id >= CALL_INC) throw new Error("W ćwiczeniu etapy zastępu z kolejki biegną same (przejazd i praca skrócone)");
        const x = d.dispatches.find((y) => y.unit_id === unitId);
        if (!x) throw new Error("Jednostka nie jest zadysponowana");
        P.push({ type: "stage", iid: id, unit: { unit_id: unitId, unit_name: x.unit_name }, stage });
        return det(id);
      },
      ewid: async (id, b) => {
        const d = det(id);
        if ((b.category ?? d.ewid?.category) === "AF" && !(b.af_type ?? d.ewid?.af_type)) throw new Error("Alarm fałszywy wymaga podtypu");
        if (Object.values(b.params || {}).some((v) => typeof v === "number" && v < 0)) throw new Error("Wartość ujemna");
        P.push({ type: "ewid", iid: id, data: b });
        const after = det(id);
        P.push({ type: "log", iid: id, kind: "uwaga",
          text: `Ewidencja: ${after.ewid?.label || ""}${after.ewid?.size ? ` → ${after.ewid.size.class} (${after.ewid.size.why})` : ""}` });
        return det(id);
      },
      casualty: async (id, b, cid) => {
        const d = det(id);
        if (d.status === "zakończone") throw new Error("Zdarzenie jest zakończone");
        if (Object.keys(b).some((k) => !["color", "person", "child", "age", "sex", "mdr", "mdr_ff", "evacuated", "outcome", "note", "start"].includes(k)))
          throw new Error("Bez danych osobowych — tylko pola karty poszkodowanego");
        const items = [...(d.cas?.items || [])];
        let c;
        if (cid) { const i = items.findIndex((x) => x.id === cid); if (i < 0) throw new Error("Nie ma takiej karty"); c = items[i] = casApply(items[i], b, cid, items[i].code); }
        else { c = casApply(null, b, 900000 + items.length + 1, `P${items.length + 1}`); items.push(c); }
        P.push({ type: "cas", iid: id, data: { items } });
        P.push({ type: "log", iid: id, kind: "uwaga", text: `Poszkodowany ${c.code}${c.color ? `, ${c.color}` : ""}${c.outcome !== "na_miejscu" ? `, ${c.outcome === "smierc" ? "ofiara śmiertelna" : "przekazany ZRM"}` : ""}` });
        return det(id);
      },
      action: async (id, code, on) => {
        const d = det(id);
        if (d.status === "zakończone") throw new Error("Zdarzenie jest zakończone");
        if (!d.actions) throw new Error("Brak listy działań dla tego zdarzenia w ćwiczeniu");
        if (!PSP.dzialania[code]) throw new Error("nieznany kod działania (pkt 16)");
        const has = d.actions.done.some((x) => x.code === code);
        if (has === on) return d;
        const done = on ? [...d.actions.done, { code, at: P.at(P.now()), author: ME }] : d.actions.done.filter((x) => x.code !== code);
        P.push({ type: "act", iid: id, data: { ...d.actions, done } });
        P.push({ type: "log", iid: id, kind: "uwaga", text: `Działanie (pkt 16) ${code}. ${PSP.dzialania[code]}${on ? "" : " — cofnięto"}` });
        return det(id);
      },
      ...(P.rec.events.some((e) => e.type === "report") ? { report: {
        get: async (id: number) => {
          const r = st().reps.get(id);
          if (!r) throw new Error("Szkic Informacji ze zdarzenia powstaje w tym ćwiczeniu pod koniec działań (ok. 15. minuty) — wróć później.");
          return r;
        },
        save: async (id: number, fields: Record<string, any>) => {
          if (!st().reps.has(id)) throw new Error("Brak szkicu IzZ w tej chwili ćwiczenia");
          P.push({ type: "report", iid: id, data: { fields } });
          return st().reps.get(id)!;
        },
        approve: async (id: number) => {
          const r = st().reps.get(id);
          if (!r) throw new Error("Brak szkicu IzZ w tej chwili ćwiczenia");
          if (r.errors.length) throw new Error(`Nie można zatwierdzić: ${r.errors.join("; ")}`);
          P.push({ type: "report", iid: id, data: { approve: true } });
          return st().reps.get(id)!;
        },
      } } : {}),
      nearest: async (id, o = {}) => {
        const s = st();
        return (s.near.get(id) || []).filter((u) => !s.busy.has(u.id) && (!o.equipment || (u.equipment || {})[o.equipment]))
          .slice(0, o.limit ?? 8);
      },
      ...(P.rec.events.some((e) => e.type === "call") ? { calls: {
        list: async () => [...st().calls.values()].sort((a, b) => b.id - a.id),
        status: async (id: number, status: string) => {
          const c = st().calls.get(id);
          if (!c) throw new Error(`Nie ma zgłoszenia #${id}`);
          P.push({ type: "call_status", cid: id, status });
          return st().calls.get(id)!;
        },
        done: async (id: number) => {
          const c = st().calls.get(id);
          if (c?.status !== "w realizacji") throw new Error(`Zgłoszenie #${id} nie jest w realizacji`);
          P.push({ type: "call_done", cid: id });
          return st().calls.get(id)!;
        },
        unassign: async (id: number) => {
          const c = st().calls.get(id);
          if (c?.status !== "przydzielone") throw new Error("Zdjąć z trasy można tylko zgłoszenie przydzielone (jeszcze nie w realizacji)");
          P.push({ type: "call_unassign", cid: id });
          return st().calls.get(id)!;
        },
        plan: async () => {           // planer działa na serwerze; w ćwiczeniu — propozycje z nagrania (zaplanowane w tej chwili scenariusza)
          const s = st();
          const pend = [...s.props.values()].filter((p) => p.status === "oczekuje" && p.kind === "przydzial");
          const covered = new Set(pend.flatMap((p) => p.params.calls as number[]));
          for (const p of s.props.values()) if (p.status === "oczekuje" && p.kind === "scalenie") covered.add(p.params.call_id);
          return { proposals: pend, unassigned: [...s.calls.values()].filter((c) => c.status === "nowe" && !covered.has(c.id)).length };
        },
        summary: async (): Promise<CallSummary> => {
          const cs = [...st().calls.values()];
          const by_status: Record<string, number> = { "nowe": 0, "przydzielone": 0, "w realizacji": 0, "załatwione": 0, "scalone": 0, "odrzucone": 0 };
          const by_category: Record<string, number> = {};
          for (const c of cs) {
            by_status[c.status] = (by_status[c.status] || 0) + 1;
            if (c.status !== "scalone" && c.status !== "odrzucone") by_category[c.category_label] = (by_category[c.category_label] || 0) + 1;
          }
          return { by_status, by_category, open: cs.filter((c) => OPEN_CALL.has(c.status)).length, model: [] };
        },
      } } : {}),
      tactical: {
        get: async (iid: number) => {
          const s = st();
          const t = s.tac.get(iid);
          if (!t) throw new Error("");          // brak obrazu taktycznego w nagraniu (np. zdarzenie z kolejki) — sekcja się nie pokazuje
          return P.tactical(t, iid);
        },
        addFeature: async (iid: number, b: { kind: string; geom: any; label?: string }) => {
          if (!st().tac.has(iid)) throw new Error("Brak mapy taktycznej dla tego zdarzenia w ćwiczeniu");
          P.push({ type: "feat_add", iid, feat: { id: 900000 + P.seq, kind: b.kind, kind_label: FEAT_LABEL[b.kind] || b.kind, label: b.label ?? null,
            geom: b.geom, at: P.at(P.now()), author: ME } });
          return P.tactical(st().tac.get(iid)!, iid);
        },
        removeFeature: async (iid: number, fid: number) => {
          P.push({ type: "feat_del", iid, fid });
          return P.tactical(st().tac.get(iid)!, iid);
        },
        plan: async (iid: number) => {
          const p = st().plans.get(iid);
          if (!p) throw new Error("Plan działań dla tego zdarzenia pojawi się po pierwszym obrazie taktycznym w nagraniu ćwiczenia");
          return p;
        },
      },
      forces: {
        board: async () => P.board(),
        coverage: async () => st().cov,
        endMove: async (mid: number) => {
          if (!st().moves.some((m) => m.id === mid)) throw new Error(`Nie ma aktywnego przesunięcia #${mid}`);
          P.push({ type: "move_end", mid });
          return { id: mid, ended: true };
        },
      },
    };
  }
}

/** Szkic meldunku ze stanu ćwiczenia (ta sama treść co szablon serwera, bez modelu). */
function draftText(d: Detail) {
  const hm = (s?: string | null) => (s ? new Date(s).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" }) : "—");
  const L = [`MELDUNEK — zdarzenie #${d.id} (ĆWICZENIE)`, `${d.kind_label.replace(/^./, (c) => c.toUpperCase())}: ${d.title}${d.address ? `, ${d.address}` : ""}`,
    `Zgłoszenie: ${hm(d.created_at)}. Stan: ${d.status}.`];
  if (d.dispatches.length) L.push("Siły: " + d.dispatches.map((x) => `${x.unit_name} (${x.status}${x.onscene_at ? `, na miejscu ${hm(x.onscene_at)}` : ""})`).join("; ") + ".");
  const reps = d.log.filter((l) => (l.kind === "meldunek" || l.kind === "zgloszenie") && l.author_kind === "human");
  if (reps.length) { L.push("Przebieg:"); reps.slice(-6).forEach((l) => L.push(`– ${hm(l.at)} ${l.text}`)); }
  L.push("(szkic przygotowany automatycznie — sprawdź przed wysłaniem)");
  return L.join("\n");
}

export async function exerciseIndex(): Promise<{ id: string; title: string; description: string; duration_s: number }[]> {
  try { const r = await fetch("/data/live/index.json"); return r.ok ? await r.json() : []; } catch { return []; }
}

const mmss = (s: number) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** Ćwiczenie w toku: podmienia źródło danych dziennika akcji i pokazuje pasek sterowania (czas, prędkość, pauza, koniec). */
export function ExerciseRunner() {
  const live = useLive();
  const { go } = useApp();
  const [p, setP] = useState<Player | null>(null);
  const [, setTick] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const sig = useRef("");
  const id = live.exercise;
  useEffect(() => {
    if (!id) { setP(null); live.setSource(null); return; }
    let ok = true;
    fetch(`/data/live/${id}.json`).then((r) => { if (!r.ok) throw new Error(`brak nagrania ćwiczenia (${r.status})`); return r.json(); })
      .then((rec: Recording) => {
        if (!ok) return;
        const pl = new Player(rec);
        setP(pl); setClock(() => pl.wall0 + pl.now() * 1000); live.setSource(pl.source());
        go("mapa", { area: rec.area_id, params: { panel: "live" } });
      }).catch((e) => { setErr(String(e.message || e)); live.stopExercise(); });
    return () => { ok = false; };
  }, [id]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!p) return;
    const h = setInterval(() => {
      const s = p.state();
      const n = [...s.inc.values()].reduce((a, d) => a + d.log.length + d.dispatches.map((x) => x.status).join().length, 0);
      const k = `${s.inc.size}:${n}:${[...s.props.values()].map((x) => x.status[0]).join("")}:${[...s.calls.values()].map((c) => c.status[0]).join("")}`
        + `:${s.moves.length}:${s.tac.size}:${p.local.length}`;
      if (k !== sig.current) { sig.current = k; live.bump(); }
      setTick((t) => t + 1);
    }, 500);
    return () => clearInterval(h);
  }, [p]);   // eslint-disable-line react-hooks/exhaustive-deps
  const latest = useMemo(() => {
    if (!p?.last) return null;
    const all = [...p.last.inc.values()].flatMap((d) => d.log.map((l) => ({ ...l, iid: d.id })));
    return all.sort((a, b) => b.at.localeCompare(a.at))[0] || null;
  }, [p?.last]);
  if (err && !id) return <div className="exercise-bar err-bar" role="alert">{err} <button className="link" onClick={() => setErr(null)}>zamknij</button></div>;
  if (!p || !id) return null;
  const s = p.now();
  const pend = p.last ? [...p.last.props.values()].filter((x) => x.status === "oczekuje").length : 0;
  return (
    <div className="exercise-bar" role="region" aria-label="Ćwiczenie na żywo">
      <span className="xb-tag">ĆWICZENIE NA ŻYWO</span>
      <span className="xb-title"><b>{p.rec.title}</b><span className="muted small"> · przebieg nagrany, odpowiedzi asystenta z zapisu{p.rec.events.some((e) => e.type === "call")
        ? ` · praca zastępów z kolejki skrócona ${CALL_SPEEDUP}×` : ""}</span></span>
      <span className="xb-time" title="Czas ćwiczenia / długość scenariusza">{mmss(s)} / {mmss(p.rec.duration_s)}</span>
      <span className="seg xb-speed" role="group" aria-label="Prędkość">
        {[1, 4, 8].map((x) => <button key={x} className={p.speed === x ? "on" : ""} aria-pressed={p.speed === x} onClick={() => { p.setSpeed(x); setTick((t) => t + 1); }}>×{x}</button>)}
      </span>
      <button className="btn small" onClick={() => { p.toggle(); setTick((t) => t + 1); }}>{p.running ? "Pauza" : "Wznów"}</button>
      {pend > 0 && <button className="btn small primary" onClick={() => live.openAi(null)}><span className="ai-tag">AI</span> decyzje: {pend}</button>}
      <button className="btn small" onClick={() => live.stopExercise()}>Zakończ</button>
      {s >= p.rec.duration_s ? <span className="xb-last xb-end small">Koniec scenariusza — możesz dalej decydować albo zakończyć.</span>
        : latest && <span className="xb-last small" title={latest.text}>#{latest.iid} {latest.author_kind === "ai" ? "AI: " : ""}{latest.text}</span>}
    </div>);
}

/** Przycisk startu ćwiczenia (demo). */
export function ExerciseStart({ className, label, all }: { className?: string; label?: string; all?: boolean }) {
  const live = useLive();
  const [idx, setIdx] = useState<{ id: string; title: string }[] | null>(null);
  useEffect(() => { exerciseIndex().then(setIdx); }, []);
  if (!idx?.length || live.player) return null;
  if (all && idx.length > 1) return (
    <span className="ex-starts">{idx.map((x, i) => <button key={x.id} className={className || `btn small${i ? "" : " primary"}`}
      onClick={() => live.startExercise(x.id)} title={x.title}>▶ {x.title.split(" — ")[0]}</button>)}</span>);
  return <button className={className || "btn primary small"} onClick={() => live.startExercise(idx[0].id)}
    title={idx[0].title}>{label || "▶ Ćwiczenie na żywo z asystentem AI"}</button>;
}
