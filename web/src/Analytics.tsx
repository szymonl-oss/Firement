import React, { useEffect, useState } from "react";
import { get, fmt, pct } from "./api";
import { BarChart, HBar, LineChart } from "./charts";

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
        {model && (
          <div className="card wide">
            <h3>Model ryzyka — walidacja na latach {model.valid_years.join("–")} (dane niewidziane w treningu)</h3>
            <table className="table">
              <thead><tr><th>Model</th><th>ROC-AUC</th><th>PR-AUC</th><th>Pożary w top 5% komórko-dni</th><th>w top 10%</th></tr></thead>
              <tbody>
                {model.metrics.map((m: any) => (
                  <tr key={m.model}><td>{m.model}</td><td>{fmt(m.roc_auc, 3)}</td><td>{fmt(m.pr_auc, 4)}</td>
                    <td>{pct(m.capture_top5pct, 1)}</td><td>{pct(m.capture_top10pct, 1)}</td></tr>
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
                <h4>Kalibracja (decyle prognozy)</h4>
                <LineChart data={model.calibration_deciles.map((c: any) => ({ ...c, p: c.p_mean * 100, y: c.y_rate * 100, b: c.bin + 1 }))}
                  x="b" series={[{ key: "p", label: "prognoza %", color: "#f28c3e" }, { key: "y", label: "obserwacja %", color: "#338ced" }]} />
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

const FEATURE_PL: Record<string, string> = {
  hist_rate_season: "historia pożarów (sezon)", hist_rate: "historia pożarów", doy_sin: "pora roku (sin)",
  doy_cos: "pora roku (cos)", lc_crop: "udział upraw", lc_grass: "udział traw/nieużytków", lc_forest: "udział drzew",
  lc_wetland: "udział mokradeł", lc_urban: "udział zabudowy", lc_water: "udział wód", ffmc: "FFMC (wilg. ściółki)",
  dmc: "DMC", dc: "DC (susza głęboka)", isi: "ISI (szybkość rozprzestrzeniania)", bui: "BUI", fwi: "FWI",
  rh_noon: "wilgotność powietrza", t_noon: "temperatura", wind_noon: "wiatr", precip: "opad 24 h",
  dry_days: "dni bez opadu", dow: "dzień tygodnia", is_weekend: "weekend", is_holiday: "święto", month: "miesiąc",
  lat: "szer. geogr.", lon: "dł. geogr.", buildings: "zabudowa", buildings_wui: "zabudowa WUI", road_km: "drogi",
  rail_km: "kolej", station_km: "odległość do remizy",
};
