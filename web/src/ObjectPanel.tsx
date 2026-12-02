import React, { useEffect, useState } from "react";
import { get, STATIC, fmt, pct, RISK_COLORS, RISK_NAMES, LC_COLORS } from "./api";
import { LineChart } from "./charts";
import { BurnedBox, FeedbackBox, SubscribeBox } from "./Ops";
import type { Selection } from "./map/types";

const REL_LABEL: Record<string, string> = {
  located_in: "położony w", nearest_station: "najbliższa remiza", weather_from: "pogoda ze stacji",
  similar_to: "podobny incydent", served_by: "obsługiwany przez",
};
const LEVEL_LABEL: Record<string, string> = {
  woj: "województwo", pow: "powiat", gmi: "gmina", nadl: "nadleśnictwo", kppsp: "komenda PSP", rdlp: "RDLP",
};
const TYPE_LABEL: Record<string, string> = {
  incident: "Incydent pożarowy", grid_cell: "Komórka analityczna H3", admin_unit: "Jednostka / obszar służby",
  fire_station: "Remiza", weather_point: "Stacja synoptyczna IMGW",
};

export default function ObjectPanel({ selection, onSelect, onScenario, onFocus, onClose, onBurned }: {
  selection: Selection; onSelect: (s: Selection) => void; onScenario: (fc: any | null) => void; onBurned: (g: any | null) => void;
  onFocus: (f: { lat: number; lon: number; zoom?: number }) => void; onClose: () => void;
}) {
  // dane i błąd trzymamy z kluczem obiektu, by po zmianie zaznaczenia nie renderować danych poprzedniego obiektu
  const key = selection ? `${selection.type}/${selection.id}` : "";
  const [loaded, setLoaded] = useState<{ key: string; data?: any; err?: string }>({ key: "" });
  const [scen, setScen] = useState<any>(null);
  const [rev, setRev] = useState(0);  // przeładowanie po zapisaniu uwagi analityka
  const data = loaded.key === key ? loaded.data ?? null : null;
  const err = loaded.key === key ? loaded.err ?? null : null;

  useEffect(() => {
    setScen(null); onScenario(null);
    if (!selection) return;
    let live = true;
    get(`/api/ontology/${key}`)
      .then((d) => live && setLoaded({ key, data: d }))
      .catch((e) => live && setLoaded({ key, err: e?.message || String(e) }));
    return () => { live = false; };
  }, [key, rev]);
  const reload = () => setRev((r) => r + 1);

  if (!selection) return null;
  return (
    <aside className="panel right">
      <header className="panel-head">
        <div>
          <div className="eyebrow">{TYPE_LABEL[selection.type] || selection.type}</div>
          <h2>{title(selection, data)}</h2>
        </div>
        <button className="icon" onClick={onClose} aria-label="Zamknij">×</button>
      </header>
      {err && <p className="muted">Nie udało się wczytać obiektu ({err}).</p>}
      {!data && !err && <p className="muted">Wczytywanie…</p>}
      {data && selection.type === "incident" && (
        <IncidentView d={data} scen={scen} onScenario={async () => {
          if (scen) { setScen(null); onScenario(null); return; }
          const fc = await get(`/api/scenario/${selection.id}`);
          setScen(fc); onScenario(fc);
        }} onFocus={onFocus} onBurned={onBurned} onChanged={reload} id={selection.id} />
      )}
      {data && selection.type === "grid_cell" && <CellView d={data} id={selection.id} onChanged={reload} />}
      {data && selection.type === "admin_unit" && <AdminView d={data} onSelect={onSelect} />}
      {data && selection.type === "fire_station" && <KV rows={[["Typ", data.object.kind], ["Nazwa", data.object.name || "—"],
        ["Położenie", `${fmt(data.object.lat, 4)}, ${fmt(data.object.lon, 4)}`]]} />}
      {data && selection.type === "weather_point" && <WeatherPointView d={data} />}
      {data?.links?.length > 0 && <Links links={data.links} onSelect={onSelect} />}
    </aside>
  );
}

function title(s: NonNullable<Selection>, d: any): string {
  if (!d) return "…";
  if (s.type === "incident") return `${d.incident.landcover} · ${d.incident.start_ts.slice(0, 10)}`;
  if (s.type === "admin_unit") return d.object.name;
  if (s.type === "fire_station") return d.object.name || "Remiza";
  if (s.type === "grid_cell") return d.cell.gmi ? `gm. ${d.cell.gmi}` : s.id;
  if (s.type === "weather_point") return d.object.name || s.id;
  return s.id;
}

function IncidentView({ d, id, scen, onScenario, onFocus, onBurned, onChanged }: {
  d: any; id: string; scen: any; onScenario: () => void; onFocus: (f: any) => void; onBurned: (g: any | null) => void; onChanged: () => void;
}) {
  const i = d.incident;
  const start = new Date(i.start_ts), end = new Date(i.end_ts);
  const wx = d.weather || [];
  return (
    <>
      <div className="chips">
        <span className="chip" style={{ borderColor: LC_COLORS[i.landcover] }}>{i.landcover}</span>
        <span className={`chip sev-${i.severity?.replace(" ", "-")}`}>{severityIcon(i.severity)} ważność: {i.severity}</span>
        {i.is_active && <span className="chip live">● aktywny</span>}
        {i.analyst_label && <span className="chip">✎ {ANALYST_LABEL[i.analyst_label] || i.analyst_label}</span>}
      </div>
      <div className="stat-row">
        <Stat label="ślad wykryć" value={`${fmt(i.area_ha)} ha`} />
        <Stat label="wykrycia" value={fmt(i.n_hotspots)} />
        <Stat label="dni" value={fmt(i.n_days)} />
        <Stat label="Σ FRP" value={`${fmt(i.sum_frp)} MW`} />
      </div>
      <KV rows={[
        ["Okres", `${fmtDT(start)} → ${fmtDT(end)}`],
        ["Lokalizacja", [i.gmina && `gm. ${i.gmina}`, i.woj].filter(Boolean).join(", ") || "—"],
        ["Nadleśnictwo", i.nadlesnictwo || "—"],
        ["Komenda PSP", i.kppsp || "—"],
        ["Najbliższa remiza", i.station_name ? `${i.station_name} (${i.station_kind}), ${fmt(i.station_km, 1)} km` : "—"],
        ["Budynki w promieniu 2 km", fmt(i.buildings_2km)],
        ["Pokrycie (las / trawy / uprawy / mokradła)", `${pct(i.lc_forest)} / ${pct(i.lc_grass)} / ${pct(i.lc_crop)} / ${pct(i.lc_wetland)}`],
        ["FWI w dniu wykrycia", i.fwi_at_start != null ? fmt(i.fwi_at_start, 1) : "—"],
        ["Ryzyko modelu w dniu wykrycia", i.risk_at_start != null ? `${fmt(i.risk_at_start * 100, 2)}%` : "—"],
      ]} />
      <div className="actions">
        <button onClick={() => onFocus({ lat: i.lat, lon: i.lon, zoom: 11.5 })}>Przybliż</button>
        <button className={scen ? "on" : ""} onClick={onScenario}>{scen ? "Ukryj scenariusz" : "Scenariusz rozprzestrzeniania"}</button>
      </div>
      {scen && (
        <div className="note">
          <b>Scenariusz (+1/3/6 h)</b> · ISI {fmt(scen.inputs.isi, 1)}, wiatr {fmt(scen.inputs.wind_kmh)} km/h z {fmt(scen.inputs.wind_from)}°.
          <br />{scen.features.slice().reverse().map((f: any) => `+${f.properties.hours} h: ${fmt(f.properties.area_ha)} ha`).join(" · ")}
          <div className="muted small">{scen.disclaimer}</div>
        </div>
      )}
      {wx.length > 0 && (
        <section>
          <h3>Pogoda pożarowa (stacja {wx[0].station || "IMGW"})</h3>
          <LineChart data={wx} x="date" xFormat={(v) => String(v).slice(5)}
            series={[{ key: "fwi", label: "FWI", color: "#f28c3e" }, { key: "isi", label: "ISI", color: "#338ced" }]}
            refLines={[{ y: 21.3, label: "FWI wysokie (EFFIS)" }]} />
        </section>
      )}
      <BurnedBox incidentId={id} footprint={i.area_ha} onGeom={onBurned} />
      {d.hotspots?.length > 0 && (
        <section>
          <h3>Oś czasu wykryć</h3>
          <Timeline hs={d.hotspots} />
        </section>
      )}
      <FeedbackBox type="incident" id={id} onChanged={onChanged} />
    </>
  );
}

function Timeline({ hs }: { hs: any[] }) {
  const t0 = new Date(hs[0].acq_ts).getTime(), t1 = new Date(hs[hs.length - 1].acq_ts).getTime();
  const span = Math.max(1, t1 - t0);
  const maxFrp = Math.max(1, ...hs.map((h) => h.frp || 0));
  return (
    <svg viewBox="0 0 560 60" className="timeline">
      <line x1={10} x2={550} y1={50} y2={50} className="axis" />
      {hs.map((h, k) => {
        const x = 10 + ((new Date(h.acq_ts).getTime() - t0) / span) * 540;
        const r = 2 + 6 * Math.sqrt((h.frp || 0) / maxFrp);
        return <circle key={k} cx={x} cy={50 - r - 2} r={r} fill="#ffc58a" fillOpacity={0.55} stroke="#111317" strokeWidth={1}>
          <title>{`${h.source} ${h.acq_ts.slice(0, 16).replace("T", " ")} UTC · FRP ${fmt(h.frp, 1)} MW`}</title></circle>;
      })}
      <text x={10} y={12} className="tick">{hs[0].acq_ts.slice(0, 16).replace("T", " ")}</text>
      <text x={550} y={12} className="tick" textAnchor="end">{hs[hs.length - 1].acq_ts.slice(0, 16).replace("T", " ")}</text>
    </svg>
  );
}

function CellView({ d, id, onChanged }: { d: any; id: string; onChanged: () => void }) {
  const c = d.cell;
  const last = d.series[d.series.length - 1];
  return (
    <>
      {last && (
        <div className="chips">
          <span className="chip" style={{ borderColor: RISK_COLORS[last.risk_class] }}>
            ryzyko {RISK_NAMES[last.risk_class]} · {fmt(last.p_fire * 100, 2)}%
          </span>
        </div>
      )}
      <KV rows={[
        ["Województwo / powiat", `${c.woj || "—"} / ${c.pow || "—"}`],
        ["Nadleśnictwo", c.nadl || "—"], ["Komenda PSP", c.kppsp || "—"],
        ["Stacja pogodowa", c.station || "—"],
        ["Las / trawy / uprawy / mokradła / zabudowa", `${pct(c.lc_forest)} / ${pct(c.lc_grass)} / ${pct(c.lc_crop)} / ${pct(c.lc_wetland)} / ${pct(c.lc_urban)}`],
        ["Budynki (w tym WUI)", `${fmt(c.buildings)} (${fmt(c.buildings_wui)})`],
        ["Drogi / kolej", `${fmt(c.road_km)} km / ${fmt(c.rail_km, 1)} km`],
        ["Najbliższa remiza", `${fmt(c.station_km, 1)} km`],
      ]} />
      {d.series.length > 1 && (
        <section>
          <h3>Prawdopodobieństwo pożaru (%)</h3>
          <LineChart data={d.series.map((s: any) => ({ ...s, pp: s.p_fire * 100 }))} x="date" xFormat={(v) => String(v).slice(5)}
            series={[{ key: "pp", label: "P(pożar) %", color: "#f28c3e" }]} />
        </section>
      )}
      {d.incident_history.length > 0 && (
        <section>
          <h3>Historia incydentów w komórce</h3>
          <div className="mini-table">
            {d.incident_history.map((h: any) => <span key={h.y}><b>{h.y}</b> {h.n}× · {fmt(h.ha)} ha</span>)}
          </div>
        </section>
      )}
      <FeedbackBox type="grid_cell" id={id} onChanged={onChanged} />
    </>
  );
}

function AdminView({ d, onSelect }: { d: any; onSelect: (s: Selection) => void }) {
  const s = d.stats || {};
  return (
    <>
      <div className="chips"><span className="chip">{LEVEL_LABEL[d.object.level] || d.object.level}</span>
        <span className="chip">{fmt(d.object.km2)} km²</span></div>
      <div className="stat-row">
        <Stat label="incydenty (2001+)" value={fmt(s.n_incidents)} />
        <Stat label="w lesie" value={fmt(s.n_forest)} />
        <Stat label="ślad łącznie" value={`${fmt(s.area_ha)} ha`} />
        <Stat label="ost. 12 mies." value={fmt(s.n_last_year)} />
      </div>
      <KV rows={[
        ["Udział drzew (WorldCover)", pct(s.forest)],
        ["Budynki / w strefie WUI", `${fmt(s.buildings)} / ${fmt(s.buildings_wui)}`],
        ["Remizy PSP / OSP (OSM)", s.stations ? `${s.stations.psp} / ${s.stations.osp} (razem ${s.stations.total})` : "—"],
      ]} />
      {REPORT_LEVELS.includes(d.object.level) && (
        <div className="actions">
          <button className="primary" onClick={() => { location.hash = `#/raport/${d.object.id}`; }}>Raport jednostki (do druku)</button>
        </div>
      )}
      {s.largest_incidents?.length > 0 && (
        <section>
          <h3>Największe incydenty</h3>
          <ul className="list">
            {s.largest_incidents.map((x: any) => (
              <li key={x.id}><a onClick={() => onSelect({ type: "incident", id: String(x.id) })}>
                {x.d} · {x.landcover} · {fmt(x.area_ha)} ha</a></li>
            ))}
          </ul>
        </section>
      )}
      {REPORT_LEVELS.includes(d.object.level) && <SubscribeBox areaId={d.object.id} areaName={d.object.name} />}
    </>
  );
}

// w wersji statycznej raporty gmin nie są eksportowane (patrz STATIC_REPORT_LEVELS w export_static.py)
const REPORT_LEVELS = STATIC ? ["woj", "pow", "rdlp", "nadl", "kppsp"] : ["woj", "pow", "gmi", "rdlp", "nadl", "kppsp"];
const ANALYST_LABEL: Record<string, string> = { confirmed_fire: "potwierdzony przez analityka", landcover: "teren poprawiony",
  not_fire: "fałszywy alarm", industrial: "źródło przemysłowe" };

function WeatherPointView({ d }: { d: any }) {
  const [series, setSeries] = useState<any[]>([]);
  useEffect(() => {
    const end = new Date(); end.setDate(end.getDate() + 10);
    const start = new Date(); start.setDate(start.getDate() - 60);
    get(`/api/weather/${d.object.id}?start=${start.toISOString().slice(0, 10)}&end=${end.toISOString().slice(0, 10)}`).then(setSeries);
  }, [d.object.id]);
  return (
    <>
      <KV rows={[["Indeks WMO", d.object.id], ["Położenie", `${fmt(d.object.lat, 3)}, ${fmt(d.object.lon, 3)}`]]} />
      {series.length > 0 && (
        <section><h3>FWI — ostatnie 60 dni + prognoza</h3>
          <LineChart data={series} x="date" xFormat={(v) => String(v).slice(5)}
            series={[{ key: "fwi", label: "FWI", color: "#f28c3e" }, { key: "dc", label: "DC/10", color: "#338ced" }].map((s) => s)}
          /></section>
      )}
    </>
  );
}

function Links({ links, onSelect }: { links: any[]; onSelect: (s: Selection) => void }) {
  const groups: Record<string, any[]> = {};
  links.forEach((l) => { (groups[l.rel] ||= []).push(l); });
  return (
    <section>
      <h3>Powiązania w ontologii</h3>
      {Object.entries(groups).map(([rel, ls]) => (
        <div className="link-group" key={rel}>
          <div className="eyebrow">{REL_LABEL[rel] || rel}</div>
          <div className="link-chips">
            {ls.map((l) => (
              <button key={l.type + l.id + l.dir} className="link-chip"
                onClick={() => ["incident", "admin_unit", "fire_station", "weather_point", "grid_cell"].includes(l.type) && onSelect({ type: l.type, id: l.id })}>
                {l.level ? <small>{LEVEL_LABEL[l.level]}</small> : null}{l.label}
                {l.props?.km != null && <small> · {fmt(l.props.km, 1)} km</small>}
                {l.props?.fwi != null && <small> · FWI {fmt(l.props.fwi, 1)}</small>}
                {l.props?.years_apart != null && <small> · {l.props.years_apart} l. różnicy</small>}
              </button>
            ))}
          </div>
        </div>
      ))}
    </section>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return <div className="stat"><div className="stat-val">{value}</div><div className="stat-label">{label}</div></div>;
}

function KV({ rows }: { rows: [string, any][] }) {
  return <dl className="kv">{rows.map(([k, v]) => <React.Fragment key={k}><dt>{k}</dt><dd>{v}</dd></React.Fragment>)}</dl>;
}

function severityIcon(s: string) {
  return s === "bardzo wysoki" ? "▲▲" : s === "wysoki" ? "▲" : s === "średni" ? "◆" : "●";
}

function fmtDT(d: Date) {
  return d.toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
