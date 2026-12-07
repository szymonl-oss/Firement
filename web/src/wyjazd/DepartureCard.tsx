/** Karta wyjazdowa „pierwsze 60 sekund” — widok (panel na mapie, czytelny w kabinie na telefonie i tablecie),
 *  wersja do druku A4 i krótki tekst do radia / SMS. Dane: ./card.ts. */
import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { BasisView } from "../live/ai";
import { cleanName, LEVEL_NAMES } from "../ui";
import { Close } from "../icons";
import { DANGER_KINDS, NEAR_M, HERE_M, WATER_POINT_M, dir8, dir8pl, downwind, fmtM, distM, bearing, type Hit } from "./core";
import { loadAirq, perText, hhmm as aqTime, AQ_COLORS, type AqData } from "../map/layers/airq";
import { fetchAircraft, acKind, acName, acAlt, kmTo, AC_KINDS, type AcData } from "../map/layers/aircraft";
import { loadOutages, inPoly, outLabel, outWhen, isNow as outNow, type OutData } from "../map/layers/outages";
import { loadSnow, snowAt, snowText, SNOW_HALLS, SNOW_WARN, type SnowData } from "../map/layers/snow";
import { monthName, LPR_KMH, speechText, type Departure, type DepAid } from "./card";
import OfflineBox from "../offline/OfflineBox";
import { areaFor } from "../offline/pack";
import { setCabin, speak, useCabin, useOnline } from "../offline/cabin";

const deg = (x: number) => `${Math.round(x)}°`;
const short = (s: string) => cleanName(s).replace(/Jednostka Ratowniczo-Gaśnicza Państwowej Straży Pożarnej/i, "JRG PSP").replace(/Jednostka Ratowniczo-Gaśnicza/i, "JRG")
  .replace(/Ochotnicza Straż Pożarna/i, "OSP");

function Sec({ id, n, title, basis, labels, children }: { id: string; n: number; title: string; basis?: any[]; labels?: string[]; children: React.ReactNode }) {
  return (
    <section className="dep-sec" data-sec={id}>
      <h3><span className="dep-n">{n}</span>{title}</h3>
      {children}
      {basis !== undefined && <BasisView basis={basis} labels={labels} />}
    </section>
  );
}

function ObjLine({ h, no }: { h: Hit; no?: number }) {
  const r = h.r;
  const bits = [r.katWys ? `kat. wysokości ${r.katWys}` : null, r.floors ? `${r.floors} kond.` : null, r.pupils ? `${r.pupils} uczniów (SIO)` : null,
    r.wood ? `drewniany${r.dating ? `, ${r.dating}` : ""}` : null, r.isok >= 2 ? "strefa zalewowa ISOK Q 1%" : r.isok === 1 ? "strefa zalewowa ISOK Q 0,2%" : null,
    r.func && r.func !== r.kindLabel.toLowerCase() ? r.func : null].filter(Boolean);
  return (
    <li className={`dep-obj${DANGER_KINDS.has(r.kind) ? " danger" : ""}`} data-kind={r.kind}>
      {no != null && <span className={`dep-badge${DANGER_KINDS.has(r.kind) ? " danger" : ""}`}>{no}</span>}
      <b>{r.name || r.kindLabel}</b>{r.name && <span className="muted"> · {r.kindLabel}</span>}
      {!h.inside && h.m > 0 && <span className="dep-dist"> {fmtM(h.m)} {dir8(h.brg)}</span>}
      {h.inside && <span className="dep-dist"> w obrysie</span>}
      {bits.length > 0 && <div className="small">{bits.join(" · ")}</div>}
      <div className="small muted">źródła: {r.sources.join(" + ")}{r.confirmed ? " (potwierdzony)" : ""}</div>
    </li>
  );
}

const km = (x: number) => `${x < 10 ? x.toFixed(1).replace(".", ",") : Math.round(x)} km`;
/** Najbliższa stacja GIOŚ (do 30 km): indeks i wskaźniki, z odległością i godziną — odczyt stacji, nie pomiar w miejscu. */
function AirQuality({ lat, lon }: { lat: number; lon: number }) {
  const [d, setD] = useState<AqData | null | undefined>(undefined);
  useEffect(() => { let a = true; loadAirq().then((x) => a && setD(x)); return () => { a = false; }; }, [lat, lon]);
  if (d === undefined) return <p className="small muted" data-testid="dep-airq" data-state="wait">Powietrze GIOŚ: wczytywanie…</p>;
  const st = (d?.s || []).map((s) => ({ s, m: distM(lat, lon, s.lat, s.lon) })).filter((x) => x.m <= 30_000).sort((a, b) => a.m - b.m)[0];
  if (!st) return <p className="small muted" data-testid="dep-airq" data-state="none">Powietrze GIOŚ: {d ? "brak stacji z odczytem w 30 km" : "niedostępne"}</p>;
  const { s, m } = st;
  return <p className="small" data-testid="dep-airq" data-state="ok">
    <span className="dep-aq" style={{ background: s.idx != null ? AQ_COLORS[Math.min(5, s.idx)] : "#8b93a1" }} aria-hidden />
    Powietrze (GIOŚ): <b>{s.cat ?? "brak indeksu ogólnego"}</b>{Object.keys(s.per).length ? ` — ${perText(s.per, d!.skala)}` : ""}
    <span className="muted"> · stacja {s.name}, {fmtM(m)} {dir8(bearing(lat, lon, s.lat, s.lon))}, dane z {aqTime(s.at)}. Odczyt stacji, nie pomiar w miejscu — przy dymie i zdarzeniu chemicznym tylko tło.</span></p>;
}

/** Statki powietrzne w 10 km (ADS-B, jedno zapytanie przy otwarciu karty). */
function AirNear({ lat, lon }: { lat: number; lon: number }) {
  const [d, setD] = useState<AcData | null | undefined>(undefined);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { let a = true; fetchAircraft(lat, lon, 6).then((x) => a && setD(x)).catch((e) => { if (a) { setD(null); setErr(String(e?.message || e)); } }); return () => { a = false; }; }, [lat, lon]);
  if (d === undefined) return <li className="muted" data-testid="dep-air" data-state="wait">Statki powietrzne w 10 km: wczytywanie…</li>;
  if (!d) return <li className="muted" data-testid="dep-air" data-state="none">Statki powietrzne (ADS-B): niedostępne{err && !navigator.onLine ? " bez sieci" : ""}</li>;
  const near = d.ac.map((a) => ({ a, km: kmTo(lat, lon, a) })).filter((x) => x.km <= 10).sort((x, y) => x.km - y.km);
  const sp = near.filter((x) => acKind(x.a) !== "other");
  return <li data-testid="dep-air" data-state="ok">Statki powietrzne w 10 km (ADS-B {new Date(d.t).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}): {near.length
    ? <>{near.length}{sp.length ? <> — {sp.slice(0, 3).map((x) => `${AC_KINDS[acKind(x.a)].label.split(" (")[0]} ${acName(x.a)}, ${x.km.toFixed(1).replace(".", ",")} km, ${acAlt(x.a)}`).join("; ")}</> : " (bez LPR i śmigłowców)"}</>
    : "brak w zasięgu odbiorników"}<span className="muted"> · ADSB.lol (ODbL); nisko lecące śmigłowce bywają niewidoczne</span></li>;
}

/** Wyłączenia prądu: punkt w obszarze wyłączenia albo najbliższe do 2 km (założenie) — PGE i Tauron, źródło nieoficjalne. */
export const POWER_NEAR_M = 2000;
function PowerLine({ lat, lon }: { lat: number; lon: number }) {
  const [d, setD] = useState<OutData | null | undefined>(undefined);
  useEffect(() => { let a = true; loadOutages().then((x) => a && setD(x)); return () => { a = false; }; }, [lat, lon]);
  if (d === undefined) return <p className="small muted" data-testid="dep-power" data-state="wait">Prąd (OSD): wczytywanie…</p>;
  if (!d) return <p className="small muted" data-testid="dep-power" data-state="none">Prąd (OSD): mapy wyłączeń niedostępne{!navigator.onLine ? " bez sieci" : ""}</p>;
  const hits = d.o.map((o) => ({ o, inside: !!o.poly && inPoly(lon, lat, o.poly), m: distM(lat, lon, o.lat, o.lon) }))
    .filter((x) => x.inside || x.m <= POWER_NEAR_M).sort((a, b) => Number(b.inside) - Number(a.inside) || a.m - b.m).slice(0, 2);
  const miss = Object.entries(d.op).filter(([, v]) => !v.startsWith("ok")).map(([k]) => k);
  const note = <span className="muted"> · mapy wyłączeń PGE i Tauron (nieoficjalne){miss.length ? `; bez danych: ${miss.join(", ")}` : ""}</span>;
  if (!hits.length) return <p className="small" data-testid="dep-power" data-state="ok">Prąd (OSD): brak zgłoszonych wyłączeń w {fmtM(POWER_NEAR_M)} (teraz + {d.okno_h ?? 48} h){note}</p>;
  return <div className="small" data-testid="dep-power" data-state="hit"><ul className="dep-list plain">{hits.map(({ o, inside, m }) =>
    <li key={o.id}><b>{outLabel(o)}{outNow(o) ? " — trwa" : ""}</b> ({o.src}) {inside ? <b>— punkt w obszarze</b> : <>— {fmtM(m)} {dir8(bearing(lat, lon, o.lat, o.lon))}</>}
      {" · "}{outWhen(o)}{o.d && <span className="muted"> · {o.d.length > 90 ? o.d.slice(0, 89) + "…" : o.d}</span>}</li>)}</ul>
    <span className="muted">Bez prądu: windy, pompy, oświetlenie, zasilanie urządzeń medycznych w domach.</span>{note}</div>;
}

/** Śnieg na gruncie w punkcie (ECMWF) i — gdy w miejscu jest hala — przesiew dachu względem s_k strefy 1 (założenie). */
function SnowLine({ lat, lon, kinds }: { lat: number; lon: number; kinds: string[] }) {
  const [d, setD] = useState<SnowData | null | undefined>(undefined);
  useEffect(() => { let a = true; loadSnow().then((x) => a && setD(x)); return () => { a = false; }; }, [lat, lon]);
  const v = snowAt(d, lat, lon);
  if (d === undefined || !d || !v || v.max < 0.05) return null;
  const hall = kinds.find((k) => SNOW_HALLS[k]);
  return <p className="small" data-testid="dep-snow" data-state={hall && v.ratio >= SNOW_WARN ? "hall" : "ok"}>
    Śnieg na gruncie (ECMWF): {snowText(d, v)}{hall && v.ratio >= SNOW_WARN ? <b> — {SNOW_HALLS[hall]} w miejscu: rozważ kontrolę dachu przed wejściem</b> : ""}
    <span className="muted"> · założenie: s_k {String(d.sk).replace(".", ",")} kN/m² (strefa 1), bez zasp; sprawdź strefę i projekt budynku</span></p>;
}

function AidLine({ a, kind }: { a: DepAid; kind: "sor" | "lpr" }) {
  return <li data-aid={kind}><b>{a.name}</b> — {km(a.km)} {dir8(a.brg)}
    {kind === "lpr" && <> · lot ok. {a.min} min · {a.onDuty ? (a.h24 ? "dyżur całodobowy" : "dyżur teraz (7–20)") : <b>teraz bez dyżuru</b>}</>}
    {a.note && <span className="muted"> ({a.note})</span>}</li>;
}

function RouteBlock({ d }: { d: Departure }) {
  const r = d.route;
  if (r === undefined || (r === null && !d.reach.psp.length)) return null;
  if (r === null) return <p className="small muted" data-testid="dep-route" data-state="wait">Trasa z najbliższej JRG: liczę (graf dróg województwa)…</p>;
  if (r.error || r.time_s == null) return <p className="small" data-testid="dep-route" data-state="none">Trasa{r.from ? ` z ${short(r.from)}` : ""}: <span className="muted">{r.error || "brak"}</span></p>;
  return (
    <div className="dep-route" data-testid="dep-route" data-state="ok">
      <p>Trasa z <b>{short(r.from)}</b> (wóz ciężki): <b>{(r.length_m! / 1000).toFixed(1).replace(".", ",")} km, ok. {Math.round(r.time_s / 60)} min</b></p>
      {r.warnings.length > 0 ? <ul className="dep-list plain small">{r.warnings.map((w) => <li key={w} className="warn">⚠ {w}</li>)}</ul>
        : <p className="small">Bez brodów, dróg gruntowych i mostów z limitem na trasie (wg OSM).</p>}
      <p className="small muted">Trasa omija odcinki z limitem tonażu / wysokości poniżej wozu ciężkiego (OSM maxweight / maxheight — oznaczenia niepełne).
        {r.via === "demo" ? ` Liczone w przeglądarce (${r.graph}).` : ""} Na mapie — linia przerywana.</p>
    </div>
  );
}

export function DepartureBody({ d, sample }: { d: Departure; sample?: boolean }) {
  const w = d.where, wt = d.water, rc = d.reach;
  const danger = d.near.filter((h) => DANGER_KINDS.has(h.r.kind)).length;
  return (
    <div className="dep-body">
      {d.exercise && <div className="print-label">ĆWICZENIE — dane syntetyczne</div>}
      {d.failed.length > 0 && <p className="small err" role="status">Niedostępne: {d.failed.join(", ")}.</p>}
      <Sec id="gdzie" n={1} title="Gdzie" basis={d.basis.where}>
        <p className="dep-big">{w.address || <span className="muted">adres: brak w źródłach (podaje dyżurny)</span>}</p>
        <p>{[w.gmina ? `gm. ${w.gmina}` : null, w.powiat, w.woj].filter(Boolean).join(" · ") || <span className="muted">obszar: brak w źródłach</span>}</p>
        {(w.parcel || w.adminFrom === "h3") && <p className="small muted">{w.parcel ? `${w.parcel} (ULDK)` : "gmina wg komórki ~36 km² — przy granicy sprawdź (ULDK niedostępne)"}</p>}
        {w.kppsp && <p className="small">Teren: {w.kppsp}</p>}
        <p className="small mono">WGS84 {d.lat.toFixed(6)}, {d.lon.toFixed(6)} · PUWG 1992 x {w.x92.toFixed(0)} y {w.y92.toFixed(0)}</p>
        <p className="small no-print"><a href={`https://www.google.com/maps/dir/?api=1&destination=${d.lat.toFixed(6)},${d.lon.toFixed(6)}`} target="_blank" rel="noreferrer">Nawigacja (Google)</a>
          {" · "}<a href={`geo:${d.lat.toFixed(6)},${d.lon.toFixed(6)}`}>geo: (telefon)</a>
          {" · "}<a href={`https://www.openstreetmap.org/directions?to=${d.lat.toFixed(6)}%2C${d.lon.toFixed(6)}`} target="_blank" rel="noreferrer">OSM</a></p>
      </Sec>

      <Sec id="obiekt" n={2} title="Obiekt w miejscu" basis={d.basis.here} labels={["założenie"]}>
        {d.here.length ? <ul className="dep-list">{d.here.map((h) => <ObjLine key={h.r.key} h={h} />)}</ul>
          : <p>Brak obiektu z katalogu PSP w obrysie ani w {HERE_M} m <span className="muted">— zwykły budynek, teren otwarty albo obiekt spoza źródeł.</span></p>}
        {d.opCard && <div className="dep-op small"><b>Karta operacyjna: {d.opCard.name}</b> ({d.opCard.distance_m} m)
          {d.opCard.floors != null && <> · {d.opCard.floors} kond.</>}{d.opCard.persons != null && <> · ludzie: {d.opCard.persons}</>}
          {d.opCard.access && <div>Dojazd: {d.opCard.access}</div>}{d.opCard.cutoffs && <div>Wyłączniki: {d.opCard.cutoffs}</div>}
          {d.opCard.hazards && <div>Zagrożenia: {d.opCard.hazards}</div>}{d.opCard.substances?.length ? <div>Substancje: {d.opCard.substances.join(", ")}</div> : null}</div>}
      </Sec>

      <Sec id="sasiedztwo" n={3} title={`W promieniu ${NEAR_M} m: niebezpieczne i ludzie`} basis={d.basis.near} labels={["założenie"]}>
        {d.near.length ? <>
          <p className="small">{danger ? <b>{danger} obiekt(y) niebezpieczne</b> : "Bez obiektów niebezpiecznych"} · {d.near.length - danger} z ludźmi
            {d.nearCount > d.near.length ? ` · pokazano ${d.near.length} z ${d.nearCount}` : ""} · numery jak na mapie</p>
          <ul className="dep-list">{d.near.map((h, k) => <ObjLine key={h.r.key} h={h} no={k + 1} />)}</ul></>
          : <p>Brak obiektów niebezpiecznych i obiektów z ludźmi z katalogu PSP w {NEAR_M} m.</p>}
        {d.seveso.length > 0 && <p className="small">Seveso (obraz taktyczny): {d.seveso.map((s) => `${s.name || s.label} ${fmtM(s.m)}`).join("; ")}</p>}
      </Sec>

      <Sec id="woda" n={4} title="Woda" basis={d.basis.water} labels={["dane niekompletne"]}>
        <ul className="dep-list plain">
          <li>Hydrant: {wt.hydrantM != null ? <b>{fmtM(wt.hydrantM)}</b> : <span className="muted">brak w źródłach dla tego punktu</span>}
            {wt.hydrants200 != null && <> · w 200 m: {wt.hydrants200}</>}
            {wt.hydrantFrom && <span className="muted small"> (od obiektu: {wt.hydrantFrom.toLowerCase()})</span>}
            {wt.hydrantM == null && wt.cellHydrants != null && <span className="small muted"> · w komórce ~36 km²: {wt.cellHydrants} hydrantów w OSM</span>}</li>
          {wt.tac.map((x, k) => <li key={k}>Punkt czerpania (zdarzenie): {x.kind}{x.name ? ` „${x.name}”` : ""} — <b>{fmtM(x.m)}</b></li>)}
          <li>Zbiornik ppoż.: {wt.point ? <><b>{fmtM(wt.point.m)} {dir8(wt.point.brg)}</b>{wt.point.r.name ? ` — ${wt.point.r.name}` : ""}</>
            : <span className="muted">brak w {fmtM(WATER_POINT_M)}</span>}</li>
          <li>Woda powierzchniowa: {wt.surface ? <><b>{wt.surface.inside ? "punkt na wodzie" : `${fmtM(wt.surface.m)} ${dir8(wt.surface.brg)}`}</b> — {wt.surface.name || wt.surface.kind}
            {wt.surface.name ? <span className="muted"> ({wt.surface.kind})</span> : null}</>
            : wt.tilesOk ? <span className="muted">brak rzeki / jeziora w ok. 10 km</span> : <span className="muted">kafle wód niedostępne</span>}
            {wt.surfaceAny && wt.surface && wt.surfaceAny !== wt.surface && wt.surfaceAny.m < wt.surface.m &&
              <div className="small muted">bliżej: {wt.surfaceAny.name || wt.surfaceAny.kind} {fmtM(wt.surfaceAny.m)} {dir8(wt.surfaceAny.brg)} — może okresowo wysychać</div>}</li>
        </ul>
        <p className="small muted">Hydranty z OSM — bez wydajności i stanu. Dostęp do wody powierzchniowej (brzeg, podjazd) sprawdź na miejscu.</p>
      </Sec>

      <Sec id="dojazd" n={5} title="Dojazd i siły" basis={d.basis.reach} labels={sample ? ["dane przykładowe"] : undefined}>
        {rc.dispatches.length > 0 && <ul className="dep-list plain">{rc.dispatches.map((x, k) => <li key={k}><b>{short(x.name)}</b> — {x.status}
          {x.onscene ? " (na miejscu)" : x.minutes != null ? `, dojazd ok. ${Math.round(x.minutes)} min` : ""}</li>)}</ul>}
        {rc.tPsp != null ? <p>Najbliższa JRG PSP: <b>ok. {Math.round(rc.tPsp)} min</b> · OSP: {rc.tOsp != null ? `ok. ${Math.round(rc.tOsp)} min` : "—"}
          {rc.n20 != null && <> · JRG PSP w 20 min: {rc.n20}</>}</p> : <p className="muted">Dojazd z modelu: brak w źródłach dla tej komórki.</p>}
        {rc.psp.length > 0 && <ul className="dep-list plain small">{rc.psp.map((u, k) => <li key={k}>{short(u.name)} — {Math.round(u.minutes)} min{u.status ? ` · ${u.status}` : ""}
          {Object.keys(u.equipment).length > 0 && <span className="muted"> · {Object.entries(u.equipment).map(([t, n]) => `${t}×${n}`).join(" ")}</span>}</li>)}</ul>}
        <RouteBlock d={d} />
        <p className="small muted">Czasy z modelu sieci drogowej (średnie prędkości), bez korków i zamknięć.</p>
        <h4 className="dep-h4">Pomoc medyczna</h4>
        <ul className="dep-list plain small" data-testid="dep-aid">
          {d.sor.length ? d.sor.map((a) => <AidLine key={a.name} a={a} kind="sor" />) : <li className="muted">SOR: brak w źródłach</li>}
          {d.lpr.map((a) => <AidLine key={a.name} a={a} kind="lpr" />)}
          <AirNear lat={d.lat} lon={d.lon} />
        </ul>
        {d.sorNote && <p className="small muted">{d.sorNote}. LPR: odległość w linii prostej, czas lotu — założenie {LPR_KMH} km/h; dysponuje dyspozytor medyczny.</p>}
        <BasisView basis={d.basis.aid || []} labels={["założenie", "dane niekompletne"]} />
      </Sec>

      <Sec id="warunki" n={6} title="Wiatr — dokąd idzie dym" basis={d.basis.wind}>
        {d.wind ? <>
          <p className="dep-big">{Math.round(d.wind.kmh)} km/h z {dir8(d.wind.from)} ({deg(d.wind.from)}){d.wind.gust != null && <>, porywy {Math.round(d.wind.gust)} km/h</>}</p>
          <p className="dep-wind"><span className="dep-arrow" style={{ transform: `rotate(${downwind(d.wind.from)}deg)` }} aria-hidden>↑</span>
            Dym i gaz idą na <b>{dir8pl(downwind(d.wind.from))}</b> — podjazd i SD od strony nawietrznej ({dir8(d.wind.from)}).</p>
          {d.wind.t60 && <p className="small">Za ok. 1 h: {Math.round(d.wind.t60.kmh)} km/h z {dir8(d.wind.t60.from)}
            {Math.abs(((d.wind.t60.from - d.wind.from + 540) % 360) - 180) >= 45 ? <b> — zmiana kierunku ≥ 45°</b> : ""}</p>}
        </> : <p className="muted">{d.windNote || "Wiatr: brak w źródłach"}</p>}
        <AirQuality lat={d.lat} lon={d.lon} />
      </Sec>

      <Sec id="zagrozenia" n={7} title="Zagrożenia i ostrzeżenia (prognoza 72 h)" basis={d.basis.hazards}>
        {d.hazards.length ? <ul className="dep-list plain">{d.hazards.map((h, k) => <li key={k}><span className={`chip lvl-chip lvl-${h.level}`}>{LEVEL_NAMES[h.level]}</span>{" "}
          <b>{h.name}</b> <span className="muted">· {h.date}</span>{h.reasons?.length ? <div className="small">{h.reasons.slice(0, 3).join("; ")}</div> : null}</li>)}</ul>
          : <p className="muted">Brak zagrożeń w komórce w horyzoncie prognozy.</p>}
        <PowerLine lat={d.lat} lon={d.lon} />
        <SnowLine lat={d.lat} lon={d.lon} kinds={d.here.map((h) => h.r.kind)} />
      </Sec>

      <Sec id="historia" n={8} title="Co tu się zwykle dzieje (gmina)" basis={d.basis.ksrg || []}>
        {d.ksrg ? <>
          <p className="small">Interwencje KSRG w gminie, średnio na rok ({d.ksrg.lata[0]}–{d.ksrg.lata[1]}):</p>
          <ul className="dep-list plain dep-ksrg" data-testid="dep-ksrg">{d.ksrg.rows.map((r) => <li key={r.kind} data-kind={r.kind}>
            <b>{r.perYear < 10 ? r.perYear.toFixed(1).replace(".", ",") : Math.round(r.perYear)}</b> — {r.label}</li>)}</ul>
          {(d.ksrg.peakP != null || d.ksrg.peakMZ != null) && <p className="small">Najwięcej:
            {d.ksrg.peakP != null && <> pożarów — <b>{monthName(d.ksrg.peakP)}</b></>}{d.ksrg.peakP != null && d.ksrg.peakMZ != null && ";"}
            {d.ksrg.peakMZ != null && <> miejscowych zagrożeń — <b>{monthName(d.ksrg.peakMZ)}</b></>}</p>}
        </> : <p className="muted">Historia interwencji: brak w źródłach dla tej gminy.</p>}
      </Sec>

      <Sec id="braki" n={9} title="Czego karta nie wie">
        <ul className="dep-list plain small">{d.unknown.map((u) => <li key={u.what}><b>{u.what}</b> — {u.why}</li>)}</ul>
      </Sec>
      <p className="small muted">Karta złożona automatycznie {new Date(d.made).toLocaleString("pl-PL")} z danych systemu; wspiera decyzję, nie zastępuje rozpoznania.</p>
    </div>
  );
}

export default function DepartureCard({ dep, err, loading, onClose, onShow, link, mapImage, sample }: {
  dep: Departure | null; err?: string | null; loading?: boolean; onClose: () => void; onShow?: () => void; link?: string;
  mapImage?: () => string | null; sample?: boolean;
}) {
  const [print, setPrint] = useState<string | null | false>(false);
  const [msg, setMsg] = useState<string | null>(null);
  const cabin = useCabin(), online = useOnline();
  const [talk, setTalk] = useState<(() => void) | null>(null);
  const read = async () => {
    if (talk) { talk(); setTalk(null); return; }
    if (!dep) return;
    const r = await speak(speechText(dep));
    if (!r.ok) { setMsg(`Czytanie niedostępne: ${r.why}.`); return; }
    setTalk(() => r.stop);
  };
  useEffect(() => () => { if (typeof speechSynthesis !== "undefined") speechSynthesis.cancel(); }, []);
  const off = dep && !online ? areaFor(dep.lat, dep.lon) : null;
  const copy = async (t: string, what: string) => {
    try { await navigator.clipboard.writeText(t); setMsg(`${what} skopiowany do schowka.`); }
    catch { setMsg(`Nie udało się skopiować — zaznacz tekst ręcznie.`); }
  };
  useEffect(() => { setMsg(null); }, [dep]);
  return (
    <aside className="plan-panel dep-panel" role="complementary" aria-label="Karta wyjazdowa" data-testid="dep-panel">
      <div className="plan-head">
        <span className="eyebrow">Karta wyjazdowa · pierwsze 60 sekund{dep?.exercise ? " · ĆWICZENIE" : ""}</span>
        <button className="icon" onClick={onClose} aria-label="Zamknij kartę wyjazdową"><Close /></button>
      </div>
      {loading && <p className="small muted" role="status">Składam kartę z danych (obiekty województwa, komórka Delty, wody, wiatr)…</p>}
      {err && <p className="small err" role="alert">{err}</p>}
      {dep && <>
        <h2 className="plan-title">{dep.title}</h2>
        <div className="plan-actions no-print">
          {onShow && <button className="btn small" onClick={onShow}>Pokaż na mapie</button>}
          <button className="btn small" data-testid="dep-copy" onClick={() => copy(dep.radio, "Tekst do radia / SMS")}>Kopiuj tekst</button>
          {link && <button className="btn small" onClick={() => copy(link, "Link do karty")}>Link na tablet</button>}
          <button className="btn small" data-testid="dep-print" onClick={() => setPrint(mapImage?.() ?? null)}>Drukuj / PDF</button>
          <button className={`btn small${cabin.on ? " on" : ""}`} data-testid="dep-cabin" aria-pressed={cabin.on}
            onClick={() => setCabin({ on: !cabin.on })}>Tryb kabiny</button>
          {cabin.on && <button className={`btn small${cabin.night ? " on" : ""}`} data-testid="dep-night" aria-pressed={cabin.night}
            onClick={() => setCabin({ night: !cabin.night })}>Noc</button>}
          <button className="btn small" data-testid="dep-read" onClick={read}>{talk ? "Zatrzymaj czytanie" : "Przeczytaj kartę"}</button>
        </div>
        {!online && <p className="small dep-offline" role="status" data-testid="dep-offline">Offline — karta z pamięci urządzenia
          {off ? ` (okolica zapisana ${new Date(off.date).toLocaleString("pl-PL")})` : " (ta okolica nie była zapisana — część danych może nie być dostępna)"}.
          Wiatr i działka wymagają sieci.</p>}
        <OfflineBox lat={dep.lat} lon={dep.lon} online={online} />
        {msg && <p className="small" role="status">{msg}</p>}
        <details className="dep-radio"><summary>Tekst do radia / SMS</summary><pre data-testid="dep-radio">{dep.radio}</pre></details>
        <DepartureBody d={dep} sample={sample} />
      </>}
      {dep && print !== false && <DeparturePrint d={dep} map={print} sample={sample} onClose={() => setPrint(false)} />}
    </aside>
  );
}

function DeparturePrint({ d, map, sample, onClose }: { d: Departure; map: string | null; sample?: boolean; onClose: () => void }) {
  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <article className="print-page dep-print" data-testid="dep-print-page">
        <header>
          <div className="eyebrow">Pożoga · karta wyjazdowa</div>
          <h1>{d.title}</h1>
        </header>
        {map && <figure><img src={map} alt="Mapa w chwili wydruku" /><figcaption>Czerwony punkt — miejsce; przerywany okrąg — {NEAR_M} m; numery jak w punkcie 3; niebieskie — woda.</figcaption></figure>}
        <pre className="dep-radio-print">{d.radio}</pre>
        <DepartureBody d={d} sample={sample} />
        <footer className="small">Wydrukowano {new Date().toLocaleString("pl-PL")}. Karta wspiera decyzję, nie zastępuje rozpoznania.</footer>
      </article>
    </div>,
    document.body,
  );
}
