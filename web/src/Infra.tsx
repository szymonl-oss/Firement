import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { GeoJsonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { latLngToCell } from "h3-js";
import { get, STATIC, fmt, hexToRgb } from "./api";
import { useApp, modeInfo } from "./context";
import { AreaBackLink, ScopeToggle, areaOutlineLayer, fitArea } from "./ui";

/** Infrastruktura — techniczny podgląd Polski (OSM): energetyka, paliwa i gaz, woda, drogi, kolej, lotniska i porty,
 *  ratownictwo i zdrowie, obiekty wrażliwe, łączność; ekspozycja na strefy zalewowe ISOK i zagrożenia Delta. */

const STYLE = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";
// sektor = tożsamość → paleta kategorialna w stałej kolejności (tryb ciemny); drogi = neutralne tło komunikacyjne
export const SECTOR_COLOR: Record<string, string> = {
  "energetyka": "#d28e05", "paliwa i gaz": "#e76624", "woda": "#338ced", "kolej": "#9887ef",
  "lotniska i porty": "#00a888", "ratownictwo i zdrowie": "#eb6263", "obiekty wrażliwe": "#e24d8b", "łączność": "#0aac23",
  "drogi": "#bdbdbd",
};
const DEFAULT_ON = ["elektrownia", "stacja_wn", "linia_wn", "baza_paliw", "gazociag", "suw", "zapora", "zbiornik", "wal",
  "autostrada", "droga_ekspresowa", "linia_kolejowa", "lotnisko", "port", "szpital", "dps"];
const LINE_WIDTH: Record<string, number> = { autostrada: 2.6, droga_ekspresowa: 2.2, droga_krajowa: 1.6, droga_glowna: 0.9,
  linia_kolejowa: 1.4, linia_wn: 1.1, gazociag: 1.6, ropociag: 1.6, wal: 1.8 };
const DENSE = new Set(["szkola", "przedszkole", "stacja_paliw", "przepompownia", "maszt_telekom", "turbina_wiatrowa",
  "wieza_cisnien", "policja", "stacja_kolejowa", "wezel", "most_drogowy"]);

type Kind = { id: string; label: string; sector: string; geom: "point" | "line"; crit: number; count: number; km: number | null;
  crit3: number; in_q1: number; in_q10: number | null; in_hazard: number };
type Sel = { id: string; kind: string; name?: string; props?: any; at?: [number, number] } | null;

export default function Infra() {
  const { area, areaId, scenario, mode, deltaMeta, params } = useApp();
  const [whole, setWhole] = useState(false);
  const scope = areaId !== "pl" && !whole ? areaId : undefined;
  const [meta, setMeta] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [on, setOn] = useState<Set<string>>(new Set(DEFAULT_ON));
  const [data, setData] = useState<Record<string, any>>({});
  const [onlyQ1, setOnlyQ1] = useState(false);
  const [onlyHot, setOnlyHot] = useState(false);
  const [hot, setHot] = useState<any[]>([]);
  const [sel, setSel] = useState<Sel>(null);
  const [focus, setFocus] = useState<{ lat: number; lon: number; zoom: number } | null>(null);
  const [tab, setTab] = useState<"layers" | "exposure">("layers");

  useEffect(() => { get("/api/infra/meta").then(setMeta).catch((e) => setErr(String(e.message || e))); }, []);
  useEffect(() => { setWhole(false); }, [areaId]);
  useEffect(() => {
    const p = [scope ? `scope=${scope}` : "", scenario ? `scenario=${encodeURIComponent(scenario)}` : ""].filter(Boolean).join("&");
    get(`/api/infra/exposure${p ? "?" + p : ""}`).then(setHot).catch(() => setHot([]));
  }, [scope, scenario]);
  useEffect(() => {
    if (!meta) return;
    meta.kinds.filter((k: Kind) => on.has(k.id) && !data[k.id] && k.count).forEach((k: Kind) => {
      const url = k.geom === "line" ? `/api/infra/lines?kind=${k.id}` : `/api/infra/points?kind=${k.id}`;
      get(url).then((d) => setData((x) => ({ ...x, [k.id]: d }))).catch(() => setData((x) => ({ ...x, [k.id]: { rows: [], features: [] } })));
    });
  }, [meta, on]);
  // link: #/infra/{obszar}?obj={id} (także stary #/infra?obj=)
  const objParam = params.get("obj");
  useEffect(() => { if (objParam) setSel({ id: objParam, kind: objParam.split(":")[1] }); }, [objParam]);

  const kinds: Kind[] = meta?.kinds || [];
  const byId = useMemo(() => Object.fromEntries(kinds.map((k) => [k.id, k])), [kinds]);
  const hotIds = useMemo(() => new Set(hot.map((h) => h.id)), [hot]);
  const toggle = (ids: string[], v: boolean) => setOn((s) => { const n = new Set(s); ids.forEach((i) => (v ? n.add(i) : n.delete(i))); return n; });

  if (err) return <div className="infra-empty"><p>Brak danych infrastruktury ({err}). Uruchom <code>make infra</code>.</p></div>;
  if (!meta) return <div className="infra-empty"><p className="muted">…</p></div>;

  return (
    <div className="delta infra">
      <aside className="delta-left">
        <div className="seg">
          <button className={tab === "layers" ? "on" : ""} onClick={() => setTab("layers")}>Warstwy</button>
          <button className={tab === "exposure" ? "on" : ""} onClick={() => setTab("exposure")}>Podatność</button>
        </div>
        {tab === "layers" ? (
          <>
            <section>
              <h3>Filtr</h3>
              <label className="toggle small"><input type="checkbox" checked={onlyQ1} onChange={() => setOnlyQ1(!onlyQ1)} />tylko w strefie zalewowej ISOK Q 1%</label>
              <label className="toggle small"><input type="checkbox" checked={onlyHot} onChange={() => setOnlyHot(!onlyHot)} />tylko obiekty punktowe w strefie zagrożenia Delta ≥ wysokie (72 h)</label>
            </section>
            {meta.sectors.map((s: string) => {
              const ks = kinds.filter((k) => k.sector === s);
              const all = ks.every((k) => on.has(k.id));
              return (
                <section key={s} className="infra-sector">
                  <h3>
                    <label className="toggle"><input type="checkbox" checked={all} onChange={() => toggle(ks.map((k) => k.id), !all)} />
                      <i className="sw" style={{ background: SECTOR_COLOR[s] }} />{s}</label>
                  </h3>
                  {ks.map((k) => (
                    <label key={k.id} className="toggle small infra-kind" title={k.geom === "line" ? `${fmt(k.km)} km` : `${fmt(k.count)} obiektów`}>
                      <input type="checkbox" checked={on.has(k.id)} disabled={!k.count} onChange={() => toggle([k.id], !on.has(k.id))} />
                      <span>{k.label}</span>
                      <span className="muted">{k.geom === "line" ? `${fmt(k.km)} km` : fmt(k.count)}</span>
                    </label>
                  ))}
                </section>
              );
            })}
            <p className="small muted">{meta.source}. Dane społecznościowe — kompletność zależy od kategorii; to nie urzędowy wykaz infrastruktury krytycznej.</p>
          </>
        ) : (
          <Exposure kinds={kinds} onPick={(id) => { setOn((s) => new Set([...s, id])); setTab("layers"); }} />
        )}
      </aside>
      <InfraMap area={area} kinds={byId} on={on} data={data} onlyQ1={onlyQ1} onlyHot={onlyHot} hotIds={hotIds} sel={sel} focus={focus}
        onSelect={setSel} />
      <aside className="delta-right">
        {sel ? <ObjectPanel sel={sel} kind={byId[sel.kind]} onClose={() => setSel(null)}
          onFocus={(lat, lon) => setFocus({ lat, lon, zoom: 13 })} /> : (
          <HotList rows={hot} onPick={(h) => setSel({ id: h.id, kind: h.kind, name: h.name })}
            label={modeInfo(mode, deltaMeta).name.toLowerCase()} scoped={!!scope} areaName={area.short}
            toggle={<ScopeToggle whole={whole} setWhole={setWhole} />} />
        )}
      </aside>
    </div>
  );
}

function Exposure({ kinds, onPick }: { kinds: Kind[]; onPick: (id: string) => void }) {
  const [sector, setSector] = useState<string | null>(null);
  const rows = kinds.filter((k) => k.count && (!sector || k.sector === sector));
  return (
    <section>
      <h3>Podatność infrastruktury</h3>
      <p className="small muted">Ile obiektów (lub km linii) leży w strefie zalewowej ISOK i w komórkach, gdzie Delta prognozuje dziś–72 h zagrożenie ≥ wysokie (dowolny żywioł).</p>
      <select value={sector ?? ""} onChange={(e) => setSector(e.target.value || null)} aria-label="Sektor">
        <option value="">wszystkie sektory</option>
        {[...new Set(kinds.map((k) => k.sector))].map((s) => <option key={s}>{s}</option>)}
      </select>
      <table className="table small infra-exp">
        <thead><tr><th>rodzaj</th><th>razem</th><th>Q 1%</th><th>Q 10%</th><th>zagr. 72 h</th></tr></thead>
        <tbody>
          {rows.map((k) => {
            const line = k.geom === "line";
            const tot = line ? k.km || 0 : k.count;
            return (
              <tr key={k.id} className="clickable" onClick={() => onPick(k.id)}>
                <td><i className="sw" style={{ background: SECTOR_COLOR[k.sector] }} />{k.label}</td>
                <td>{fmt(tot)}{line ? " km" : ""}</td>
                <td>{fmt(k.in_q1)}{line ? " km" : ""}{tot ? <span className="muted"> ({Math.round((100 * k.in_q1) / tot)}%)</span> : null}</td>
                <td>{line ? "—" : fmt(k.in_q10 ?? 0)}</td>
                <td>{k.in_hazard ? <b>{fmt(k.in_hazard)}{line ? " km" : ""}</b> : "0"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

function HotList({ rows, onPick, label, scoped, areaName, toggle }: { rows: any[]; onPick: (h: any) => void; label: string; scoped: boolean; areaName: string; toggle: React.ReactNode }) {
  return (
    <section>
      <div className="eyebrow">infrastruktura w strefach zagrożeń · {label}, 72 h</div>
      <h2>Zagrożone obiekty krytyczne{scoped ? ` — ${areaName}` : ""}</h2>
      {toggle}
      <p className="small muted">Obiekty o krytyczności ≥ 2 w komórkach z prognozowanym zagrożeniem ≥ wysokie; dla powodzi tylko obiekty w strefie zalewowej ISOK. Kliknij obiekt na mapie, by zobaczyć szczegóły.</p>
      {!rows.length ? <p className="small muted">Brak obiektów krytycznych w strefach zagrożenia ≥ wysokie{scoped ? " w tym obszarze" : ""}.</p> : (
        <table className="table small journal"><thead><tr><th>obiekt</th><th>zagrożenie</th><th>od</th></tr></thead><tbody>
          {rows.slice(0, 200).map((h, i) => (
            <tr key={i} className="clickable" onClick={() => onPick(h)}>
              <td><b>{h.name || h.label}</b><div className="muted">{h.label}{h.crit >= 3 ? " · krytyczność 3" : ""}</div></td>
              <td>{h.hazard_name} — {["", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"][h.level]}</td>
              <td>{h.date.slice(5)}</td>
            </tr>
          ))}
        </tbody></table>
      )}
    </section>
  );
}

function ObjectPanel({ sel, kind, onClose, onFocus }: { sel: NonNullable<Sel>; kind?: Kind; onClose: () => void; onFocus: (lat: number, lon: number) => void }) {
  const [o, setO] = useState<any>(null);
  const [miss, setMiss] = useState(false);
  useEffect(() => {
    setO(null); setMiss(false);
    const merged = sel.id.includes("#");
    if (merged && (STATIC || !sel.at)) { setMiss(true); return; }
    const url = merged ? `/api/infra/nearest?kind=${sel.kind}&lat=${sel.at![1].toFixed(5)}&lon=${sel.at![0].toFixed(5)}`
      : `/api/infra/object/${encodeURIComponent(sel.id)}`;
    get(url).then((x) => { setO(x); if (!merged) onFocus(x.lat, x.lon); }).catch(() => setMiss(true));
  }, [sel.id, sel.at?.[0]]);
  const attrs = o?.attrs ? Object.entries(o.attrs as Record<string, string>) : [];
  return (
    <section className="infra-obj">
      <button className="link" onClick={onClose}>← lista zagrożonych</button>
      <div className="eyebrow">{kind?.sector} · {kind?.label}</div>
      <h2>{o?.name || sel.name || sel.props?.n || kind?.label}</h2>
      {o?.lat != null && <AreaBackLink h3={latLngToCell(o.lat, o.lon, 6)} />}
      {!o && !miss && <p className="small muted">wczytywanie…</p>}
      {miss && !o && (
        <>
          {sel.props && <table className="table small kv"><tbody>
            <tr><td>krytyczność</td><td><b>{sel.props.c}</b> / 3</td></tr>
            <tr><td>scalony odcinek</td><td>{fmt(sel.props.km)} km</td></tr>
            <tr><td>strefa zalewowa ISOK</td><td>{sel.props.q ? "przecina strefę Q 1%" : "poza strefą Q 1%"}</td></tr>
            {sel.props.v && <tr><td>napięcie</td><td>{sel.props.v.split(";").map((x: string) => `${Math.round(+x / 1000)} kV`).join(" / ")}</td></tr>}
          </tbody></table>}
          <p className="small muted">{STATIC ? (sel.props ? "Szczegóły pojedynczych odcinków OSM (operator, zagrożenia Delta, dojazd PSP) są w wersji z serwerem; demo zawiera linie scalone."
            : "Szczegóły tego obiektu są poza zakresem wersji demonstracyjnej (zawiera obiekty o krytyczności ≥ 2).") : "Brak szczegółów obiektu."}</p>
        </>
      )}
      {o && (
        <>
          <table className="table small kv"><tbody>
            <tr><td>krytyczność</td><td><b>{o.crit}</b> / 3</td></tr>
            <tr><td>strefa zalewowa ISOK</td><td>{o.length_km != null ? `${fmt(o.km_q1)} km w Q 1% (z ${fmt(o.length_km)} km)` : o.isok_label}</td></tr>
            {o.length_km != null && <tr><td>długość odcinka OSM{sel.props ? " (najbliższego klikniętemu)" : ""}</td><td>{fmt(o.length_km)} km</td></tr>}
            {o.area_km2 != null && <tr><td>powierzchnia</td><td>{fmt(o.area_km2)} km²</td></tr>}
            <tr><td>położenie</td><td>{o.admin.gmi}{o.admin.pow ? ` · ${o.admin.pow}` : ""}{o.admin.woj ? ` · ${o.admin.woj}` : ""}</td></tr>
            <tr><td>komenda PSP</td><td>{o.admin.kppsp ?? "—"}</td></tr>
            <tr><td>dojazd PSP</td><td>{o.t_psp != null ? `${fmt(o.t_psp)} min` : "—"}</td></tr>
            {o.ref && <tr><td>numer</td><td>{o.ref}</td></tr>}
            {attrs.map(([k, v]) => <tr key={k}><td>{ATTR_LABEL[k] ?? k}</td><td>{k === "voltage" ? v.split(";").map((x) => `${Math.round(+x / 1000)} kV`).join(" / ") : v}</td></tr>)}
            <tr><td>OSM</td><td><a href={`https://www.openstreetmap.org/${o.osm}`} target="_blank" rel="noreferrer">{o.osm}</a></td></tr>
          </tbody></table>
          <h4>Zagrożenia Delta w miejscu obiektu (72 h)</h4>
          {!o.hazards?.length ? <p className="small muted">Brak zagrożeń w horyzoncie.</p> : (
            <ul className="small">
              {o.hazards.map((h: any) => <li key={h.hazard}><b>{h.name}: {h.level_name}</b>{h.first ? ` od ${h.first.slice(5)}` : ""}{h.reason ? ` — ${h.reason}` : ""}{o.cells > 1 ? ` (${h.cells} z ${o.cells} kom.)` : ""}</li>)}
            </ul>
          )}
          <h4>Najbliższe jednostki</h4>
          {!o.stations?.length ? <p className="small muted">Brak danych o dojazdach.</p> : (
            <ul className="small">{o.stations.map((s: any, i: number) => <li key={i}>{s.name} ({s.kind}) — {fmt(s.minutes)} min</li>)}</ul>
          )}
        </>
      )}
    </section>
  );
}

const ATTR_LABEL: Record<string, string> = {
  operator: "operator", voltage: "napięcie", "plant:source": "źródło energii", "plant:output:electricity": "moc",
  "generator:output:electricity": "moc", capacity: "pojemność", beds: "łóżka", emergency: "SOR", electrified: "elektryfikacja",
  usage: "znaczenie", substance: "medium", iata: "IATA", icao: "ICAO", height: "wysokość", maxspeed: "prędkość maks.",
  lanes: "pasy", highway: "klasa drogi", railway: "kolej", bridge: "most", tunnel: "tunel", water: "typ wody",
  "dam:height": "wysokość zapory", website: "www", substation: "rodzaj stacji", frequency: "częstotliwość", cables: "przewody",
  circuits: "tory", gauge: "rozstaw", service: "funkcja", layer: "poziom", "healthcare:speciality": "specjalności",
  "railway:traffic_mode": "ruch",
};

function InfraMap({ area, kinds, on, data, onlyQ1, onlyHot, hotIds, sel, focus, onSelect }: any) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(5.6);
  useEffect(() => {
    const m = new maplibregl.Map({ container: ref.current!, style: STYLE, center: [19.3, 52.0], zoom: 5.6, attributionControl: { compact: true } });
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new maplibregl.ScaleControl({ maxWidth: 90 }), "bottom-left");
    const o = new MapboxOverlay({ interleaved: false, layers: [] });
    m.addControl(o as any);
    m.on("zoomend", () => setZoom(m.getZoom()));
    map.current = m; overlay.current = o;
    return () => m.remove();
  }, []);
  useEffect(() => { if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: Math.max(map.current.getZoom(), focus.zoom) }); }, [focus]);
  useEffect(() => { if (area.id !== "pl" && !focus) fitArea(map.current, area); }, [area.id]);

  const tip = (html: string | null, info: any) => {
    const el = tipRef.current!;
    if (!html) { el.style.display = "none"; return; }
    el.innerHTML = html; el.style.display = "block"; el.style.left = `${info.x + 12}px`; el.style.top = `${info.y + 12}px`;
  };
  // dane warstw niezależne od powiększenia i zaznaczenia — inaczej deck.gl przelicza geometrię przy każdym ruchu
  const dense = zoom >= 8;
  const lineData = useMemo(() => {
    const out: Record<string, any> = {};
    for (const k of Object.keys(kinds)) {
      if (kinds[k].geom !== "line" || !on.has(k) || !data[k]) continue;
      let feats = data[k].features || [];
      if (onlyQ1) feats = feats.filter((f: any) => f.properties.q);
      if (onlyHot) feats = [];                       // zagrożenia liczone dla obiektów punktowych
      out[k] = { type: "FeatureCollection", features: feats };
    }
    return out;
  }, [kinds, on, data, onlyQ1, onlyHot]);
  const ptsData = useMemo(() => {
    const pts: any[] = [];
    for (const k of Object.keys(kinds)) {
      if (kinds[k].geom !== "point" || !on.has(k) || !data[k] || (DENSE.has(k) && !dense)) continue;
      for (const r of data[k].rows || []) {
        if (onlyQ1 && !(r[5] >= 2)) continue;
        if (onlyHot && !hotIds.has(r[0])) continue;
        pts.push({ id: r[0], kind: k, lon: r[1], lat: r[2], name: r[3], crit: r[4], isok: r[5] });
      }
    }
    return pts;
  }, [kinds, on, data, onlyQ1, onlyHot, hotIds, dense]);
  const layers = useMemo(() => {
    const L: any[] = [];
    const ids = Object.keys(lineData);
    // linie pod punktami; drogi najniżej
    const lineIds = ids.filter((k) => kinds[k].geom === "line").sort((a, b) => (kinds[a].sector === "drogi" ? -1 : 0) - (kinds[b].sector === "drogi" ? -1 : 0));
    for (const k of lineIds) {
      if (k === "droga_glowna" && zoom < 7) continue;
      const kd = kinds[k];
      const rgb = hexToRgb(SECTOR_COLOR[kd.sector], k === "droga_glowna" ? 140 : 220);
      L.push(new GeoJsonLayer({
        id: `l-${k}`, data: lineData[k], stroked: true, filled: false, pickable: true,
        lineWidthUnits: "pixels",
        getLineWidth: (f: any) => (LINE_WIDTH[k] ?? 1.2) * (k === "linia_wn" && f.properties.c >= 3 ? 1.7 : 1) * (zoom >= 10 ? 1.5 : 1),
        getLineColor: (f: any) => (sel?.id === f.properties.id ? [255, 255, 255, 255] : rgb),
        updateTriggers: { getLineColor: [sel?.id], getLineWidth: [zoom >= 10] },
        onClick: (i: any) => i.object && onSelect({ id: i.object.properties.id, kind: k, props: i.object.properties, at: i.coordinate }),
        onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.n || kd.label}</b><br/>${kd.label}` +
          (i.object.properties.v ? ` · ${i.object.properties.v.split(";").map((x: string) => Math.round(+x / 1000) + " kV").join("/")}` : "") +
          `<br/>odcinek ${i.object.properties.km} km` + (i.object.properties.q ? " · przecina strefę zalewową ISOK Q 1%" : "") : null, i),
      }));
    }
    const pts = ptsData;
    if (pts.length) {
      L.push(new ScatterplotLayer({
        id: "pts", data: pts, getPosition: (d: any) => [d.lon, d.lat], radiusUnits: "pixels", pickable: true,
        getRadius: (d: any) => (d.crit >= 3 ? 5 : d.crit === 2 ? 3.5 : 2.3) * (zoom < 6.5 ? 0.55 : zoom < 8 ? 0.8 : zoom >= 10 ? 1.4 : 1),
        stroked: zoom >= 6.5 || !!sel, lineWidthUnits: "pixels", getLineWidth: (d: any) => (sel?.id === d.id ? 3 : 1),
        getFillColor: (d: any) => hexToRgb(SECTOR_COLOR[kinds[d.kind].sector], 235),
        getLineColor: (d: any) => (sel?.id === d.id ? [255, 255, 255, 255] : [17, 19, 23, 255]),
        updateTriggers: { getLineColor: [sel?.id], getLineWidth: [sel?.id], getRadius: [zoom < 6.5 ? 0 : zoom < 8 ? 1 : zoom >= 10 ? 3 : 2] },
        onClick: (i: any) => i.object && onSelect({ id: i.object.id, kind: i.object.kind, name: i.object.name }),
        onHover: (i: any) => tip(i.object ? `<b>${i.object.name || kinds[i.object.kind].label}</b><br/>${kinds[i.object.kind].label}` +
          `<br/>krytyczność ${i.object.crit}` + (i.object.isok >= 2 ? " · w strefie zalewowej ISOK" : "") : null, i),
      }));
    }
    const ol = areaOutlineLayer(area);
    if (ol) L.push(ol);
    return L;
  }, [kinds, lineData, ptsData, sel, zoom, area]);
  useEffect(() => { overlay.current?.setProps({ layers }); }, [layers]);
  return (
    <div className="map-wrap">
      <div ref={ref} className="map" />
      <div ref={tipRef} className="map-tip" style={{ display: "none" }} />
      <div className="map-note small">Obiekty gęste (szkoły, stacje paliw, maszty, turbiny…) widać od powiększenia 8.</div>
    </div>
  );
}
