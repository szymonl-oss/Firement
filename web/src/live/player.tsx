import React, { useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../context";
import { KINDS, PRIORITY, setClock, useLive, type AiEvent, type AiSource, type Detail, type Dispatch, type Incident, type LiveSource,
  type LogEntry, type NearUnit, type Proposal } from "./store";

/** Ćwiczenie na żywo w demo (bez serwera): odtwarzacz nagranego przebiegu (`python -m pozoga.live_record`).
 *  Stan składany od nowa z nagranych zdarzeń do bieżącej chwili ćwiczenia + działania oglądającego. Zdarzenia zależne
 *  od decyzji (`requires`) startują dopiero po przyjęciu propozycji, `unless` — gdy jej nie przyjęto. Skutki przyjęcia
 *  (dysponowanie, etap, status, wpis) odtwarzacz składa z parametrów propozycji — decyzje naprawdę zmieniają przebieg. */

type RecEv = { t: number; type: "create" | "log" | "stage" | "status" | "proposal"; iid?: number; requires?: number; dt?: number;
  unless?: number; incident?: any; nearest?: NearUnit[]; entry?: any; unit_id?: string; stage?: string; status?: string;
  dispatch?: any; p?: any };
export type Recording = { id: string; title: string; description: string; area_id?: string; duration_s: number; recorded_at: string;
  provider: string; user_name: string; events: RecEv[]; chats: Record<string, { t: number; events: AiEvent[] }[]>;
  questions: { q: string; incident: number | null }[] };
type Local = { s: number; type: "log" | "status" | "dispatch" | "stage" | "create" | "decide"; iid?: number; text?: string;
  kind?: string; status?: string; unit?: any; stage?: string; note?: string; pid?: number; accept?: boolean; inc?: any; data?: any };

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
    const items: { s: number; o: number; rec?: RecEv; loc?: Local }[] = [];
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
    const dispatch = (d: Detail, u: any, s0: number, note?: string) => {
      if (d.dispatches.some((x) => x.unit_id === u.unit_id && x.status !== "zakończony")) return;
      d.dispatches.push({ id: lid++, unit_id: u.unit_id, unit_name: u.unit_name, unit_kind: u.unit_kind, status: "zadysponowany",
        minutes: u.minutes ?? null, dispatched_at: this.at(s0), equipment: u.equipment, note });
      if (d.status === "zgłoszone") d.status = "w toku";
      addLog(d, s0, { kind: "dysponowanie", text: `Zadysponowano: ${u.unit_name}${u.minutes ? ` (dojazd ok. ${Math.round(u.minutes)} min)` : ""}${note ? `. ${note}` : ""}` });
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
            if (!d && e.p.incident_id) continue;
            props.set(e.p.id, { ...e.p, at: this.at(s0), status: "oczekuje", decided_by_name: null, decision_note: null });
          } else if (d) {
            if (e.type === "log") addLog(d, s0, e.entry);
            else if (e.type === "stage" && setStage(d, e.unit_id!, e.stage!, s0)) addLog(d, s0, { kind: "status", text: `${e.dispatch?.unit_name || e.unit_id}: ${e.stage}`, author_name: this.rec.user_name });
            else if (e.type === "status") setStatus(d, e.status!, s0);
          }
        }
      } else {
        const l = it.loc!;
        if (l.type === "create") { inc.set(l.inc.id, { ...l.inc, created_at: this.at(s0), updated_at: this.at(s0), log: [], dispatches: [] }); near.set(l.inc.id, []);
          addLog(inc.get(l.inc.id)!, s0, { kind: "zgloszenie", text: l.text || "Zgłoszenie" }); continue; }
        if (l.type === "decide") {
          const p = props.get(l.pid!);
          const d = p?.incident_id ? inc.get(p.incident_id) : undefined;
          if (!p || !l.accept || !d) continue;
          const prm = { ...p.params, ...(l.data || {}) };
          const tag = `z propozycji AI #${p.id}`;
          if (p.kind === "dysponowanie") {
            const u = prm.unit_id === p.params.unit_id ? prm : { ...prm, ...(near.get(d.id)?.find((x) => x.id === prm.unit_id) ? (() => {
              const x = near.get(d.id)!.find((y) => y.id === prm.unit_id)!; return { unit_name: x.name, unit_kind: x.kind, minutes: x.minutes, equipment: x.equipment }; })() : {}) };
            dispatch(d, u, s0, tag);
          } else if (p.kind === "etap") { if (setStage(d, prm.unit_id, prm.stage, s0)) addLog(d, s0, { kind: "status", text: `${prm.unit_name || prm.unit_id}: ${prm.stage}` }); }
          else if (p.kind === "status_zdarzenia") setStatus(d, prm.status, s0);
          else if (p.kind === "wpis") addLog(d, s0, { kind: prm.log_kind || "uwaga", text: prm.text });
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
    // propozycje: decyzje oglądającego i wygasanie (sytuacja się zmieniła)
    const busy = new Set<string>();
    for (const d of inc.values()) for (const x of d.dispatches) if (x.status !== "zakończony") busy.add(x.unit_id);
    for (const p of props.values()) {
      const dec = decisions.get(p.id);
      if (dec) { p.status = dec.accept ? "przyjęta" : "odrzucona"; p.decided_by_name = ME; p.decision_note = dec.note || null; continue; }
      const d = p.incident_id ? inc.get(p.incident_id) : undefined;
      const why = !d ? null : d.status === "zakończone" && p.kind !== "komunikat" ? "zdarzenie zakończone"
        : p.kind === "dysponowanie" && busy.has(p.params.unit_id) ? "jednostka już zadysponowana"
        : p.kind === "dysponowanie" && p.rule === "nodisp" && d.dispatches.length ? "zastęp już zadysponowany"
        : p.kind === "etap" && (() => { const x = d.dispatches.find((y) => y.unit_id === p.params.unit_id); return !x || STAGES.indexOf(x.status) >= STAGES.indexOf(p.params.stage); })() ? "etap już zmieniony"
        : p.kind === "status_zdarzenia" && d.status === p.params.status ? "status już ustawiony" : null;
      if (why) { p.status = "wygasła"; p.decision_note = why; }
    }
    return { inc, near, props, busy };
  }

  last: ReturnType<Player["fold"]> | null = null;
  state() { this.last = this.fold(); return this.last; }
  push(l: Omit<Local, "s">) { this.local.push({ ...l, s: this.now() + 0.001 * ++this.seq } as Local); }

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
        P.push({ type: "decide", pid: id, accept: b.accept, note: b.note, data: b.unit_id ? { unit_id: b.unit_id } : b.text ? { text: b.text } : undefined });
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
    return {
      kind: "player", ai,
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
      status: async (id, status) => { det(id); P.push({ type: "status", iid: id, status }); return det(id); },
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
        const x = d.dispatches.find((y) => y.unit_id === unitId);
        if (!x) throw new Error("Jednostka nie jest zadysponowana");
        P.push({ type: "stage", iid: id, unit: { unit_id: unitId, unit_name: x.unit_name }, stage });
        return det(id);
      },
      nearest: async (id, o = {}) => {
        const s = st();
        return (s.near.get(id) || []).filter((u) => !s.busy.has(u.id) && (!o.equipment || (u.equipment || {})[o.equipment]))
          .slice(0, o.limit ?? 8);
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
      const k = `${s.inc.size}:${n}:${[...s.props.values()].map((x) => x.status[0]).join("")}`;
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
      <span className="xb-title"><b>{p.rec.title}</b><span className="muted small"> · przebieg nagrany, odpowiedzi asystenta z zapisu</span></span>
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
export function ExerciseStart({ className, label }: { className?: string; label?: string }) {
  const live = useLive();
  const [idx, setIdx] = useState<{ id: string; title: string }[] | null>(null);
  useEffect(() => { exerciseIndex().then(setIdx); }, []);
  if (!idx?.length || live.player) return null;
  return <button className={className || "btn primary small"} onClick={() => live.startExercise(idx[0].id)}
    title={idx[0].title}>{label || "▶ Ćwiczenie na żywo z asystentem AI"}</button>;
}
