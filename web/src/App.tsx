import React, { useEffect, useMemo, useState } from "react";
import MapView, { Layers, Selection } from "./MapView";
import ObjectPanel from "./ObjectPanel";
import Analytics from "./Analytics";
import Delta from "./Delta";
import Infra from "./Infra";
import { ReportView } from "./Ops";
import Pulpit from "./Pulpit";
import { useApp } from "./context";
import { AreaPicker, ModeBanner, ModeSelect, LEVEL_OF } from "./ui";
import { get, STATIC, fmt, LC_COLORS, LC_LABELS, RISK_COLORS, RISK_NAMES } from "./api";

// przykładowe dni mapy pożarowej (dawniej w nagłówku) — teraz w panelu widoku Pożary
const PRESETS: { label: string; day: string; window: number; focus?: { lat: number; lon: number; zoom: number } }[] = [
  { label: "Dziś", day: "", window: 7 },
  { label: "Biebrza, IV 2020", day: "2020-04-23", window: 7, focus: { lat: 53.55, lon: 22.8, zoom: 9.5 } },
  { label: "Susza, VII 2022", day: "2022-07-28", window: 14 },
  { label: "Wiosna 2025", day: "2025-04-10", window: 14 },
];

export default function App() {
  const [meta, setMeta] = useState<any>(null);
  const [day, setDay] = useState("");  // ustawiany z /api/meta (default_day)
  const [windowDays, setWindowDays] = useState(7);
  const { view, extra, go, area, areaId, firstVisit, dismissFirst } = useApp();
  const [picker, setPicker] = useState(false);
  const [selection, setSelection] = useState<Selection>(null);
  const [scenario, setScenario] = useState<any>(null);
  const [burned, setBurned] = useState<any>(null);
  const [focus, setFocus] = useState<{ lat: number; lon: number; zoom?: number } | null>(null);
  const [summary, setSummary] = useState<any>(null);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [danger, setDanger] = useState<any[]>([]);
  const [layers, setLayers] = useState<Layers>({
    risk: true, incidents: true, hotspots: false, staticSrc: false, stations: false,
    boundaries: "woj", effis: false, weather: false,
  });

  // link z alertu: #/incident/{id} → widok Pożary z zaznaczonym incydentem
  useEffect(() => {
    if (view !== "pozary" || !extra || !/^\d+$/.test(extra)) return;
    setSelection({ type: "incident", id: extra });
    get(`/api/ontology/incident/${extra}`).then((d) => {
      const i = d.incident;
      setFocus({ lat: i.lat, lon: i.lon, zoom: 11 });
      if (!STATIC) setDay(i.start_ts.slice(0, 10));
    }).catch(() => undefined);
  }, [view, extra]);
  // obszar pulpitu → kamera mapy pożarowej
  useEffect(() => {
    if (view === "pozary" && !extra && areaId !== "pl") setFocus({ lat: area.lat, lon: area.lon, zoom: area.level === "woj" ? 7.4 : area.level === "kppsp" ? 9 : 10.5 });
  }, [view, areaId, area.lat]);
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

  if (view === "raport" && extra) {
    return <ReportView unitId={extra} onClose={() => go("pulpit")}
      onOpenIncident={(id) => { location.hash = `#/incident/${id}`; }} />;
  }
  const TABS: [typeof view, string, string][] = [
    ["pulpit", "Pulpit", "Sytuacja, zadania i zagrożenia dla wybranego obszaru"],
    ["zagrozenia", "Zagrożenia", "Delta: wszystkie zagrożenia 72 h i najbliższe godziny, siły i środki, rekomendacje"],
    ["pozary", "Pożary", "Wykrycia satelitarne, incydenty, ryzyko pożaru (model)"],
    ["infra", "Infrastruktura", "Techniczny podgląd Polski: energetyka, gaz, woda, drogi, kolej, szpitale…"],
    ["analityka", "Analityka", "Statystyki, walidacja modelu, porównania jednostek"]];

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="22" height="22"><path d="M16 2c2 6 9 9 9 17a9 9 0 0 1-18 0c0-5 3-7 4-11 1 3 3 4 3 4s-1-6 2-10z" fill="#f28c3e" /></svg>
          <span>POŻOGA</span><small className="brand-sub">wspólny obraz sytuacji · Polska</small>
        </div>
        <nav className="tabs">
          {TABS.map(([v, label, title]) => (
            <button key={v} className={view === v ? "on" : ""} title={title} onClick={() => go(v)}>{label}</button>
          ))}
        </nav>
        <button className="area-chip" onClick={() => setPicker(true)} title="Zmień obszar (kraj, województwo, komenda PSP, gmina)">
          <span className="eyebrow">{LEVEL_OF[area.level]}</span><b>{area.short}</b><span className="caret">▾</span>
        </button>
        <Search onPick={(r) => {
          if (r.type === "infra") { go("infra", { params: { obj: r.id } }); return; }
          if (r.type === "admin_unit" && ["woj", "kppsp", "gmi"].includes(r.sub)) { go("pulpit", { area: r.id }); return; }
          setSelection({ type: r.type, id: r.id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.type === "fire_station" ? 13 : 9 }); go("pozary");
        }} />
        <ModeSelect />
      </header>
      <ModeBanner />
      {(picker || firstVisit) && <AreaPicker first={firstVisit && !picker} onClose={() => { setPicker(false); dismissFirst(); }} />}

      {view === "pozary" && (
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
        {view === "pulpit" ? (
          <Pulpit />
        ) : view === "pozary" ? (
          <>
            <aside className="panel left">
              <section>
                <h3>Przykładowe zdarzenia</h3>
                <div className="seg wrap">
                  {PRESETS.map((p) => (
                    <button key={p.label} className={(p.day || meta?.default_day) === day ? "on" : ""} onClick={() => { setDay(p.day || meta?.default_day || new Date().toISOString().slice(0, 10)); setWindowDays(p.window); if (p.focus) setFocus(p.focus); }}>{p.label}</button>
                  ))}
                </div>
              </section>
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
        ) : view === "zagrozenia" ? (
          <Delta />
        ) : view === "infra" ? (
          <Infra />
        ) : (
          <Analytics onSelectRegion={(id) => { setSelection({ type: "admin_unit", id }); go("pozary"); }} />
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
