import React, { useEffect, useState } from "react";
import { useLive, ago, type SwarmFacts, type SwarmLevel, type SwarmStatus } from "./store";
import { Critiques } from "./ai";

/** Rój agentów AI przy zdarzeniu: kto pracuje, co widzi, co zrobił sam (z „Cofnij”) i co proponuje.
 *  Poziom dla każdego agenta: autopilot niskiego ryzyka / tylko propozycje / wyłączony. Czynności operacyjne
 *  (siły, trasy, strefy, ewakuacja) zawsze czekają na decyzję człowieka — niezależnie od poziomu. */

const LV: [SwarmLevel, string, string][] = [["auto", "auto", "Autopilot: wpisy i przypomnienia wykonuje sam (z „Cofnij”); resztę proponuje"],
  ["propose", "propozycje", "Wszystko jako propozycje do decyzji"], ["off", "wył.", "Agent nie pracuje przy tym zdarzeniu"]];
const ICON: Record<string, string> = { cloud: "☁", inbox: "☎", phone: "☎", truck: "▲", grid: "▦", route: "↗", droplet: "≈", flask: "⚗",
  cross: "✚", shield: "◆", radio: "◎", eye: "◉", map: "◫", list: "☰" };

export function useSwarm(id: number | null) {
  const { source, version } = useLive();
  const [s, setS] = useState<SwarmStatus | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (id == null || !source.swarm) { setS(null); return; }
    let on = true;
    source.swarm.incident(id).then((x) => { if (on) { setS(x); setErr(null); } }).catch((e) => on && setErr(String(e?.message || e)));
    return () => { on = false; };
  }, [id, version, source]);
  return { s, err };
}

export function SwarmSection({ id, open: open0 }: { id: number; open?: boolean }) {
  const { source, canWrite, bump } = useLive();
  const { s, err } = useSwarm(id);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  if (!source.swarm) return null;
  if (err) return <p className="small muted">Rój: {err}</p>;
  if (!s || !s.agents.length) return null;          // stare nagranie bez roju — sekcji nie pokazujemy
  const level = async (agent: string, lv: SwarmLevel) => {
    if (!source.swarm?.setLevel) return;
    setBusy(agent); setMsg(null);
    try { await source.swarm.setLevel(agent, lv, id); bump(); } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(null); }
  };
  const undo = async (pid: number) => {
    setBusy(`u${pid}`); setMsg(null);
    try { await source.swarm!.undo(pid); bump(); } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(null); }
  };
  const working = s.agents.filter((a) => a.level !== "off");
  const autos = s.feed.filter((f) => f.auto);
  return (
    <details className="swarm" open={open0}>
      <summary><span className="ai-tag">AI</span> Rój agentów <span className="small muted">— {working.length} z {s.agents.length} pracuje
        {autos.length ? ` · ${autos.filter((f) => f.status === "przyjęta").length} czynności automatycznych` : ""}</span></summary>
      <p className="small muted">{s.note}</p>
      <ul className="swarm-agents">
        {s.agents.map((a) => (
          <li key={a.id} className={`sw-agent lv-${a.level}${a.last_error ? " err" : ""}`} data-agent={a.id}>
            <span className="sw-ico" aria-hidden>{ICON[a.icon] || "●"}</span>
            <span className="sw-main">
              <b title={a.role}>{a.name}</b>
              <span className="small muted">{a.level === "off" ? "wyłączony" : a.pending ? `propozycje: ${a.pending}` : "obserwuje"}
                {a.last_tick ? ` · takt ${ago(a.last_tick)}` : ""}{a.auto ? ` · auto: ${a.auto}` : ""}</span>
              {a.sees.slice(0, 2).map((t, i) => <span key={i} className="small sw-sees">{t}</span>)}
              {a.last_error && <span className="small err">błąd w ostatnim takcie — pozostali agenci pracują dalej</span>}
            </span>
            {canWrite && source.swarm?.setLevel && (
              <span className="seg sw-lv" role="group" aria-label={`Poziom: ${a.name}`}>
                {LV.map(([lv, label, title]) => <button key={lv} className={a.level === lv ? "on" : ""} aria-pressed={a.level === lv}
                  title={title} disabled={busy === a.id} onClick={() => a.level !== lv && level(a.id, lv)}>{label}</button>)}
              </span>)}
          </li>))}
      </ul>
      {s.feed.length > 0 && <>
        <h4>Czynności roju</h4>
        <ol className="swarm-feed">
          {s.feed.slice(0, 25).map((f) => (
            <li key={f.id} className={`sw-act st-${f.status}${f.auto ? " auto" : ""}`} data-proposal={f.id}>
              <span className="small muted">{ago(f.at)} · {f.agent_name || "—"} · {f.kind_label}</span>
              <span className={f.status === "cofnięta" ? "struck" : ""}>{f.title}</span>
              <span className="small">{f.auto ? <span className="chip auto-chip">auto</span> : null} {f.status}
                {f.auto && f.status === "przyjęta" && canWrite && <button className="btn small" disabled={busy === `u${f.id}`}
                  onClick={() => undo(f.id)}>Cofnij</button>}</span>
              <Critiques c={f.critique} />
            </li>))}
        </ol></>}
      {msg && <p className="small err" role="alert">{msg}</p>}
    </details>
  );
}

const DIR = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const dir = (deg: number) => DIR[Math.round(((deg % 360) + 360) % 360 / 45) % 8];

/** Wskaźniki dla KDR: woda w cysternach, wiatr teraz → za 60 min, burza, rota najdłużej na miejscu, siły. */
export function Indicators({ f, units, rotMax }: { f: SwarmFacts | null | undefined; units: number; rotMax: number | null }) {
  const w = f?.wiatr_za_60;
  const wm = f?.woda_min;
  return (
    <div className="kdr-ind" role="status">
      <span className={`ind${wm?.minutes != null && wm.minutes < 20 ? " warn" : ""}`} title={wm?.text}>
        <small>woda</small><b>{wm?.minutes != null ? `${wm.minutes} min` : "—"}</b></span>
      <span className={`ind${w?.significant ? " warn" : ""}`} title={w ? `${w.source}` : "brak prognozy"}>
        <small>wiatr → 60 min</small><b>{w ? `${dir(w.now.from)} ${w.now.kmh} → ${dir(w.t60.from)} ${w.t60.kmh}` : "—"}</b></span>
      {f?.burza_eta && <span className="ind warn" title={f.burza_eta.text}><small>burza</small><b>~{f.burza_eta.eta_min} min</b></span>}
      <span className={`ind${rotMax != null && rotMax >= 240 ? " warn" : ""}`} title="Najdłużej pracujący zastęp na miejscu">
        <small>rota</small><b>{rotMax != null ? `${Math.floor(rotMax / 60)} h ${rotMax % 60} min` : "—"}</b></span>
      <span className="ind"><small>siły</small><b>{units}</b></span>
    </div>
  );
}
