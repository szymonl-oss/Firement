import React, { useState } from "react";
import { cellToLatLng } from "h3-js";
import { fmt, RISK_COLORS } from "../api";
import { useApp, modeInfo } from "../context";
import { ScopeToggle } from "../ui";
import { RecCard, REC_STATUS } from "../RecCard";
import { CellView, UnitView, Forces, Journal, Evaluation, NowcastRecs, LIST_LIMIT, type Unit } from "../Delta";
import { InfraObjectPanel, HotList, Exposure, type Kind } from "../Infra";
import ObjectPanel from "../ObjectPanel";
import type { Selection, Focus } from "./types";
import { useLive } from "../live/store";
import { CallCard, LivePanel } from "../live/Calls";
import IncidentCard from "../live/IncidentCard";
import { Assistant } from "../live/ai";
import type maplibregl from "maplibre-gl";
import { MeasureCard, PlaceCard, type Overlay } from "./Place";
import { RouteCard } from "./RouteCard";
import { DecisionPanel } from "../Decyzje";
import type { Item } from "../attention";
import PlansList from "../plan/PlansList";
import ObjectPspCard from "./ObjectPspCard";

const FIRE_TYPES = new Set(["incident", "grid_cell", "admin_unit", "fire_station", "weather_point"]);

/** Prawy panel scalonej mapy — zawsze w tym samym miejscu. Zaznaczony obiekt → jego karta; bez zaznaczenia → zakładki:
 *  zadania, ostrzeżenia, pożary, zagrożone obiekty, siły, briefing, dziennik (i ocena odtworzenia). */
export default function Inspector(p: {
  panel: string; setPanel: (t: string) => void; sel: Selection; setSel: (s: Selection) => void; setFocus: (f: Focus) => void; onClose: () => void;
  recs: any[]; reloadRecs: () => void; hazard: string; whole: boolean; setWhole: (v: boolean) => void;
  warn: any; summary: any; units: Unit[]; reloadUnits: () => void; openRegistry: () => void; brief: any; wantBrief: () => void;
  ncMeta: any; hot: any[]; infraKinds: Kind[]; addInfra: (id: string) => void; alerts: any[]; danger: any[];
  onScenario: (fc: any) => void; onBurned: (g: any) => void; onPrint: () => void; statusText?: string | null;
  getMap: () => maplibregl.Map | null; setOverlay: (o: Overlay) => void; onMeasure: (t: "LineString" | "Polygon") => void;
}) {
  const { scenario, mode, deltaMeta, area, areaId, go, time, setTime, setRday } = useApp();
  const { sel, setSel, setFocus } = p;
  const tab = p.panel, setTab = p.setPanel;
  const [statusFilter, setStatusFilter] = useState("wszystkie");
  const [showAll, setShowAll] = useState(false);
  const [infraTab, setInfraTab] = useState<"hot" | "exp">("hot");
  const replay = mode ? deltaMeta?.replays?.find((s: any) => s.id === mode) : null;
  const scoped = areaId !== "pl" && !p.whole;
  const live = useLive();

  if (sel && FIRE_TYPES.has(sel.type)) {
    return <ObjectPanel selection={sel} onSelect={setSel} onScenario={p.onScenario} onBurned={p.onBurned}
      onFocus={setFocus} onClose={p.onClose} />;
  }
  const byKind = Object.fromEntries(p.infraKinds.map((k) => [k.id, k]));
  let body: React.ReactNode;
  if (sel?.type === "place") {
    body = <PlaceCard lon={sel.lon!} lat={sel.lat!} getMap={p.getMap} setOverlay={p.setOverlay} onClose={p.onClose}
      onRoute={(a, b) => setSel({ type: "route", id: `${a.join(",")};${b.join(",")}`, props: { a, b } })} />;
  } else if (sel?.type === "route") {
    body = <RouteCard a={sel.props.a} b={sel.props.b} setOverlay={p.setOverlay} onClose={p.onClose} />;
  } else if (sel?.type === "measure") {
    body = <MeasureCard geom={sel.props} setOverlay={p.setOverlay} onClose={p.onClose} onAgain={p.onMeasure} />;
  } else if (sel?.type === "op") {
    body = <IncidentCard id={+sel.id} onClose={p.onClose} onFocus={(lat, lon, zoom) => setFocus({ lat, lon, zoom: zoom ?? 11 })} />;
  } else if (sel?.type === "call") {
    body = <CallCard id={+sel.id} onPickIncident={(iid) => { const i = live.incidents.find((x) => x.id === iid);
      setSel({ type: "op", id: String(iid), lat: i?.lat, lon: i?.lon }); }} />;
  } else if (sel?.type === "cell") {
    body = <CellView h3={sel.id} scenario={scenario} onClose={p.onClose} onUnit={(id) => setSel({ type: "unit", id })}
      onInfra={(id) => { p.addInfra(id.split(":")[1]); setSel({ type: "infra", id, kind: id.split(":")[1] }); }} />;
  } else if (sel?.type === "unit") {
    const u = p.units.find((x) => x[0] === sel.id);
    body = u ? <UnitView unit={u} meta={deltaMeta} onClose={p.onClose} onSaved={p.reloadUnits} /> : <p className="muted small">…</p>;
  } else if (sel?.type === "psp" && sel.props) {
    body = <ObjectPspCard o={sel.props} onClose={p.onClose} onFocus={(lat, lon) => setFocus({ lat, lon, zoom: 15 })} />;
  } else if (sel?.type === "infra") {
    body = <InfraObjectPanel sel={{ id: sel.id, kind: sel.kind!, name: sel.name, props: sel.props, at: sel.at }} kind={byKind[sel.kind!]}
      onClose={p.onClose} onFocus={(lat, lon) => setFocus({ lat, lon, zoom: 13 })} />;
  } else {
    // bez zaznaczenia: wszystkie listy obszaru w zakładkach
    const hzRecs = p.recs.filter((r) => p.hazard === "all" || r.hazard === p.hazard);
    const shown = hzRecs.filter((r) => statusFilter === "wszystkie" || (r.status || "nowa") === statusFilter);
    const openCount = hzRecs.filter((r) => (r.status || "nowa") === "nowa" || r.status === "przyjęta").length;
    const selRec = sel?.type === "rec" ? p.recs.find((r) => r.id === sel.id) : null;
    const t = tab === "eval" && !replay ? "recs" : tab;
    const nWarn = p.warn?.warnings?.length ?? 0;
    const nLive = live.incidents.filter((i) => i.status !== "zakończone").length
      + live.calls.filter((c) => c.status === "nowe").length;
    const nProp = live.proposals.filter((x) => x.status === "oczekuje").length;
    // „Do decyzji” pierwsza; zakładki z zerem chowamy (chyba że właśnie otwarta) — mniej do przeczytania
    const allTabs: [string, string, number | null][] = [["decide", "Do decyzji", null],
      ...(live.available ? [["live", `Akcje (${nLive})`, nLive], ["ai", `Asystent${nProp ? ` (${nProp})` : ""}`, null]] as [string, string, number | null][] : []),
      ["recs", `Zadania (${hzRecs.length})`, hzRecs.length], ["plans", "Plany", null], ["warn", `Ostrzeżenia (${nWarn})`, nWarn], ["fires", `Pożary (${p.alerts.length})`, p.alerts.length],
      ["hot", `Obiekty (${p.hot.length >= 300 ? "300+" : p.hot.length})`, p.hot.length], ["forces", "Siły", null], ["brief", "Briefing", null], ["log", "Dziennik", null],
      ...(replay ? [["eval", "Ocena", null] as [string, string, number | null]] : [])];
    const tabs = allTabs.filter(([id, , n]) => n !== 0 || id === t || id === "live").map(([id, l]) => [id, l] as [string, string]);
    body = (
      <>
        {time.kind === "h" && p.ncMeta && <NowcastRecs recs={p.ncMeta.recommendations} onPick={(r: any) => {
          const c = r.cells[0]; if (c) { const [la, lo] = cellToLatLng(c); setFocus({ lat: la, lon: lo, zoom: 8 }); }
        }} />}
        <div className="seg insp-tabs" style={{ marginTop: 10 }} role="tablist">
          {tabs.map(([id, label]) => <button key={id} role="tab" aria-selected={t === id} className={t === id ? "on" : ""}
            onClick={() => { setTab(id); if (id === "brief") p.wantBrief(); }}>{label}</button>)}
        </div>
        {t === "decide" ? <DecisionPanel statusText={p.statusText} onAllTabs={() => setTab(live.available ? "live" : "recs")}
            onOpenItem={(it: Item) => {
              const pr = it.link?.params || {};
              if (pr.op) { const i = live.incidents.find((x) => String(x.id) === pr.op); setSel({ type: "op", id: pr.op, lat: i?.lat, lon: i?.lon }); if (i) setFocus({ lat: i.lat, lon: i.lon, zoom: 12 }); }
              else if (pr.rec) { setSel({ type: "rec", id: pr.rec }); setTab("recs"); }
              else if (pr.panel) setTab(pr.panel === "ai" ? "ai" : pr.panel === "live" ? "live" : pr.panel);
              else if (it.link?.view && it.link.view !== "mapa") go(it.link.view as any, { area: it.link.area, params: pr });
              else if (it.lat != null && it.lon != null) setFocus({ lat: it.lat, lon: it.lon, zoom: 10 });
            }} />
        : t === "ai" && live.available ? <Assistant incidentId={live.askAi?.incidentId ?? null}
            onFocus={(lat, lon, zoom) => setFocus({ lat, lon, zoom: zoom ?? 12 })}
            onPickIncident={(id, lat, lon) => { setSel({ type: "op", id: String(id), lat, lon }); if (lat != null && lon != null) setFocus({ lat, lon, zoom: 11 }); }}
            onPickUnit={(id, lat, lon) => { setSel({ type: "unit", id }); if (lat != null && lon != null) setFocus({ lat, lon, zoom: 12 }); }}
            onClearIncident={() => live.openAi(null)} />
        : t === "live" ? <LivePanel onPick={(i) => setSel({ type: "op", id: String(i.id), lat: i.lat, lon: i.lon })}
            onPickCall={(c) => { setSel({ type: "call", id: String(c.id), lat: c.lat, lon: c.lon }); setFocus({ lat: c.lat, lon: c.lon, zoom: 12 }); }}
            onFocus={(lat, lon, zoom) => setFocus({ lat, lon, zoom: zoom ?? 11 })} />
        : t === "eval" ? <Evaluation replay={replay} onPick={() => { const d = replay.days; setRday(d[d.length - 1]); setTime("d0"); setTab("recs"); }} />
        : t === "log" ? <Journal scenario={scenario} onPick={(id) => { setSel({ type: "rec", id }); setTab("recs"); setShowAll(true); }} />
        : t === "plans" ? <PlansList />
        : t === "forces" ? <Forces summary={p.summary?.resources} sample={deltaMeta?.sample_resources} onOpen={p.openRegistry} />
        : t === "warn" ? <WarnList warn={p.warn} />
        : t === "fires" ? <FirePanel day={time.incEnd} alerts={p.alerts} danger={p.danger} onPick={(id) => setSel({ type: "incident", id })} />
        : t === "hot" ? (
          <>
            <div className="seg" style={{ marginTop: 10 }}>
              <button className={infraTab === "hot" ? "on" : ""} onClick={() => setInfraTab("hot")}>Zagrożone obiekty</button>
              <button className={infraTab === "exp" ? "on" : ""} onClick={() => setInfraTab("exp")}>Podatność (kraj)</button>
            </div>
            {infraTab === "hot" ? (
              <HotList rows={p.hot} onPick={(h) => { setSel({ type: "infra", id: h.id, kind: h.kind, name: h.name }); setFocus({ lat: h.lat, lon: h.lon, zoom: 11 }); }}
                label={modeInfo(mode, deltaMeta).name.toLowerCase()} scoped={scoped} areaName={area.short}
                toggle={<ScopeToggle whole={p.whole} setWhole={p.setWhole} />} />
            ) : <Exposure kinds={p.infraKinds} onPick={(id) => p.addInfra(id)} />}
          </>
        )
        : t === "brief" ? (
          <div className="briefing">
            <pre>{p.brief?.text ?? "…"}</pre>
            <p className="small muted">
              Redakcja: {p.brief?.provider === "template" ? "szablon (silnik własny)" : `model językowy (${p.brief?.provider ?? "…"})`}
              {p.brief?.fallback ? " — dostawca LLM niedostępny, użyto szablonu" : ""}.
              Priorytety i działania wylicza deterministyczny silnik Delta; model językowy (jeśli włączony) tylko redaguje tekst.
            </p>
            <button className="btn" onClick={p.onPrint}>Wersja do druku / PDF…</button>
          </div>
        ) : (
          <div className="recs">
            <ScopeToggle whole={p.whole} setWhole={p.setWhole} />
            <div className="rec-filter">
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filtr statusu">
                {["wszystkie", ...REC_STATUS].map((x) => <option key={x}>{x}</option>)}
              </select>
              <span className="small muted">otwarte (nowe + przyjęte): <b>{openCount}</b></span>
            </div>
            {!time.delta && <p className="small muted">Zadania dotyczą bieżącego wydania — oś czasu jest ustawiona na dzień historyczny.</p>}
            {shown.length === 0 && <p className="muted small">Brak rekomendacji dla wybranych filtrów w horyzoncie 72 h{scoped ? ` w obszarze ${area.short}` : ""}.</p>}
            {(showAll || selRec ? shown : shown.slice(0, LIST_LIMIT)).map((r) => (
              <RecCard key={r.id} r={r} open={selRec?.id === r.id} onStatus={p.reloadRecs}
                onClick={() => { setSel(selRec?.id === r.id ? null : { type: "rec", id: r.id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.regional ? 7 : 9 }); }} />
            ))}
            {!showAll && !selRec && shown.length > LIST_LIMIT && (
              <button className="btn" onClick={() => setShowAll(true)}>Pokaż wszystkie ({shown.length}) — kolejne {shown.length - LIST_LIMIT} o niższym priorytecie</button>
            )}
          </div>
        )}
      </>
    );
  }
  return <aside className="panel right inspector" aria-label="Szczegóły">
    {!sel && <button className="icon insp-close" onClick={p.onClose} aria-label="Zwiń panel" title="Zwiń panel">»</button>}
    {body}
    {!sel && <p className="small muted insp-foot"><button className="link" style={{ padding: 0 }} onClick={() => go("pulpit")}>Pulpit: {area.short} →</button></p>}
  </aside>;
}

function WarnList({ warn }: { warn: any }) {
  const ws = warn?.warnings || [];
  return (
    <section>
      {!ws.length && <p className="small muted">Brak obowiązujących ostrzeżeń IMGW.</p>}
      <ul className="warn-list">
        {ws.slice(0, 40).map((w: any) => (
          <li key={w.id + w.event}>
            <span className={`chip lvl-chip lvl-${w.level > 0 ? Math.min(4, w.level + 1) : 1}`}>{w.level > 0 ? `st. ${w.level}` : "info"}</span>
            <b>{w.event}</b>
            <div className="small muted">{w.source === "hydro" ? "hydro" : "meteo"} · {w.n_areas} obsz. · do {String(w.valid_to).slice(0, 16).replace("T", " ").replace("2100-01-01 00:00", "odwołania")}</div>
          </li>
        ))}
      </ul>
      <p className="small muted">Ostrzeżenia meteorologiczne i hydrologiczne IMGW-PIB; obszary widać na mapie (warstwa „Ostrzeżenia IMGW”).</p>
    </section>
  );
}

function FirePanel({ day, alerts, danger, onPick }: { day: string; alerts: any[]; danger: any[]; onPick: (id: string) => void }) {
  const withVal = danger.filter((r) => r.degree != null);
  const by: Record<string, number> = {};
  withVal.forEach((r) => { by[r.zone_name] = Math.max(by[r.zone_name] ?? 0, r.degree); });
  return (
    <>
      <section>
        <div className="eyebrow">pożary · 3 dni do {day} · kraj</div>
        <h2>Alerty ({alerts.length})</h2>
        {alerts.length === 0 && <p className="muted small">Brak incydentów w ostatnich 3 dniach.</p>}
        <ul className="alerts">
          {alerts.slice(0, 30).map((a) => (
            <li key={a.id} onClick={() => onPick(String(a.id))}>
              <b>{a.gmina ? `gm. ${a.gmina}` : "incydent"}</b> · {a.landcover}
              <div className="small muted">{a.start_ts.slice(0, 10)} · {fmt(a.area_ha)} ha{a.reasons.length ? " · " + a.reasons.join(", ") : ""}</div>
            </li>
          ))}
        </ul>
      </section>
      <section>
        <h3>Zagrożenie pożarowe lasów (IBL)</h3>
        {!danger.length ? <p className="muted small">Brak danych.</p> : !withVal.length
          ? <p className="muted small">Poza sezonem — strefy prognostyczne ({danger.length}) bez wyliczonego stopnia ({danger[0].date}).</p>
          : <div className="danger">{Object.entries(by).sort().map(([k, v]) => (
            <div key={k} className="lg"><i style={{ background: RISK_COLORS[Math.min(4, v + 1)] }} />{k.replace("RDLP ", "")}: {v}</div>))}</div>}
      </section>
    </>
  );
}
