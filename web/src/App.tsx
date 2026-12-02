import React, { useEffect, useMemo, useState } from "react";
import MapView, { Layers, Selection } from "./MapView";
import ObjectPanel from "./ObjectPanel";
import Analytics from "./Analytics";
import Delta from "./Delta";
import Infra from "./Infra";
import { ReportView } from "./Ops";
import { get, STATIC, fmt, LC_COLORS, LC_LABELS, RISK_COLORS, RISK_NAMES } from "./api";

const PRESETS: { label: string; day: string; window: number; focus?: { lat: number; lon: number; zoom: number } }[] = [
  { label: "Bieżąca sytuacja", day: "", window: 7 },
  { label: "Biebrza, IV 2020", day: "2020-04-23", window: 7, focus: { lat: 53.55, lon: 22.8, zoom: 9.5 } },
  { label: "Susza, VII 2022", day: "2022-07-28", window: 14 },
  { label: "Wiosna 2025", day: "2025-04-10", window: 14 },
];

export default function App() {
  const [meta, setMeta] = useState<any>(null);
  const [day, setDay] = useState("");  // ustawiany z /api/meta (default_day)
  const [windowDays, setWindowDays] = useState(7);
  const [view, setView] = useState<"map" | "analytics" | "delta" | "infra">(() => (location.hash.startsWith("#/delta") ? "delta" : location.hash.startsWith("#/infra") ? "infra" : "map"));
  const [selection, setSelection] = useState<Selection>(null);
  const [scenario, setScenario] = useState<any>(null);
  const [burned, setBurned] = useState<any>(null);
  const [report, setReport] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ lat: number; lon: number; zoom?: number } | null>(null);
  const [summary, setSummary] = useState<any>(null);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [danger, setDanger] = useState<any[]>([]);
  const [layers, setLayers] = useState<Layers>({
    risk: true, incidents: true, hotspots: false, staticSrc: false, stations: false,
    boundaries: "woj", effis: false, weather: false,
  });

  // trasy w adresie: #/raport/{jednostka}, #/incident/{id} (linki z alertów)
  useEffect(() => {
    const onHash = () => {
      const h = decodeURIComponent(location.hash);
      const rep = h.match(/^#\/raport\/(.+)$/), inc = h.match(/^#\/incident\/(\d+)$/);
      setReport(rep ? rep[1] : null);
      if (h.startsWith("#/infra")) setView("infra");
      else if (h.startsWith("#/delta")) setView("delta");
      if (inc) {
        setSelection({ type: "incident", id: inc[1] }); setView("map");
        get(`/api/ontology/incident/${inc[1]}`).then((d) => {
          const i = d.incident;
          setFocus({ lat: i.lat, lon: i.lon, zoom: 11 });
          if (!STATIC) setDay(i.start_ts.slice(0, 10));
        }).catch(() => undefined);
      }
    };
    onHash();
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    get("/api/meta").then((m) => { setMeta(m); if (m.default_day) setDay((d) => d || m.default_day); });
  }, []);
  useEffect(() => {
    if (!day) return;
    get(`/api/summary?day=${day}`).then(setSummary);
    get(`/api/alerts?day=${day}`).then(setAlerts);
    get(`/api/forest_danger?day=${day}`).then(setDanger);
  }, [day]);

  const range = useMemo(() => {
    if (!meta?.risk_from) return null;
    return { from: meta.risk_from, to: meta.risk_to };
  }, [meta]);
  const dayIdx = range ? daysBetween(range.from, day) : 0;
  const maxIdx = range ? daysBetween(range.from, range.to) : 0;
  const isForecast = meta?.weather_obs_to && day > meta.weather_obs_to;

  const toggle = (k: keyof Layers) => setLayers((l) => ({ ...l, [k]: !l[k] as any }));

  if (report) {
    return <ReportView unitId={report} onClose={() => { history.pushState(null, "", location.pathname); setReport(null); }}
      onOpenIncident={(id) => { location.hash = `#/incident/${id}`; }} />;
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="22" height="22"><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#f28c3e" /></svg>
          <span>POŻOGA</span><small>analityka pożarów · Polska</small>
        </div>
        <nav className="tabs">
          <button className={view === "map" ? "on" : ""} onClick={() => setView("map")}>Mapa operacyjna</button>
          <button className={view === "delta" ? "on" : ""} onClick={() => setView("delta")} title="Wszystkie zagrożenia, siły i środki, rekomendacje na 72 h">Delta</button>
          <button className={view === "infra" ? "on" : ""} onClick={() => setView("infra")} title="Techniczny podgląd Polski: energetyka, gaz, woda, drogi, kolej, szpitale…">Infrastruktura</button>
          <button className={view === "analytics" ? "on" : ""} onClick={() => setView("analytics")}>Analityka</button>
        </nav>
        <Search onPick={(r) => { if (r.type === "infra") { location.hash = `#/infra?obj=${encodeURIComponent(r.id)}`; setView("infra"); return; } setSelection({ type: r.type, id: r.id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.type === "fire_station" ? 13 : 9 }); setView("map"); }} />
        <div className="presets">
          {PRESETS.map((p) => (
            <button key={p.label} onClick={() => { setDay(p.day || meta?.default_day || new Date().toISOString().slice(0, 10)); setWindowDays(p.window); if (p.focus) setFocus(p.focus); setView("map"); }}>{p.label}</button>
          ))}
        </div>
      </header>

      {view === "map" && (
        <div className="kpis">
          <Kpi label="dzień analizy" value={day} sub={isForecast ? "prognoza" : "obserwacje"} />
          <Kpi label="aktywne incydenty" value={fmt(summary?.active)} />
          <Kpi label="wykrycia roślinne 24 h / 7 dni" value={`${fmt(summary?.hs_24h)} / ${fmt(summary?.hs_7d)}`} sub={`+${fmt(summary?.hs_static_7d)} statycznych odfiltrowanych`} />
          <Kpi label="incydenty od 1 I" value={fmt(summary?.incidents_ytd)} sub={`${fmt(summary?.area_ytd)} ha śladu`} />
          <Kpi label="maks. FWI (stacje)" value={fmt(summary?.fwi_max, 1)} sub={summary?.fwi_max_class ?? ""} />
          <Kpi label="komórki ryzyka ≥ wysokie" value={fmt((summary?.risk_distribution || []).filter((r: any) => r.risk_class >= 3).reduce((s: number, r: any) => s + r.n, 0))} sub="z 9 727" />
        </div>
      )}

      <main className={`main view-${view}`}>
        {view === "map" ? (
          <>
            <aside className="panel left">
              <section>
                <h3>Warstwy</h3>
                <Toggle on={layers.risk} onClick={() => toggle("risk")} label="Ryzyko pożaru (model)" />
                <Toggle on={layers.incidents} onClick={() => toggle("incidents")} label="Incydenty" />
                <Toggle on={layers.hotspots} onClick={() => toggle("hotspots")} label="Wykrycia satelitarne" />
                <Toggle on={layers.staticSrc} onClick={() => toggle("staticSrc")} label="Źródła statyczne (przemysł)" />
                <Toggle on={layers.weather} onClick={() => toggle("weather")} label="FWI na stacjach IMGW" />
                <Toggle on={layers.stations} onClick={() => toggle("stations")} label="Remizy PSP / OSP" />
                <Toggle on={layers.effis} onClick={() => toggle("effis")} label="FWI EFFIS (Copernicus)" />
                <div className="seg">
                  {(["woj", "nadl", "kppsp", "none"] as const).map((b) => (
                    <button key={b} className={layers.boundaries === b ? "on" : ""} onClick={() => setLayers((l) => ({ ...l, boundaries: b }))}>
                      {{ woj: "województwa", nadl: "nadleśnictwa", kppsp: "komendy PSP", none: "bez granic" }[b]}
                    </button>
                  ))}
                </div>
              </section>
              <section>
                <h3>Okno incydentów</h3>
                <div className="seg">
                  {(meta?.static_windows || [1, 7, 14, 30, 90]).map((w: number) => (
                    <button key={w} className={windowDays === w ? "on" : ""} onClick={() => setWindowDays(w)}>{w} d</button>
                  ))}
                </div>
              </section>
              <section>
                <h3>Legenda</h3>
                <div className="legend-block">
                  <div className="eyebrow">ryzyko pożaru w komórce (dzień)</div>
                  <div className="ramp">{RISK_COLORS.map((c, i) => <span key={c} style={{ background: c }} title={RISK_NAMES[i]} />)}</div>
                  <div className="ramp-labels"><span>niskie</span><span>bardzo wysokie</span></div>
                  <div className="eyebrow" style={{ marginTop: 10 }}>incydent wg terenu (wielkość = ślad)</div>
                  {LC_LABELS.map(([k, l]) => <div key={k} className="lg"><i style={{ background: LC_COLORS[k] }} />{l}</div>)}
                </div>
              </section>
              <section>
                <h3>Alerty ({alerts.length})</h3>
                {alerts.length === 0 && <p className="muted small">Brak incydentów w ostatnich 3 dniach.</p>}
                <ul className="alerts">
                  {alerts.slice(0, 12).map((a) => (
                    <li key={a.id} onClick={() => setSelection({ type: "incident", id: String(a.id) })}>
                      <b>{a.gmina ? `gm. ${a.gmina}` : "incydent"}</b> · {a.landcover}
                      <div className="small muted">{a.start_ts.slice(0, 10)} · {fmt(a.area_ha)} ha{a.reasons.length ? " · " + a.reasons.join(", ") : ""}</div>
                    </li>
                  ))}
                </ul>
              </section>
              <section>
                <h3>Zagrożenie pożarowe lasów (IBL)</h3>
                <DangerSummary rows={danger} />
              </section>
            </aside>

            {day && <MapView day={day} windowDays={windowDays} layers={layers} selection={selection}
              onSelect={(s) => { setSelection(s); }} scenario={scenario} burned={burned} focus={focus} />}

            {selection && (
              <ObjectPanel selection={selection} onSelect={setSelection} onScenario={setScenario} onBurned={setBurned}
                onFocus={setFocus} onClose={() => { setSelection(null); setScenario(null); setBurned(null); }} />
            )}

            {meta?.static_days && (
              <div className="timebar">
                <div className="timebar-labels">
                  <span>Wersja demonstracyjna: zrzut danych z {meta.snapshot_at}. Dostępne dni:</span>
                </div>
                <div className="seg">
                  {meta.static_days.map((d: string) => (
                    <button key={d} className={day === d ? "on" : ""} onClick={() => setDay(d)}>
                      {d}{d === meta.default_day ? " (prognoza)" : ""}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {range && !meta?.static_days && (
              <div className="timebar">
                <input type="range" min={0} max={maxIdx} value={Math.max(0, Math.min(dayIdx, maxIdx))}
                  onChange={(e) => setDay(addDays(range.from, +e.target.value))} aria-label="Dzień analizy" />
                <div className="timebar-labels">
                  <span>{range.from}</span>
                  <input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
                  <span>{range.to}</span>
                </div>
              </div>
            )}
          </>
        ) : view === "delta" ? (
          <Delta />
        ) : view === "infra" ? (
          <Infra />
        ) : (
          <Analytics onSelectRegion={(id) => { setSelection({ type: "admin_unit", id }); setView("map"); }} />
        )}
      </main>
    </div>
  );
}

function DangerSummary({ rows }: { rows: any[] }) {
  if (!rows.length) return <p className="muted small">Brak danych.</p>;
  const withVal = rows.filter((r) => r.degree != null);
  if (!withVal.length) return <p className="muted small">Poza sezonem — strefy prognostyczne ({rows.length}) bez wyliczonego stopnia ({rows[0].date}).</p>;
  const by: Record<string, number> = {};
  withVal.forEach((r) => { by[r.zone_name] = Math.max(by[r.zone_name] ?? 0, r.degree); });
  return (
    <div className="danger">
      {Object.entries(by).sort().map(([k, v]) => (
        <div key={k} className="lg"><i style={{ background: RISK_COLORS[Math.min(4, v + 1)] }} />{k.replace("RDLP ", "")}: {v}</div>
      ))}
    </div>
  );
}

function Search({ onPick }: { onPick: (r: any) => void }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  useEffect(() => {
    if (q.length < 2) { setRes([]); return; }
    const t = setTimeout(() => get(`/api/search?q=${encodeURIComponent(q)}`).then(setRes).catch(() => setRes([])), 200);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div className="search">
      <input placeholder="Szukaj: gmina, nadleśnictwo, komenda PSP, remiza, szpital, zapora…" value={q} onChange={(e) => setQ(e.target.value)} />
      {res.length > 0 && (
        <ul>
          {res.map((r) => (
            <li key={r.type + r.id} onClick={() => { onPick(r); setQ(""); setRes([]); }}>
              {r.label} <small>{r.sub}</small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Toggle({ on, onClick, label }: { on: boolean; onClick: () => void; label: string }) {
  return (
    <label className="toggle">
      <input type="checkbox" checked={on} onChange={onClick} />
      <span>{label}</span>
    </label>
  );
}

function Kpi({ label, value, sub }: { label: string; value: any; sub?: string }) {
  return <div className="kpi"><div className="kpi-val">{value ?? "—"}</div><div className="kpi-label">{label}</div>{sub && <div className="kpi-sub">{sub}</div>}</div>;
}

function daysBetween(a: string, b: string) {
  return Math.round((new Date(b).getTime() - new Date(a).getTime()) / 86400000);
}
function addDays(a: string, n: number) {
  const d = new Date(a);
  d.setDate(d.getDate() + n);
  return d.toISOString().slice(0, 10);
}
