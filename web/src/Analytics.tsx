import React, { useEffect, useState } from "react";
import { get, fmt, pct } from "./api";
import { BarChart, HBar, LineChart } from "./charts";
import { BurnedCard, ValidationCard } from "./Ops";
import DeltaQuality from "./DeltaQuality";

const MONTHS = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"];
const DOW = ["pn", "wt", "śr", "cz", "pt", "sb", "nd"];

export default function Analytics({ onSelectRegion }: { onSelectRegion: (id: string) => void }) {
  const [yearly, setYearly] = useState<any[]>([]);
  const [season, setSeason] = useState<any[]>([]);
  const [weekday, setWeekday] = useState<any[]>([]);
  const [regions, setRegions] = useState<any[]>([]);
  const [nadl, setNadl] = useState<any[]>([]);
  const [model, setModel] = useState<any>(null);

  useEffect(() => {
    get("/api/stats/yearly").then(setYearly);
    get("/api/stats/seasonality").then((d) => setSeason(d.map((r: any) => ({ ...r, m: MONTHS[r.month - 1] }))));
    get("/api/stats/weekday").then((d) => setWeekday(d.map((r: any) => ({ ...r, d: DOW[r.dow - 1] }))));
    get("/api/stats/regions?level=woj").then(setRegions);
    get("/api/stats/regions?level=nadl&order=forest").then((d) => setNadl(d.slice(0, 15)));
    get("/api/report/model").then(setModel).catch(() => setModel(null));
  }, []);

  const staticShare = season.length
    ? season.reduce((s, r) => s + +r.static_per_year, 0) / season.reduce((s, r) => s + +r.static_per_year + +r.veg_per_year, 0)
    : null;

  return (
    <div className="analytics">
      <FireKpis />
      <h2 className="an-section">Zagrożenia (Delta): kalibracja, archiwum, trafność</h2>
      <DeltaQuality />
      <h2 className="an-section">Pożary</h2>
      <div className="cards">
        <div className="card wide">
          <h3>Incydenty pożarowe wg rodzaju terenu, 2012–2026</h3>
          <p className="muted small">Klastry wykryć satelitarnych (VIIRS + MODIS) po odfiltrowaniu źródeł statycznych. Rok 2026 jest niepełny (archiwum FIRMS za 2026 nie zostało jeszcze opublikowane).</p>
          <BarChart data={yearly} x="year" series={[
            { key: "forest", label: "las", color: "#0aac23" },
            { key: "grass", label: "łąki/nieużytki", color: "#d28e05" },
            { key: "crop", label: "uprawy", color: "#e76624" },
            { key: "wetland", label: "torfowiska", color: "#00a888" },
          ]} />
        </div>
        <div className="card">
          <h3>Sezonowość: wykrycia VIIRS-SNPP na rok</h3>
          <p className="muted small">
            {staticShare != null && <>Aż <b>{pct(staticShare)}</b> wykryć to źródła statyczne (przemysł, energetyka). </>}
            Pożary roślinności mają dwa szczyty: wiosenne wypalanie traw (III–IV) i ścierniska po żniwach (VIII).
          </p>
          <LineChart data={season} x="m" series={[
            { key: "veg_per_year", label: "pożary roślinności", color: "#f28c3e" },
            { key: "static_per_year", label: "źródła statyczne", color: "#9887ef" },
          ]} />
        </div>
        <div className="card">
          <h3>Dzień tygodnia rozpoczęcia incydentu</h3>
          <p className="muted small">Wypalanie traw i ściernisk to zjawisko antropogeniczne: rozkład tygodniowy porównujemy z pożarami w lasach.</p>
          <BarChart data={weekday} x="d" stacked={false} series={[
            { key: "agri", label: "rolnicze / trawy", color: "#d28e05" },
            { key: "forest", label: "las", color: "#0aac23" },
          ]} />
        </div>
        <div className="card">
          <h3>Województwa: incydenty na 100 km² (2012+)</h3>
          <HBar rows={regions.slice().sort((a, b) => b.per_100km2 - a.per_100km2)} label="name" value="per_100km2"
            color="#f28c3e" format={(v) => fmt(v, 2)} />
        </div>
        <div className="card">
          <h3>Nadleśnictwa z największą liczbą incydentów leśnych</h3>
          <HBar rows={nadl.slice().sort((a, b) => b.forest - a.forest)} label="name" value="forest" color="#0aac23" />
        </div>
        <ValidationCard />
        <BurnedCard />
        {model && (
          <div className="card wide">
            <h3>Model ryzyka — walidacja na latach {model.valid_years.join("–")} (dane niewidziane w treningu)</h3>
            <table className="table">
              <thead><tr><th>Model</th><th>ROC-AUC</th><th>PR-AUC</th><th>Pożary w top 5% komórko-dni</th><th>w top 10%</th><th title="Błąd kwadratowy prawdopodobieństwa; niższy = lepiej skalibrowany">Brier ×10⁴</th></tr></thead>
              <tbody>
                {model.metrics.map((m: any) => (
                  <tr key={m.model}><td>{m.model}</td><td>{fmt(m.roc_auc, 3)}</td><td>{fmt(m.pr_auc, 4)}</td>
                    <td>{pct(m.capture_top5pct, 1)}</td><td>{pct(m.capture_top10pct, 1)}</td>
                    <td>{m.brier != null ? fmt(m.brier * 1e4, 3) : "—"}</td></tr>
                ))}
              </tbody>
            </table>
            <div className="two-col">
              <div>
                <h4>Najważniejsze cechy (udział w zysku informacyjnym)</h4>
                <HBar rows={Object.entries(model.feature_importance).slice(0, 12).map(([k, v]) => ({ k: FEATURE_PL[k] || k, v }))}
                  label="k" value="v" color="#338ced" format={(v) => pct(v, 1)} />
              </div>
              <div>
                <h4>Kalibracja: prognoza a obserwacja (decyle, na 10 000 komórko-dni)</h4>
                <LineChart data={model.calibration_deciles.map((c: any, k: number) => ({
                  b: c.bin + 1, p: c.p_mean * 1e4, y: c.y_rate * 1e4,
                  r: (model.calibration_deciles_uncalibrated?.[k]?.p_mean ?? NaN) * 1e4 }))}
                  x="b" series={[
                    { key: "y", label: "obserwacja", color: "#338ced" },
                    { key: "p", label: "model skalibrowany", color: "#f28c3e" },
                    ...(model.calibration_deciles_uncalibrated ? [{ key: "r", label: "przed kalibracją", color: "#9c9c9c" }] : []),
                  ]} />
                {model.mean_predicted_valid_uncalibrated && (
                  <p className="muted small">Średnia prognoza {fmt(model.mean_predicted_valid * 1e4, 2)} vs obserwowana częstość {fmt(model.observed_rate_valid * 1e4, 2)} na
                    10 000 komórko-dni (przed kalibracją {fmt(model.mean_predicted_valid_uncalibrated * 1e4, 2)}, czyli {fmt(model.mean_predicted_valid_uncalibrated / model.observed_rate_valid, 1)}×).
                    Kalibracja izotoniczna na latach {model.calib_years?.join("–")}.</p>
                )}
              </div>
            </div>
            {model.lead_skill && <LeadSkill rows={model.lead_skill} />}
          </div>
        )}
      </div>
    </div>
  );
}

function LeadSkill({ rows }: { rows: any[] }) {
  const obs = rows.find((r) => r.lead === 0 && r.source.startsWith("pogoda"));
  const fwi = rows.find((r) => r.lead === 0 && r.source.startsWith("sam FWI"));
  const by = (src: string) => Object.fromEntries(rows.filter((r) => r.lead > 0 && r.source.startsWith(src)).map((r) => [r.lead, r]));
  const arch = by("prognoza"), pers = by("persystencja");
  const hasArch = Object.keys(arch).length > 0;
  const data = [1, 2, 3, 4, 5, 6, 7].map((l) => ({ l: `+${l} d`,
    a: arch[l] ? arch[l].capture_top10pct * 100 : NaN, ao: arch[l] ? arch[l].capture_top10pct_observed_same_rows * 100 : NaN,
    p: pers[l] ? pers[l].capture_top10pct * 100 : NaN }));
  return (
    <div>
      <h4>Prognoza na 1–7 dni: odsetek pożarów w 10% komórko-dni o najwyższym ryzyku (sezony III–X {""}2024–2025)</h4>
      <LineChart data={data} x="l" height={190}
        refLines={[...(obs ? [{ y: obs.capture_top10pct * 100, label: "pogoda obserwowana" }] : []),
          ...(fwi ? [{ y: fwi.capture_top10pct * 100, label: "sam FWI" }] : [])]}
        series={[
          ...(hasArch ? [{ key: "a", label: "prognoza Open-Meteo (archiwum przebiegów)", color: "#f28c3e" },
            { key: "ao", label: "te same dni z pogodą obserwowaną", color: "#9887ef" }] : []),
          { key: "p", label: "persystencja (pogoda z dnia wydania)", color: "#9c9c9c" }]} />
      <p className="muted small">
        Cechy wolnozmienne (wilgotność gleby z MERRA-2, NDVI, czas od ostatniego pożaru) mają opóźnienie co najmniej 8 dni, więc są znane
        w dniu wydania prognozy; zmienia się tylko pogoda. Pogoda obserwowana to górna granica (prognoza doskonała), persystencja to dolna.
        {hasArch ? ` Archiwum prognoz obejmuje wiosnę (III–V), czyli szczyt sezonu; porównanie z pogodą obserwowaną liczone na tych samych dniach
          (${arch[1]?.n_fires ?? "?"} dni z pożarem${(arch[1]?.n_fires ?? 0) < 300 ? ": wstępna ocena na małej próbie, darmowy limit API pozwolił pobrać tylko część punktów" : ""}).`
          : " Ocena na archiwalnych prognozach Open-Meteo jest w przygotowaniu."}
      </p>
    </div>
  );
}

const FEATURE_PL: Record<string, string> = {
  gwettop: "wilgotność gleby (wierzchnia)", gwetroot: "wilgotność gleby (strefa korzeni)", gwettop_anom: "anomalia wilg. gleby",
  prec30_power: "opad 30 dni (MERRA-2)", t2m_max_anom: "anomalia temp. maks.", ndvi: "NDVI (zieloność)", ndvi_anom: "anomalia NDVI",
  days_since_fire: "dni od ostatniego pożaru", fire_days_365: "dni z pożarem w roku", bdl_pine: "sosna (BDL)",
  bdl_conif: "iglaste (BDL)", bdl_young: "młode iglaste (BDL)", bdl_dry_site: "siedliska suche (BDL)", bdl_age: "wiek drzewostanu (BDL)",
  hist_rate_season: "historia pożarów (sezon)", hist_rate: "historia pożarów", doy_sin: "pora roku (sin)",
  doy_cos: "pora roku (cos)", lc_crop: "udział upraw", lc_grass: "udział traw/nieużytków", lc_forest: "udział drzew",
  lc_wetland: "udział mokradeł", lc_urban: "udział zabudowy", lc_water: "udział wód", ffmc: "FFMC (wilg. ściółki)",
  dmc: "DMC", dc: "DC (susza głęboka)", isi: "ISI (szybkość rozprzestrzeniania)", bui: "BUI", fwi: "FWI",
  rh_noon: "wilgotność powietrza", t_noon: "temperatura", wind_noon: "wiatr", precip: "opad 24 h",
  dry_days: "dni bez opadu", dow: "dzień tygodnia", is_weekend: "weekend", is_holiday: "święto", month: "miesiąc",
  lat: "szer. geogr.", lon: "dł. geogr.", buildings: "zabudowa", buildings_wui: "zabudowa WUI", road_km: "drogi",
  rail_km: "kolej", station_km: "odległość do remizy",
};

/** Krajowe wskaźniki pożarowe (dawny pasek nad mapą pożarów) — dzień analizy z /api/meta. */
function FireKpis() {
  const [meta, setMeta] = useState<any>(null);
  const [s, setS] = useState<any>(null);
  useEffect(() => { get("/api/meta").then((m) => { setMeta(m); return get(`/api/summary?day=${m.default_day}`); }).then(setS).catch(() => setS(null)); }, []);
  if (!s) return null;
  const forecast = meta?.weather_obs_to && meta.default_day > meta.weather_obs_to;
  const high = (s.risk_distribution || []).filter((r: any) => r.risk_class >= 3).reduce((a: number, r: any) => a + r.n, 0);
  const K = ({ label, value, sub }: { label: string; value: any; sub?: string }) =>
    <div className="kpi"><div className="kpi-val">{value ?? "—"}</div><div className="kpi-label">{label}</div>{sub && <div className="kpi-sub">{sub}</div>}</div>;
  return (
    <div className="kpis" aria-label="Pożary — kraj">
      <K label="dzień analizy (kraj)" value={meta.default_day} sub={forecast ? "prognoza" : "obserwacje"} />
      <K label="aktywne incydenty" value={fmt(s.active)} />
      <K label="wykrycia roślinne 24 h / 7 dni" value={`${fmt(s.hs_24h)} / ${fmt(s.hs_7d)}`} sub={`+${fmt(s.hs_static_7d)} statycznych odfiltrowanych`} />
      <K label="incydenty od 1 I" value={fmt(s.incidents_ytd)} sub={`${fmt(s.area_ytd)} ha śladu`} />
      <K label="maks. FWI (stacje)" value={fmt(s.fwi_max, 1)} sub={s.fwi_max_class ?? ""} />
      <K label="komórki ryzyka ≥ wysokie" value={fmt(high)} sub="z 9 727" />
    </div>
  );
}
