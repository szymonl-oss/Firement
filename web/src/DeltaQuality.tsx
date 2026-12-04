/** Analityka → jakość Delty: kalibracja progów na interwencjach PSP, rzetelność klas ryzyka pożarowego,
 *  archiwum wydań i miesięczna ocena trafności. */
import React, { useEffect, useState } from "react";
import { get, fmt, RISK_COLORS, RISK_NAMES } from "./api";
import { useApp } from "./context";
import { EnsembleCard, GfmCard, ImpactCard, RainObsCard, WinterCard } from "./ImpactQuality";

const HZ: Record<string, string> = { wind: "wichury i burze", flood: "opad / podtopienia", cold: "śnieg", heat: "upał", wildfire: "pożary" };
const VAR: Record<string, [string, string]> = { gust_max: ["poryw", "km/h"], precip: ["opad dobowy", "mm"], snow: ["świeży śnieg", "cm"] };
const LV = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
const n2 = (x: any) => x == null ? "—" : (+x).toFixed(2).replace(".", ",");

export default function DeltaQuality() {
  const [q, setQ] = useState<any>(null);
  const [issues, setIssues] = useState<any[] | null>(null);
  const { go } = useApp();
  useEffect(() => {
    get("/api/delta/quality").then(setQ).catch(() => setQ(null));
    get("/api/delta/issues").then(setIssues).catch(() => setIssues([]));
  }, []);
  if (!q) return null;
  const cal = (q.calibration || []).filter((r: any) => VAR[r.variable]);   // zima (tmin, marznące): karta „Zima: trafność”
  const maxRate = Math.max(...(q.fire || []).map((r: any) => r.rate), 0.001);
  return (
    <div className="cards">
      <div className="card wide">
        <h3>Progi zagrożeń skalibrowane na interwencjach PSP</h3>
        <p className="muted small">
          Zdarzenie = doba, w której straż w obszarze stacji synoptycznej IMGW miała ≥ 2 (umiarkowane) lub ≥ 10 (wysokie)
          miejscowych zagrożeń danej kategorii na 100 tys. mieszkańców (meldunki KSRG, dane.gov.pl). Próg wybrany
          na stacji tak, by CSI było największe, i przeniesiony na skalę prognozy modelu dopasowaniem kwantyli.
          {cal[0]?.period ? ` Okres: ${cal[0].period}.` : ""}
          {" "}{q.calibrated ? <b>Silnik używa progów skalibrowanych.</b> : <b>Silnik używa progów eksperckich (kalibracja nie jest włączona).</b>}
        </p>
        {!cal.length ? <p className="muted">Brak kalibracji (uruchom <code>python -m pozoga.delta.calibrate apply</code>).</p> : (
          <table className="table small">
            <thead><tr><th>zmienna</th><th>poziom</th><th>próg ekspercki</th><th>próg skalibrowany</th><th>zdarzeń</th>
              <th title="Critical Success Index: trafienia / (trafienia + chybienia + fałszywe alarmy)">CSI przed → po</th>
              <th title="wykrywalność (POD) i odsetek fałszywych alarmów (FAR) dla progu skalibrowanego">POD · FAR</th></tr></thead>
            <tbody>{cal.map((r: any) => {
              const [name, unit] = VAR[r.variable] || [r.variable, ""];
              const now = q.thresholds?.[r.variable]?.[r.level - 1];
              return (
                <tr key={r.variable + r.level}>
                  <td>{name} <span className="muted">({HZ[r.hazard] || r.hazard})</span></td>
                  <td><i className="sw" style={{ background: RISK_COLORS[r.level] }} /> {LV[r.level]}</td>
                  <td>≥ {fmt(r.current)} {unit}</td>
                  <td>{r.proposed == null ? <span className="muted">za mało zdarzeń</span> : <>≥ {fmt(now ?? r.proposed)} {unit}
                    <span className="muted" title="próg najlepszy w pomiarach stacji IMGW, przed przeniesieniem na skalę prognozy"> (na stacji ≥ {fmt(r.station_best)})</span></>}</td>
                  <td>{fmt(r.events)}</td>
                  <td>{n2(r.csi_current)} → <b>{n2(r.csi_best)}</b></td>
                  <td>{n2(r.pod_best)} · {n2(r.far_best)}</td>
                </tr>
              );
            })}</tbody>
          </table>
        )}
        <p className="muted small">Mróz, gołoledź i śnieg: osobna karta „Zima: trafność” (skutki z meldunków KSRG). Upał nie ma kategorii skutków — jego progi zostają eksperckie.
          Poziom „bardzo wysokie” zostaje ekspercki (za mało zdarzeń). Niższy próg = więcej sygnałów: wykrywalność rośnie kosztem
          fałszywych alarmów (FAR ~0,6–0,75 — regionalne skutki a pomiar w jednym punkcie).</p>
      </div>

      <WinterCard q={q} />
      <ImpactCard q={q} />
      <EnsembleCard q={q} />
      <RainObsCard q={q} />
      <GfmCard q={q} />

      {q.fire?.length > 0 && (
        <div className="card">
          <h3>Klasy ryzyka pożarowego a pożary lasu (PSP)</h3>
          <p className="muted small">Najwyższa klasa w powiecie (prognoza na dany dzień) a interwencja „pożar lasu” w tym powiecie tego dnia, {q.fire[0].period}.</p>
          <table className="table small">
            <thead><tr><th>klasa ryzyka</th><th>powiato-dni</th><th>z pożarem lasu</th><th>śr. pożarów</th></tr></thead>
            <tbody>{q.fire.map((r: any) => (
              <tr key={r.risk_class}><td>{RISK_NAMES[r.risk_class] ?? r.risk_class}</td><td>{fmt(r.powiat_days)}</td>
                <td><span className="bar-cell"><i style={{ width: `${(100 * r.rate) / maxRate}%` }} /></span> {(100 * r.rate).toFixed(1).replace(".", ",")}%</td>
                <td>{n2(r.mean_fires)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      )}

      <div className="card">
        <h3>Archiwum wydań</h3>
        <p className="muted small">Każde wydanie stanu rzeczywistego zapisane na stałe (siatka zagrożeń, zadania, wodowskazy). Z archiwum
          liczone są „zmiany od poprzedniego wydania” na Pulpicie i historia zagrożeń na osi czasu.</p>
        {!issues?.length ? <p className="muted">Archiwum puste.</p> : (
          <table className="table small">
            <thead><tr><th>wydanie</th><th>zagrożenia ≥ umiarkowane</th><th>zadania</th><th /></tr></thead>
            <tbody>{issues.slice(0, 12).map((i: any) => (
              <tr key={i.id}><td>{i.id.replace("T", " ")}</td>
                <td><span className="chips tight">{Object.entries(i.stats || {}).filter(([, s]: any) => s.max >= 2).map(([h, s]: any) =>
                  <span key={h} className={`chip lvl-chip lvl-${s.max}`} title={`${s.c2} komórek ≥ umiarkowane, ${s.c3} ≥ wysokie`}>{HZ[h] || h}</span>)}</span></td>
                <td>{i.n_recs}</td>
                <td><button className="link small" onClick={() => go("mapa", { params: { t: i.d0 } })}>na mapie</button></td></tr>
            ))}</tbody>
          </table>
        )}
        <h4>Trafność wydań (co miesiąc)</h4>
        {!q.skill?.length ? <p className="muted small">Pierwsza ocena po pełnym miesiącu archiwum (6. dnia następnego miesiąca): prognozy z archiwum
          a pogoda z reanalizy ERA5 w węzłach siatki, POD / FAR / CSI dla wyprzedzenia 0–3 dni.</p> : (
          <table className="table small">
            <thead><tr><th>miesiąc</th><th>zjawisko</th><th>wyprz.</th><th>poziom</th><th>zdarzeń</th><th>POD</th><th>FAR</th><th>CSI</th></tr></thead>
            <tbody>{q.skill.filter((r: any) => r.level === 3).slice(0, 24).map((r: any) => (
              <tr key={r.month + r.hazard + r.lead}><td>{r.month}</td><td>{HZ[r.hazard] || r.hazard}</td><td>+{r.lead} d</td><td>{LV[r.level]}</td>
                <td>{r.events}</td><td>{n2(r.pod)}</td><td>{n2(r.far)}</td><td>{n2(r.csi)}</td></tr>
            ))}</tbody>
          </table>
        )}
      </div>
    </div>
  );
}
