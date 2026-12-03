import React, { useEffect, useMemo, useRef, useState } from "react";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { get, fmt, RISK_COLORS, LEVEL_ALPHA } from "./api";
import { useApp } from "./context";
import { LEVEL_NAMES } from "./ui";
import { levelColor, q } from "./Delta";
import SituationMap, { type MapApi } from "./map/SituationMap";
import { useMinLevel, setMinLevel } from "./map/catalog";

/** Karty Pulpitu dodane z jedną mapą: ostrzeżenia i wodowskazy, obiekty wrażliwe, mini-mapa obszaru. */

const HYDRO_LABEL = ["", "", "blisko ostrzegawczego, rośnie", "powyżej ostrzegawczego", "powyżej alarmowego"];
const CHILD: Record<string, string | null> = { pl: "woj", woj: "kppsp", kppsp: "gmi", gmi: null };

export function WarnCard({ d, level, onMap }: { d: any; level: string; onMap: () => void }) {
  const w = d.warnings, h = d.hydro;
  if (!w || !h) return null;
  const wodow = h.alarm + h.warn;
  return (
    <section className="card warn-card">
      <div className="card-head"><h2>Ostrzeżenia i wody</h2><span className="small muted">IMGW-PIB</span></div>
      {w.total === 0 ? <p className="small">Brak obowiązujących ostrzeżeń dla {level === "pl" ? "kraju" : "tego obszaru"}.</p> : (
        <ul className="plain warn-items">
          {w.items.map((x: any, i: number) => (
            <li key={i}>
              <span className={`chip lvl-chip lvl-${x.level > 0 ? Math.min(4, x.level + 1) : 1}`}>{x.level > 0 ? `st. ${x.level}` : "info"}</span>
              <b>{x.event}</b>{x.synthetic && <span className="muted"> (ćwiczenie)</span>}
              <div className="small muted">{x.source === "hydro" ? "hydrologiczne" : "meteorologiczne"}{level === "pl" ? ` · ${x.n_areas} obsz.` : ""} · do {x.valid_to ?? "odwołania"}</div>
            </li>
          ))}
        </ul>
      )}
      <h4>Wodowskazy {level === "pl" ? "" : "w obszarze i obok"}</h4>
      {h.items.length === 0 ? <p className="small">Stany wód poniżej ostrzegawczych.</p> : (
        <>
          <p className="small">{[h.alarm > 0 && <b key="a" className="txt-critical">{h.alarm} powyżej alarmowego</b>,
            h.warn > 0 && <b key="w">{h.warn} powyżej ostrzegawczego</b>, h.rising > 0 && <span key="r">{h.rising} rośnie blisko ostrzegawczego</span>]
            .filter(Boolean).flatMap((x, i) => (i ? [" · ", x] : [x]))}</p>
          <ul className="plain small">
            {h.items.slice(0, wodow > 6 ? 6 : 8).map((x: any) => (
              <li key={x.id}><i className="lvl-dot" style={{ background: RISK_COLORS[x.level], width: 9, height: 9, marginRight: 4 }} /> <b>{x.name}</b>{x.river ? ` (${x.river})` : ""} — {fmt(x.level_cm)} cm · <span className="muted">{HYDRO_LABEL[x.level]}</span></li>
            ))}
          </ul>
        </>
      )}
      <button className="link" onClick={onMap}>ostrzeżenia i wodowskazy na mapie →</button>
    </section>
  );
}

export function VulnerableCard({ v, level, onPick }: { v: any; level: string; onPick: (id: string) => void }) {
  const [all, setAll] = useState(false);
  const total = v.kinds.reduce((a: number, k: any) => a + k.n, 0);
  const items = all ? v.items : v.items.filter((r: any) => r.hazard || r.q1).slice(0, 12);
  return (
    <section className="card">
      <div className="card-head"><h2>Obiekty wrażliwe</h2><span className="small muted">{fmt(total)} na terenie · OSM</span></div>
      <table className="table small vuln"><thead><tr><th>rodzaj</th><th>razem</th><th>w strefie Q 1%</th><th>zagrożenie 72 h</th></tr></thead>
        <tbody>{v.kinds.map((k: any) => (
          <tr key={k.kind}><td>{k.label}{k.sor ? <span className="muted"> · {k.sor} z SOR</span> : ""}</td><td>{fmt(k.n)}</td>
            <td>{k.in_q1 ? <b>{fmt(k.in_q1)}</b> : <span className="muted">0</span>}</td><td>{k.in_hazard ? <b>{fmt(k.in_hazard)}</b> : <span className="muted">0</span>}</td></tr>
        ))}</tbody>
      </table>
      {v.flagged === 0 && <p className="small">Żaden obiekt wrażliwy nie leży w strefie zalewowej Q 1% ani w komórce z zagrożeniem ≥ wysokie.</p>}
      {items.length > 0 && (
        <ul className="plain small">
          {items.map((r: any) => (
            <li key={r.id}><button className="link" style={{ padding: 0 }} onClick={() => onPick(r.id)}>{r.name || r.label}</button>
              <span className="muted"> · {r.label}{r.sor ? " (SOR)" : ""}{r.q1 ? " · strefa Q 1%" : ""}{r.hazard ? ` · ${r.hazard.toLowerCase()} ≥ wysokie` : ""}</span></li>
          ))}
        </ul>
      )}
      {level === "gmi" && v.items.length > v.flagged && (
        <button className="link" onClick={() => setAll(!all)}>{all ? "tylko zagrożone" : `pokaż wszystkie (${v.items.length}${v.items.length >= 60 ? "+" : ""})`}</button>
      )}
      <p className="small muted">Dane społecznościowe OpenStreetMap — kompletność zależy od kategorii; to nie urzędowy wykaz.</p>
    </section>
  );
}

/** Mini-mapa obszaru: najwyższy poziom zagrożenia w 72 h w komórkach obszaru; klik w heks → pulpit szczebla niżej. */
export function MiniMap({ d, apiRef }: { d: any; apiRef?: React.MutableRefObject<MapApi | null> }) {
  const { area, scenario, go } = useApp();
  const minLevel = useMinLevel();
  const [all, setCells] = useState<any[]>([]);
  const cells = useMemo(() => all.filter((c) => c.l >= minLevel), [all, minLevel]);
  const tipRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    Promise.all([0, 1, 2, 3].map((k) => get(q("/api/delta/hazards", { k, scenario })).catch(() => [])))
      .then((days) => {
        const mx: Record<string, number> = {};
        days.forEach((rows: any[]) => rows.forEach((c) => { mx[c.h3] = Math.max(mx[c.h3] ?? 0, c.mx); }));
        const own = d.cells ? new Set<string>(d.cells) : null;
        live && setCells(Object.entries(mx).filter(([h, l]) => l >= 2 && (!own || own.has(h))).map(([h3, l]) => ({ h3, l })));
      });
    return () => { live = false; };
  }, [scenario, d.area.id]);
  const child = CHILD[area.level];
  const layers = useMemo(() => [new H3HexagonLayer({
    id: "mini-hz", data: cells, getHexagon: (c: any) => c.h3, extruded: false, stroked: false, pickable: true,
    getFillColor: (c: any) => levelColor(c.l, LEVEL_ALPHA[c.l] + 20),
    onHover: (i: any) => {
      const el = tipRef.current; if (!el) return;
      if (!i.object) { el.style.display = "none"; return; }
      el.innerHTML = `<b>${LEVEL_NAMES[i.object.l]}</b> (najwyższy w 72 h)<br/><span class="muted">${child ? "kliknij: pulpit niżej" : "kliknij: mapa"}</span>`;
      el.style.display = "block"; el.style.left = `${i.x + 12}px`; el.style.top = `${i.y + 12}px`;
    },
    onClick: (i: any) => {
      if (!i.object) return;
      if (!child) { go("mapa"); return; }
      get(`/api/area/at/${i.object.h3}`).then((us: any[]) => {
        const u = us.find((x) => x.level === child);
        if (u) go("pulpit", { area: u.id });
      }).catch(() => undefined);
    },
  })], [cells, child]);
  const n = (l: number) => all.filter((c) => c.l === l).length;
  return (
    <section className="card mini-map-card">
      <div className="card-head"><h2>Mapa obszaru</h2><span className="small muted">najwyższy poziom w 72 h</span></div>
      <div className="mini-map">
        <SituationMap compact layers={layers} area={area} tipRef={tipRef} apiRef={apiRef} />
      </div>
      <div className="mini-legend small">
        {[4, 3].map((l) => <span key={l}><i style={{ background: `rgb(${levelColor(l).slice(0, 3).join(",")})` }} />{LEVEL_NAMES[l]}: {n(l)}</span>)}
        {minLevel > 2
          ? <span className="muted">umiarkowane: {n(2)} (ukryte) <button className="link" style={{ padding: 0 }} onClick={() => setMinLevel(2)}>pokaż</button></span>
          : <span><i style={{ background: `rgb(${levelColor(2).slice(0, 3).join(",")})` }} />{LEVEL_NAMES[2]}: {n(2)} <button className="link" style={{ padding: 0 }} onClick={() => setMinLevel(3)}>ukryj</button></span>}
      </div>
      <p className="small muted">{child ? "Kliknij komórkę, by otworzyć pulpit " + ({ woj: "województwa", kppsp: "komendy", gmi: "gminy" } as any)[child] + "." : ""}
        {" "}<button className="link" style={{ padding: 0 }} onClick={() => go("mapa")}>Otwórz pełną mapę →</button></p>
    </section>
  );
}

