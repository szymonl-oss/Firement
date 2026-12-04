import React, { useEffect, useState } from "react";
import { latLngToCell } from "h3-js";
import { get, STATIC, fmt } from "./api";
import { AreaBackLink } from "./ui";

/** Infrastruktura (panele dla mapy sytuacyjnej) — techniczny podgląd Polski (OSM): energetyka, paliwa i gaz, woda, drogi, kolej, lotniska i porty,
 *  ratownictwo i zdrowie, obiekty wrażliwe, łączność; ekspozycja na strefy zalewowe ISOK i zagrożenia Delta. */

// sektor = tożsamość → paleta kategorialna w stałej kolejności (tryb ciemny); drogi = neutralne tło komunikacyjne
export const SECTOR_COLOR: Record<string, string> = {
  "energetyka": "#d28e05", "paliwa i gaz": "#e76624", "woda": "#338ced", "kolej": "#9887ef",
  "lotniska i porty": "#00a888", "ratownictwo i zdrowie": "#eb6263", "obiekty wrażliwe": "#e24d8b", "łączność": "#0aac23",
  "drogi": "#bdbdbd", "zakłady Seveso": "#a970ff", "górnictwo": "#b07d4f",
};
export const DEFAULT_ON = ["elektrownia", "stacja_wn", "linia_wn", "baza_paliw", "gazociag", "suw", "zapora", "zbiornik", "wal",
  "autostrada", "droga_ekspresowa", "linia_kolejowa", "lotnisko", "port", "szpital", "dps", "seveso_zdr", "seveso_zzr"];
export const LINE_WIDTH: Record<string, number> = { autostrada: 2.6, droga_ekspresowa: 2.2, droga_krajowa: 1.6, droga_glowna: 0.9,
  linia_kolejowa: 1.4, linia_wn: 1.1, gazociag: 1.6, ropociag: 1.6, wal: 1.8 };
export const DENSE = new Set(["szkola", "przedszkole", "stacja_paliw", "przepompownia", "maszt_telekom", "turbina_wiatrowa",
  "wieza_cisnien", "policja", "stacja_kolejowa", "wezel", "most_drogowy"]);

export type Kind = { id: string; label: string; sector: string; geom: "point" | "line"; crit: number; count: number; km: number | null;
  crit3: number; in_q1: number; in_q10: number | null; in_hazard: number; shapes?: number };
export type Sel = { id: string; kind: string; name?: string; props?: any; at?: [number, number] } | null;

export function Exposure({ kinds, onPick }: { kinds: Kind[]; onPick: (id: string) => void }) {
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

export function HotList({ rows, onPick, label, scoped, areaName, toggle }: { rows: any[]; onPick: (h: any) => void; label: string; scoped: boolean; areaName: string; toggle: React.ReactNode }) {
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

export function InfraObjectPanel({ sel, kind, onClose, onFocus }: { sel: NonNullable<Sel>; kind?: Kind; onClose: () => void; onFocus: (lat: number, lon: number) => void }) {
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
  const attrs = o?.attrs ? Object.entries(o.attrs as Record<string, string>).filter(([k]) => k !== "shape_source") : [];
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
            {o.area_km2 != null && <tr><td>powierzchnia</td><td>{fmt(o.area_km2)} km²{o.shape ? ` · obrys: ${o.cells} kom. siatki` : ""}</td></tr>}
            {o.shape?.q1_frac != null && o.shape.q1_frac > 0 && <tr><td>obrys w strefie Q 1%</td><td>{Math.round(o.shape.q1_frac * 100)}%</td></tr>}
            {o.shape && <tr><td>obrys</td><td className="muted">{o.shape.source}</td></tr>}
            <tr><td>położenie</td><td>{o.admin.gmi}{o.admin.pow ? ` · ${o.admin.pow}` : ""}{o.admin.woj ? ` · ${o.admin.woj}` : ""}</td></tr>
            <tr><td>komenda PSP</td><td>{o.admin.kppsp ?? "—"}</td></tr>
            <tr><td>dojazd PSP</td><td>{o.t_psp != null ? `${fmt(o.t_psp)} min` : "—"}</td></tr>
            {o.ref && <tr><td>numer</td><td>{o.ref}</td></tr>}
            {attrs.map(([k, v]) => <tr key={k}><td>{ATTR_LABEL[k] ?? k}</td><td>{k === "voltage" ? v.split(";").map((x) => `${Math.round(+x / 1000)} kV`).join(" / ") : v}</td></tr>)}
            <tr><td>OSM</td><td><a href={`https://www.openstreetmap.org/${o.osm}`} target="_blank" rel="noreferrer">{o.osm}</a></td></tr>
          </tbody></table>
          <h4>Zagrożenia Delta {o.shape ? "na obszarze obiektu" : "w miejscu obiektu"} (72 h)</h4>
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

export const ATTR_LABEL: Record<string, string> = {
  operator: "operator", voltage: "napięcie", "plant:source": "źródło energii", "plant:output:electricity": "moc",
  "generator:output:electricity": "moc", capacity: "pojemność", beds: "łóżka", emergency: "SOR", electrified: "elektryfikacja",
  usage: "znaczenie", substance: "medium", resource: "surowiec", "aerodrome:type": "rodzaj lotniska", aeroway: "lotnictwo", iata: "IATA", icao: "ICAO", height: "wysokość", maxspeed: "prędkość maks.",
  lanes: "pasy", highway: "klasa drogi", railway: "kolej", bridge: "most", tunnel: "tunel", water: "typ wody",
  "dam:height": "wysokość zapory", website: "www", substation: "rodzaj stacji", frequency: "częstotliwość", cables: "przewody",
  circuits: "tory", gauge: "rozstaw", service: "funkcja", layer: "poziom", "healthcare:speciality": "specjalności",
  "railway:traffic_mode": "ruch",
};
