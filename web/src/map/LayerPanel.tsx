import { OBS_RGB } from "./layers/observed";
import { RAIN_BINS_H, RAIN_COLORS, RAIN_HOURS } from "./layers/radar24";
import React, { useState } from "react";
import { fmt, LC_COLORS, LC_LABELS, RISK_COLORS, RISK_NAMES, PROB_BINS, PROB_COLORS } from "../api";
import { SECTOR_COLOR, type Kind } from "../Infra";
import { STATUS_CLASS, STATUS_RGB } from "../Delta";
import { HzIcon, Info, Close, Chevron } from "../icons";
import { GROUPS, BOUNDS, PRESETS, setMinLevel } from "./catalog";

/** Lewa szuflada mapy: warstwy w grupach (z opisem źródła), filtr zagrożenia, okno pożarów, infrastruktura wg sektorów,
 *  granice i legenda tylko dla włączonych warstw. */
/** Notka „jak czytać” schowana pod ⓘ — panel pokazuje pola, nie akapity. */
function Note({ children }: { children: React.ReactNode }) {
  return <details className="lp-note"><summary><Info /> jak czytać</summary><div className="small muted">{children}</div></details>;
}

export default function LayerPanel({ on, toggle, setBounds, reset, hazard, setHazard, preset, applyPreset, minLevel = 3, summary, windowDays, setWindowDays, infra, onlyQ1, setOnlyQ1,
  onlyHot, setOnlyHot, onClose, rainH = 24, setRainH }: {
  on: Set<string>; toggle: (ids: string[], v: boolean) => void; setBounds: (b: string) => void; reset: () => void;
  hazard: string; setHazard: (h: string) => void; preset: string | null; applyPreset: (id: string) => void; minLevel?: number; summary: any; windowDays: number; setWindowDays: (n: number) => void;
  infra: { kinds: Kind[]; sectors: string[]; source?: string } | null; onlyQ1: boolean; setOnlyQ1: (v: boolean) => void;
  onlyHot: boolean; setOnlyHot: (v: boolean) => void; onClose: () => void; rainH?: number; setRainH?: (h: number) => void;
}) {
  const rainBins = RAIN_BINS_H[rainH] || RAIN_BINS_H[24];
  const [openSector, setOpenSector] = useState<string | null>(null);
  const boundsOn = [...on].find((x) => x.startsWith("bounds:"))?.slice(7) ?? "none";
  const infraOn = [...on].some((x) => x.startsWith("infra:"));
  const showLvl = on.has("hz"), showRisk = on.has("risk") || on.has("fwi");

  return (
    <aside className="panel left layer-panel" aria-label="Warstwy mapy">
      <div className="lp-head">
        <div><div className="eyebrow">mapa sytuacyjna</div><h3>Warstwy</h3></div>
        <div>
          <button className="link small" onClick={reset} title="Przywróć warstwy domyślne">domyślne</button>
          <button className="icon lp-close" onClick={onClose} aria-label="Zwiń warstwy"><Close /></button>
        </div>
      </div>
      <div className="lp-presets" role="group" aria-label="Zestawy warstw">
        {PRESETS.map((p) => <button key={p.id} className={preset === p.id ? "on" : ""} aria-pressed={preset === p.id} title={p.hint} onClick={() => applyPreset(p.id)}>{p.label}</button>)}
      </div>

      {GROUPS.filter((g) => g.id !== "infra").map((g) => (
        <section key={g.id} className="lp-group">
          <h4>{g.label}</h4>
          {g.layers.map((l) => (
            <React.Fragment key={l.id}>
              <label className="toggle" title={[l.hint, l.source && `źródło: ${l.source}`].filter(Boolean).join(" · ")}>
                <input type="checkbox" checked={on.has(l.id)} onChange={() => toggle([l.id], !on.has(l.id))} /><span>{l.label}</span>
              </label>
              {l.id === "hz" && on.has("hz") && (
                <label className="toggle small lp-min">
                  <input type="checkbox" checked={minLevel <= 2} onChange={() => setMinLevel(minLevel <= 2 ? 3 : 2)} />
                  <span>pokaż też poziom umiarkowany</span>
                </label>
              )}
            </React.Fragment>
          ))}
          {g.id === "hazards" && on.has("hz") && (
            <div className="hz-filter">
              <button className={hazard === "all" ? "on" : ""} onClick={() => setHazard("all")}>wszystkie</button>
              {(summary?.hazards || []).map((h: any) => (
                <button key={h.hazard} className={hazard === h.hazard ? "on" : ""} onClick={() => setHazard(h.hazard)}
                  title={h.cells_2plus ? `${fmt(h.cells_2plus)} kom. ≥ umiarkowane · szczyt ${h.peak_date?.slice(5)}` : "brak zagrożenia ≥ umiarkowane"}>
                  <HzIcon hazard={h.hazard} /> {h.name.split(" ")[0].replace(",", "")} <i style={{ background: RISK_COLORS[h.max_level] }} />
                </button>
              ))}
            </div>
          )}
          {g.id === "water" && on.has("observed") && <Note>Heksy: komórki z zalewem w oknie obserwacji (~4 dni). Od przybliżenia 9 — piksele radarowe GFM. Radar widzi wodę przez chmury, ale nie w gęstej zabudowie i lesie; mokry śnieg i zamarznięta gleba dają fałszywe sygnały — silnik podnosi poziom tylko z potwierdzeniem wodowskazem lub ostrzeżeniem.</Note>}
          {g.id === "water" && on.has("radar24") && (
            <div className="lp-sub">
              <span className="small muted">okno opadu:</span>
              <div className="seg rain-hours">
                {RAIN_HOURS.map((h) => <button key={h} className={rainH === h ? "on" : ""} onClick={() => setRainH?.(h)}>{h} h</button>)}
              </div>
              <Note>Radar (Z = 200 R^1,6) przeliczony współczynnikiem z par godzinowych z posterunkami telemetrycznymi IMGW (72 h),
                przy posterunkach skorygowany ich pomiarem; punkty — posterunki z sumą. W dobie bieżącej opad ≥ kryteriów IMGW
                podnosi poziom podtopień w komórkach z zabudową, wodą lub strefą ISOK.</Note>
            </div>
          )}
          {g.id === "water" && on.has("isok") && <Note>Heksy: komórki ze strefą Q 1%. Od przybliżenia 12 — obrysy z WMS Wód Polskich (zielony Q 10%, pomarańczowy Q 1%, czerwony Q 0,2%).</Note>}
          {g.id === "fires" && (on.has("incidents") || on.has("hotspots")) && (
            <div className="lp-sub">
              <span className="small muted">okno pożarów:</span>
              <div className="seg">
                {[1, 7, 14, 30].map((w) => <button key={w} className={windowDays === w ? "on" : ""} onClick={() => setWindowDays(w)}>{w} d</button>)}
              </div>
            </div>
          )}
        </section>
      ))}

      <section className="lp-group">
        <h4>Infrastruktura</h4>
        {GROUPS.find((g) => g.id === "infra")!.layers.map((l) => (
          <label key={l.id} className="toggle" title={[l.hint, l.source && `źródło: ${l.source}`].filter(Boolean).join(" · ")}>
            <input type="checkbox" checked={on.has(l.id)} onChange={() => toggle([l.id], !on.has(l.id))} /><span>{l.label}</span>
          </label>
        ))}
        <div className="eyebrow" style={{ margin: "8px 0 4px" }}>wszystkie obiekty wg sektorów (OSM)</div>
        {!infra ? <p className="small muted">…</p> : infra.sectors.map((s) => {
          const ks = infra.kinds.filter((k) => k.sector === s && k.count);
          const n = ks.filter((k) => on.has(`infra:${k.id}`)).length;
          return (
            <div key={s} className="infra-sector">
              <div className="lp-sector">
                <label className="toggle">
                  <input type="checkbox" checked={n === ks.length && n > 0} ref={(el) => { if (el) el.indeterminate = n > 0 && n < ks.length; }}
                    onChange={() => toggle(ks.map((k) => `infra:${k.id}`), n < ks.length)} />
                  <i className="sw" style={{ background: SECTOR_COLOR[s] }} /><span>{s}</span>
                </label>
                <button className="link small" onClick={() => setOpenSector(openSector === s ? null : s)} aria-expanded={openSector === s}>
                  {n ? `${n}/${ks.length}` : ks.length} <Chevron className={openSector === s ? "flip" : ""} /></button>
              </div>
              {openSector === s && ks.map((k) => (
                <label key={k.id} className="toggle small infra-kind" title={k.geom === "line" ? `${fmt(k.km)} km` : `${fmt(k.count)} obiektów`}>
                  <input type="checkbox" checked={on.has(`infra:${k.id}`)} onChange={() => toggle([`infra:${k.id}`], !on.has(`infra:${k.id}`))} />
                  <span>{k.label}</span><span className="muted">{k.geom === "line" ? `${fmt(k.km)} km` : fmt(k.count)}</span>
                </label>
              ))}
            </div>
          );
        })}
        {infraOn && (
          <>
            <label className="toggle small"><input type="checkbox" checked={onlyQ1} onChange={() => setOnlyQ1(!onlyQ1)} />tylko w strefie zalewowej ISOK Q 1%</label>
            <label className="toggle small"><input type="checkbox" checked={onlyHot} onChange={() => setOnlyHot(!onlyHot)} />tylko obiekty w strefie zagrożenia ≥ wysokie (72 h)</label>
            <Note>Obiekty gęste (szkoły, stacje paliw, maszty…) widać od przybliżenia 8. {infra?.source ? `${infra.source}. ` : ""}Dane społecznościowe — to nie urzędowy wykaz infrastruktury krytycznej.</Note>
          </>
        )}
      </section>

      <section className="lp-group">
        <h4>Granice</h4>
        <div className="seg">
          {BOUNDS.map(([b, label]) => <button key={b} className={boundsOn === b ? "on" : ""} onClick={() => setBounds(b)}>{label}</button>)}
        </div>
      </section>

      {(showLvl || showRisk || on.has("warn") || on.has("prob") || on.has("radar24") || on.has("observed") || on.has("incidents") || on.has("hotinfra") || on.has("psp") || on.has("osp")) && (
        <section className="lp-group legend-block">
          <h4>Legenda</h4>
          {(showLvl || showRisk) && (
            <>
              <div className="eyebrow">{showLvl && showRisk ? "poziom zagrożenia · ryzyko pożaru · FWI" : showLvl ? "poziom zagrożenia" : "ryzyko pożaru · FWI"}</div>
              {(showLvl && !showRisk && minLevel > 2 ? [4, 3] : [4, 3, 2]).map((l) => <div key={l} className="lg"><i style={{ background: RISK_COLORS[l] }} />{RISK_NAMES[l]}</div>)}
              <div className="lg muted"><i style={{ background: "transparent", border: `1px solid ${RISK_COLORS[1]}` }} />{showLvl && minLevel > 2 ? "umiarkowane i niskie — ukryte" : "niskie — nie zaznaczane"}</div>
            </>
          )}
          {on.has("prob") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>szansa zagrożenia ≥ umiarkowane</div>
              {PROB_COLORS.map((c, i) => [c, i] as const).reverse().map(([c, i]) => <div key={c} className="lg"><i style={{ background: c }} />
                {i === PROB_BINS.length - 1 ? `≥ ${PROB_BINS[i] * 100}%` : `${PROB_BINS[i] * 100}–${PROB_BINS[i + 1] * 100}%`}</div>)}
            </>
          )}
          {on.has("radar24") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>opad obserwowany, {rainH} h</div>
              {RAIN_COLORS.map((c, i) => [c, i] as const).reverse().map(([c, i]) => <div key={c} className="lg"><i style={{ background: c }} />
                {i === rainBins.length - 1 ? `≥ ${fmt(rainBins[i])} mm` : `${fmt(rainBins[i])}–${fmt(rainBins[i + 1])} mm`}</div>)}
              <div className="lg"><i style={{ background: RAIN_COLORS[2], borderRadius: 8, boxShadow: "0 0 0 1.5px var(--surface-1)" }} />posterunek (pomiar)</div>
            </>
          )}
          {on.has("warn") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>ostrzeżenia IMGW (powiaty)</div>
              {[[4, "3. stopnia"], [3, "2. stopnia"], [2, "1. stopnia"]].map(([l, t]) => <div key={l} className={`lg${l === 2 && minLevel > 2 ? " muted" : ""}`}>
                <i style={{ background: RISK_COLORS[l as number], opacity: .55 }} />{t}{l === 2 && minLevel > 2 ? " — ukryte" : ""}</div>)}
            </>
          )}
          {on.has("observed") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>zalew z satelity</div>
              <div className="lg"><i style={{ background: `rgb(${OBS_RGB.join(",")})` }} />woda ponad stan normalny (Sentinel-1)</div>
            </>
          )}
          {on.has("incidents") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>pożar wg terenu (wielkość = ślad)</div>
              {LC_LABELS.map(([k, l]) => <div key={k} className="lg"><i style={{ background: LC_COLORS[k] }} />{l}</div>)}
            </>
          )}
          {on.has("hotinfra") && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>zagrożony obiekt</div>
              <div className="lg"><i style={{ background: "var(--surface-1)", borderRadius: 8, boxShadow: "0 0 0 1.5px var(--text-primary)" }} />obiekt krytyczny w strefie ≥ wysokie (szczegóły w dymku)</div>
            </>
          )}
          {(on.has("psp") || on.has("osp")) && (
            <>
              <div className="eyebrow" style={{ marginTop: 8 }}>gotowość jednostek (obwódka)</div>
              {Object.keys(STATUS_RGB).map((s) => <div key={s} className="lg"><i className={`st st-${STATUS_CLASS[s]}`} />{s}</div>)}
            </>
          )}
        </section>
      )}
    </aside>
  );
}
