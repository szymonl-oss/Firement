import React, { useEffect, useState } from "react";
import { useLive, type Exposure, type Geom, type Tactical } from "./store";
import { HazmatPanel, SearchPanel } from "./Hazmat";
import { TerrainPanel } from "./TerrainPlan";

/** Mapa taktyczna w karcie zdarzenia: warunki (prognoza albo meldunek z miejsca), ostrzeżenia, rozprzestrzenianie
 *  1/3/6 h z ekspozycją, narzędzia rysowania (strefy, sektory, linie, PPS, SD, woda), analiza stref, punkty wody, Seveso.
 *  Rysunek widzą wszyscy dyżurni; obraz trafia też na mapę (warstwa w live/layer.ts). */

const TOOLS: { kind: string; type: Geom["type"]; label: string; hint: string }[] = [
  { kind: "strefa", type: "Polygon", label: "Strefa zagrożenia", hint: "Klikaj wierzchołki strefy zagrożenia" },
  { kind: "sektor", type: "Polygon", label: "Sektor", hint: "Klikaj wierzchołki sektora / odcinka bojowego" },
  { kind: "linia", type: "LineString", label: "Linia obrony", hint: "Klikaj punkty linii obrony" },
  { kind: "ewakuacja", type: "LineString", label: "Droga ewakuacji", hint: "Klikaj punkty drogi ewakuacji" },
  { kind: "pps", type: "Point", label: "PPS", hint: "Kliknij miejsce punktu przyjęcia sił" },
  { kind: "sd", type: "Point", label: "Stanowisko dowodzenia", hint: "Kliknij miejsce stanowiska dowodzenia" },
  { kind: "woda", type: "Point", label: "Punkt wody", hint: "Kliknij punkt czerpania wody" },
  { kind: "lkp", type: "Point", label: "LKP", hint: "Kliknij ostatnie miejsce, w którym widziano osobę" },
  { kind: "zamkniecie", type: "Point", label: "Droga zamknięta", hint: "Kliknij zablokowany odcinek drogi (trasy sił go ominą)" },
  { kind: "zbiorka", type: "Point", label: "Miejsce zbiórki", hint: "Kliknij miejsce zbiórki ewakuowanych" },
];
const DIRS: [number, string][] = [[0, "N"], [45, "NE"], [90, "E"], [135, "SE"], [180, "S"], [225, "SW"], [270, "W"], [315, "NW"]];
const DIR_PL: Record<string, string> = { N: "północy", NE: "płn.-wsch.", E: "wschodu", SE: "płd.-wsch.", S: "południa", SW: "płd.-zach.",
  W: "zachodu", NW: "płn.-zach." };
const dirName = (deg: number) => DIR_PL[DIRS[Math.round(((deg % 360) + 360) % 360 / 45) % 8][1]];
const n1 = (x: number) => x.toLocaleString("pl-PL", { maximumFractionDigits: 1 });
const km = (m: number) => (m >= 1000 ? `${n1(m / 1000)} km` : `${Math.round(m)} m`);

export function useTacticalData(id: number) {
  const { source, version, setTac } = useLive();
  const [t, setT] = useState<Tactical | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!source.tactical) return;
    let on = true;
    source.tactical.get(id).then((x) => { if (on) { setT(x); setTac(x); setErr(null); } }).catch((e) => on && setErr(String(e?.message || e)));
    return () => { on = false; };
  }, [id, version, source]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => setTac(null), [id]);   // eslint-disable-line react-hooks/exhaustive-deps
  return { t, setT: (x: Tactical) => { setT(x); setTac(x); }, err };
}

export function TacticalSection({ id, closed }: { id: number; closed: boolean }) {
  const { source, canWrite, pickShape, bump } = useLive();
  const { t, setT, err } = useTacticalData(id);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [pending, setPending] = useState<{ kind: string; geom: Geom } | null>(null);
  const [label, setLabel] = useState("");
  const [cond, setCond] = useState<{ wind: string; dir: number; isi: string; lc: string; note: string } | null>(null);
  if (!source.tactical) return null;
  if (err !== null) return err && source.kind !== "player" ? <p className="small err">{err}</p> : null;
  if (!t) return <p className="small muted">Mapa taktyczna…</p>;
  const write = canWrite && !closed;
  const run = async (f: () => Promise<Tactical>) => {
    setBusy(true); setMsg(null);
    try { setT(await f()); bump(); } catch (e: any) { setMsg(e?.message || String(e)); } finally { setBusy(false); }
  };
  const draw = (tool: typeof TOOLS[number]) => {
    if (!pickShape) { setMsg("Mapa niedostępna — otwórz widok Mapa"); return; }
    setPending(null); setMsg(null);
    pickShape(tool.type, (geom) => { setLabel(""); setPending({ kind: tool.kind, geom }); }, `${tool.label}: ${tool.hint.toLowerCase()}`);
  };
  const c = t.conditions;
  return (
    <section className="tac">
      <h3>Mapa taktyczna</h3>
      <p className="small tac-cond">
        Wiatr <b>{n1(c.wind_kmh)} km/h</b> z {dirName(c.wind_from)} ({Math.round(c.wind_from)}°) · ISI <b>{n1(c.isi)}</b>
        {c.fwi != null ? ` · FWI ${n1(c.fwi)}` : ""} · paliwo: {c.landcover} <span className="muted">— {c.source}{c.date && !c.override ? ` ${c.date}` : ""}</span>
        {write && !cond && source.tactical.conditions && <> {" "}<button className="link small" onClick={() => setCond({ wind: String(c.wind_kmh), dir: Math.round(c.wind_from / 45) * 45 % 360,
          isi: String(c.isi), lc: c.landcover, note: "" })}>warunki z miejsca</button></>}
        {write && c.override && source.tactical.conditions && <> · <button className="link small" disabled={busy} onClick={() => run(() => source.tactical!.conditions!(id, {}))}>wróć do prognozy</button></>}
      </p>
      {cond && (
        <div className="tac-form">
          <label className="small">Wiatr [km/h]<input inputMode="decimal" value={cond.wind} onChange={(e) => setCond({ ...cond, wind: e.target.value })} /></label>
          <label className="small">z kierunku<select value={cond.dir} onChange={(e) => setCond({ ...cond, dir: +e.target.value })}>
            {DIRS.map(([d, n]) => <option key={d} value={d}>{n} — z {DIR_PL[n]}</option>)}</select></label>
          <label className="small">ISI<input inputMode="decimal" value={cond.isi} onChange={(e) => setCond({ ...cond, isi: e.target.value })} /></label>
          <label className="small">Paliwo<select value={cond.lc} onChange={(e) => setCond({ ...cond, lc: e.target.value })}>
            {["las", "las mieszany", "trawy"].map((x) => <option key={x}>{x}</option>)}</select></label>
          <label className="small tac-note">Skąd (opcjonalnie)<input value={cond.note} onChange={(e) => setCond({ ...cond, note: e.target.value })}
            placeholder="np. meldunek KDR 14:20" /></label>
          <div className="row-btns">
            <button className="btn primary small" disabled={busy} onClick={() => {
              const w = parseFloat(cond.wind.replace(",", ".")), i = parseFloat(cond.isi.replace(",", "."));
              run(() => source.tactical!.conditions!(id, { wind_kmh: isNaN(w) ? undefined : w, wind_from: cond.dir, isi: isNaN(i) ? undefined : i,
                landcover: cond.lc, note: cond.note || undefined })).then(() => setCond(null));
            }}>Przelicz</button>
            <button className="btn small" onClick={() => setCond(null)}>Anuluj</button>
          </div>
        </div>
      )}
      {t.warnings.length > 0 && (
        <ul className="tac-warn">{t.warnings.map((w) => <li key={w.code} className={`lv-${w.level}`}><span className="ai-tag">AI</span> {w.text}</li>)}</ul>
      )}
      <HazmatPanel id={id} t={t} write={write} busy={busy} run={run} />
      <SearchPanel id={id} t={t} write={write} busy={busy} run={run} />
      <TerrainPanel id={id} t={t} write={write} busy={busy} run={run} />
      {t.spread.length > 0 && (
        <>
          <table className="tac-spread small">
            <thead><tr><th>czas</th><th>czoło</th><th>pow.</th><th>ludność</th><th>budynki</th><th>w zasięgu</th></tr></thead>
            <tbody>{t.spread.map((f) => {
              const p = f.properties, e = p.exposure;
              return <tr key={p.hours}><td>{p.hours} h</td><td>{km(p.head_m)}</td><td>{n1(e.ha)} ha</td><td>{e.population}</td><td>{e.buildings}</td>
                <td>{inReach(e) || "—"}</td></tr>;
            })}</tbody>
          </table>
          <p className="small muted">{t.spread_note} Prędkość czoła {n1(t.spread[0].properties.ros_m_min)} m/min ({t.spread[0].properties.fuel}).</p>
        </>
      )}
      {write && (
        <div className="tac-tools" role="group" aria-label="Rysowanie na mapie">
          {TOOLS.map((x) => <button key={x.kind} className={`btn small tk-${x.kind}`} disabled={busy}
            onClick={() => draw(x)}>{x.label}</button>)}
        </div>
      )}
      {pending && (
        <div className="tac-form">
          <label className="small">Nazwa ({TOOLS.find((x) => x.kind === pending.kind)?.label}, opcjonalnie)
            <input autoFocus value={label} onChange={(e) => setLabel(e.target.value)} placeholder="np. Sektor I — wschód"
              onKeyDown={(e) => { if (e.key === "Enter") run(() => source.tactical!.addFeature(id, { ...pending, label: label || undefined })).then(() => setPending(null)); }} /></label>
          <div className="row-btns">
            <button className="btn primary small" disabled={busy} onClick={() => run(() => source.tactical!.addFeature(id, { ...pending, label: label || undefined })).then(() => setPending(null))}>Zapisz na mapie</button>
            <button className="btn small" onClick={() => setPending(null)}>Anuluj</button>
          </div>
        </div>
      )}
      {msg && <p className="small err" role="alert">{msg}</p>}
      {t.features.some((f) => f.kind !== "sektor_p") && (
        <ul className="tac-feats">
          {t.features.filter((f) => f.kind !== "sektor_p").map((f) => (
            <li key={f.id} className={`tf tk-${f.kind}`}>
              <span className="tf-main"><b>{f.kind_label}{f.label ? ` „${f.label}”` : ""}</b>
                {f.analysis && <span className="small">{n1(f.analysis.ha)} ha · ok. {f.analysis.population} os. · {f.analysis.buildings} bud.
                  {inReach(f.analysis) ? ` · ${inReach(f.analysis)}` : ""}</span>}
                {f.analysis?.seveso.length ? <span className="small err">Seveso w strefie: {f.analysis.seveso.map((s) => s.name || s.kind).join(", ")}</span> : null}
              </span>
              {write && <button className="link small" disabled={busy} onClick={() => run(() => source.tactical!.removeFeature(id, f.id))}
                aria-label={`Usuń ${f.kind_label}`}>usuń</button>}
            </li>
          ))}
        </ul>
      )}
      {t.seveso.length > 0 && <p className="small"><b>Seveso w pobliżu:</b> {t.seveso.map((s) => `${s.name || s.label} (${s.label}, ${km(s.m)})`).join("; ")}</p>}
      <details className="tac-water">
        <summary className="small">Woda w promieniu 3 km ({t.water.length})</summary>
        {!t.water.length ? <p className="small muted">Brak punktów czerpania wody i zbiorników w OSM w promieniu 3 km — dowóz wody.</p> : (
          <ul className="small">{t.water.slice(0, 8).map((w) => <li key={w.id}>{w.kind}{w.name ? ` ${w.name}` : ""} — {km(w.m)}</li>)}</ul>)}
      </details>
    </section>
  );
}

function inReach(e: Exposure) {
  const parts: string[] = [];
  const objs = [...new Set(e.objects.map((o) => o.label))];
  if (objs.length) parts.push(objs.slice(0, 4).join(", "));
  if (e.roads.length) parts.push([...new Set(e.roads.map((r) => r.name || r.label))].slice(0, 3).join(", "));
  if (e.evac.length) parts.push("droga ewakuacji");
  return parts.join("; ");
}
