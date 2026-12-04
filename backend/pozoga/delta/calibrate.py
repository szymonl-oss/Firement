"""Kalibracja progów Delta na skutkach: interwencje PSP (KSRG, dane.gov.pl) a pogoda z reanalizy ERA5.

Dotąd progi (porywy, opad, śnieg) były jawne, ale ustawione eksperckie, a backtest porównywał prognozę z pogodą, nie ze
skutkami. Tu „zdarzeniem” jest dzień, w którym straż pożarna faktycznie miała dużo pracy z danym zjawiskiem:

* pogoda = pomiary synoptyczne IMGW (~59 stacji nizinnych, depesze terminowe 2021–2025): poryw maks. doby
  (PORW i PORK), opad doby UTC (suma WO6G z terminów 06, 12, 18 i 00 dnia następnego), świeży śnieg (HSS);
* region = obszar stacji (komórki siatki przypisane do najbliższej stacji nizinnej, jak dla FWI; gminy wg większości
  komórek; ludność z siatki Kontur/GUS);
* skutki = liczba miejscowych zagrożeń danej kategorii na 100 tys. mieszkańców regionu i dobę
  (wiatr: MZ „silne wiatry”; opad: MZ „opady deszczu” + „przybory wód”; śnieg: MZ „opady śniegu”);
* poziom skutków: ≥ 2 /100 tys. → umiarkowany (≈ 10–15× typowy dzień), ≥ 10 /100 tys. → wysoki
  (dzień orkanowy / powodziowy w regionie);
* dla każdej zmiennej i poziomu szukamy progu ERA5 o najwyższym CSI (trafienia / (trafienia + chybienia + fałszywe)),
  a potem przenosimy go na skalę prognozy modelu dopasowaniem kwantyli (prognoza w węźle ≠ pomiar punktowy: ten sam
  percentyl rozkładu prognoz z archiwum przebiegów, IX 2024 – II 2025, w węzłach najbliższych stacjom).

Upał nie ma kategorii skutków w meldunkach PSP — jego progi zostają eksperckie. Mróz i gołoledź: delta/winter_eval.py
(nadwyżka pożarów od ogrzewania + czadu oraz zdarzeń drogowych ponad normę miesiąca). Pożary: osobno, rzetelność
klas ryzyka modelu wobec interwencji „pożar lasu” (powiat × doba).
Wynik: `delta_calibration`, `delta_fire_reliability`, plik `delta/thresholds.json` (silnik czyta progi poziomów 2–3,
gdy `apply` = true; poziomy 1 i 4 zostają, z zachowaniem monotoniczności).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .. import db
from . import engine
from .backtest import scores

log = logging.getLogger(__name__)

PATH = Path(__file__).with_name("thresholds.json")
DDL = """
CREATE TABLE IF NOT EXISTS delta_calibration (
  hazard text, variable text, level smallint, current real, station_best real, proposed real, n int, events int,
  csi_current real, csi_best real, pod_best real, far_best real, pod_current real, far_current real, impact text, period text,
  PRIMARY KEY (hazard, variable, level));
CREATE TABLE IF NOT EXISTS delta_fire_reliability (
  risk_class smallint PRIMARY KEY, powiat_days int, with_fire int, rate real, mean_fires real, period text);
"""
IMPACT = {"wind": (["wind"], "gust_max", engine.GUST_DEFAULT, "MZ silne wiatry"),
          "flood": (["rain", "flood"], "precip", engine.PRECIP_DEFAULT, "MZ opady deszczu + przybory wód"),
          "snow": (["snow"], "snow", engine.SNOW_DEFAULT, "MZ opady śniegu")}
RATE = {2: 2.0, 3: 10.0}            # interwencje / 100 tys. mieszkańców / dobę
MIN_EVENTS = 15


# indeksy kolumn w plikach s_t (od pola 52 przesunięte o 1 względem s_t_format.txt — sprawdzone na danych)
SYNOP_COLS = {0: "nsp", 2: "y", 3: "m", 4: "d", 5: "h", 27: "porw", 28: "s_porw", 29: "temp", 48: "p6", 49: "s_p6",
              52: "ww", 65: "sgrn", 73: "pork", 74: "s_pork", 87: "tmin12", 95: "pksn", 96: "s_pksn", 97: "hss", 98: "s_hss"}
# zjawiska zimowe w depeszy: pogoda bieżąca (ww, tabela WMO 4677) i stan gruntu (E/E', tabela 0901/0975)
WW_FREEZING = {24, 56, 57, 66, 67, 79}      # mżawka/deszcz marznący, ziarna lodowe
WW_BLOWING = {36, 37, 38, 39}               # zamieć / zawieja śnieżna
SGRN_GLAZE = {5, 10}                        # gołoledź na gruncie / grunt pokryty lodem


def synop_daily(years=range(2021, 2026)) -> pd.DataFrame:
    """Dobowe porywy, opad i świeży śnieg ze stacji synoptycznych IMGW (pliki s_t z archiwum, data/raw/imgw)."""
    import zipfile

    from ..ingest.weather import EXCLUDE, RAW
    frames = []
    for zp in sorted(RAW.glob("*_s.zip")):
        if int(zp.name[:4]) not in years:
            continue
        with zipfile.ZipFile(zp) as z:
            for name in z.namelist():
                with z.open(name) as fp:
                    df = pd.read_csv(fp, header=None, encoding="cp1250", usecols=list(SYNOP_COLS), dtype=str, low_memory=False)
                    df.columns = [SYNOP_COLS[c] for c in sorted(SYNOP_COLS)]
                    nm = pd.read_csv(z.open(name), header=None, encoding="cp1250", usecols=[1], nrows=1, dtype=str)
                    if any(x in str(nm.iloc[0, 0]) for x in EXCLUDE):
                        continue
                    frames.append(df)
    raw = pd.concat(frames, ignore_index=True)
    for c in ("porw", "pork", "p6", "hss", "temp", "tmin12", "pksn", "ww", "sgrn"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce")
    raw.loc[raw.s_p6 == "9", "p6"] = 0.0          # 9 = brak zjawiska
    raw.loc[raw.s_p6 == "8", "p6"] = np.nan       # 8 = brak pomiaru
    raw.loc[raw.s_hss == "9", "hss"] = 0.0
    raw.loc[raw.s_pksn == "9", "pksn"] = 0.0
    raw.loc[raw.s_porw == "8", "porw"] = np.nan
    raw.loc[raw.s_pork == "8", "pork"] = np.nan
    ts = pd.to_datetime(raw.y + "-" + raw.m + "-" + raw.d + " " + raw.h + ":00", utc=True, errors="coerce")
    raw = raw.assign(wmo=12000 + raw.nsp.str[-3:].astype(int), ts=ts).dropna(subset=["ts"])
    raw["date"] = raw.ts.dt.date
    gust = raw.groupby(["wmo", "date"])[["porw", "pork"]].max().max(axis=1) * 3.6
    # opad 6 h kończący się o 06, 12, 18, 24 UTC → doba UTC (termin 00 należy do dnia poprzedniego)
    pr = raw[raw.ts.dt.hour.isin([0, 6, 12, 18])].assign(pday=lambda x: (x.ts - pd.Timedelta(hours=1)).dt.date)
    precip = pr.groupby(["wmo", "pday"])["p6"].agg(lambda s: s.sum(min_count=3)).rename_axis(["wmo", "date"])
    snow = raw.groupby(["wmo", "date"])["hss"].max()
    # zima: Tmin doby (min. z Tmin 12 h i z terminów), pokrywa śnieżna o 06 UTC (997 → 0, 998 nieciągła → 0,5 cm),
    # flagi gołoledzi (opad marznący albo lód na gruncie) i zamieci (w dowolnym terminie doby)
    g = raw.groupby(["wmo", "date"])
    tmin = pd.concat([g.tmin12.min(), g.temp.min()], axis=1).min(axis=1)
    tmin[(tmin < -45) | (tmin > 40)] = np.nan
    pk = raw[raw.ts.dt.hour == 6].set_index(["wmo", "date"]).pksn.replace({997: 0.0, 998: 0.5, 999: np.nan})
    pk = pk[~pk.index.duplicated()]
    golo = (raw.ww.isin(WW_FREEZING) | raw.sgrn.isin(SGRN_GLAZE)).groupby([raw.wmo, raw.date]).any()
    blow = raw.ww.isin(WW_BLOWING).groupby([raw.wmo, raw.date]).any()
    out = pd.DataFrame({"gust_max": gust, "precip": precip, "snow": snow, "tmin": tmin, "snow_depth": pk,
                        "glaze": golo, "blowing": blow}).reset_index()
    out[["glaze", "blowing"]] = out[["glaze", "blowing"]].fillna(False).astype(bool)
    out.loc[out.snow > 150, "snow"] = np.nan
    out.loc[out.gust_max > 160, "gust_max"] = np.nan    # błędy depesz (rekordy nizinne ~140 km/h)
    return out


def regions() -> pd.DataFrame:
    """teryt6 (gmina) → stacja synoptyczna (najczęstsza wśród komórek gminy) i ludność obszaru stacji."""
    g = db.query_df("""SELECT substr(gmi_id, 5, 6) teryt6, weather_point::int station, count(*) n FROM grid_cell
                       WHERE gmi_id IS NOT NULL AND weather_point IS NOT NULL GROUP BY 1, 2""")
    m = g.sort_values("n").drop_duplicates("teryt6", keep="last")[["teryt6", "station"]]
    pop = db.query_df("""SELECT weather_point::int station, sum(coalesce(population, 0)) pop FROM grid_cell
                         WHERE weather_point IS NOT NULL GROUP BY 1""")
    return m.merge(pop, on="station")


def impacts(kinds: list[str], reg: pd.DataFrame, start, end) -> pd.DataFrame:
    p = db.query_df("""SELECT teryt6, date, sum(n) n FROM psp_daily WHERE kind = ANY(%s) AND date BETWEEN %s AND %s
                       GROUP BY 1, 2""", (kinds, start, end))
    p = p.merge(reg, on="teryt6").groupby(["station", "date"], as_index=False).agg(n=("n", "sum"), pop=("pop", "first"))
    p["rate"] = p.n / p["pop"].clip(lower=1) * 1e5
    return p[["station", "date", "rate"]]


def best_threshold(x: np.ndarray, ev: np.ndarray, grid: np.ndarray) -> tuple[float, dict]:
    best, bs = None, None
    for t in grid:
        s = scores(x >= t, ev)
        if s["csi"] is not None and (bs is None or s["csi"] > bs["csi"]):
            best, bs = float(t), s
    return best, bs


def to_forecast_scale(var: str, t: float, syn: pd.DataFrame) -> float:
    """Próg ze stacji → próg w skali prognozy węzła (dopasowanie kwantyli: prognoza 1 doba naprzód w węźle najbliższym
    stacji a pomiar na stacji, te same dni)."""
    near = db.query_df("""SELECT weather_point::int station, power_node node_id, count(*) n FROM grid_cell
                          WHERE weather_point IS NOT NULL AND power_node IS NOT NULL GROUP BY 1, 2""")
    near = near.sort_values("n").drop_duplicates("station", keep="last")[["station", "node_id"]]
    fc = db.query_df(f"SELECT node_id, date, {var} fc FROM hazard_forecast_archive WHERE lead = 1 AND {var} IS NOT NULL")
    fc["date"] = pd.to_datetime(fc.date).dt.date
    df = syn.rename(columns={"wmo": "station"}).merge(near, on="station").merge(fc, on=["node_id", "date"])
    df = df[df[var].notna()]
    # ogon rozkładu musi mieć próbę — inaczej (np. śnieg: jedna zima w archiwum przebiegów) zostaje próg stacyjny
    if len(df) < 500 or (df[var] >= 0.5 * t).sum() < 100:
        return t
    q = (df[var] < t).mean()
    return float(np.quantile(df.fc, q))


def run(apply: bool | None = None) -> pd.DataFrame:
    db.execute(DDL)
    reg = regions()
    obs = synop_daily()
    psp_end = db.query_rows("SELECT max(date) d FROM psp_daily WHERE date < '2100-01-01'")[0]["d"]
    psp_start = db.query_rows("SELECT min(date) d FROM psp_daily WHERE date >= '2015-01-01'")[0]["d"]
    syn_all = obs.copy()
    obs = obs[(obs.date >= psp_start) & (obs.date <= psp_end) & obs.wmo.isin(set(reg.station))]
    start, end = obs.date.min(), obs.date.max()
    period = f"{start} – {end}, {obs.wmo.nunique()} stacji IMGW, {len(obs)} stacjo-dni"
    rows = []
    for hz, (kinds, var, thr, label) in IMPACT.items():
        imp = impacts(kinds, reg, start, end)
        imp["date"] = pd.to_datetime(imp.date).dt.date
        m = obs[["wmo", "date", var]].rename(columns={"wmo": "station"}).merge(imp, on=["station", "date"], how="left").fillna({"rate": 0})
        m = m[m[var].notna()]
        x = m[var].to_numpy(float)
        hi = np.nanquantile(x, 0.9995)
        grid = np.unique(np.round(np.linspace(max(1.0, np.nanquantile(x, 0.5)), hi, 150), 1))
        for lv, rate in RATE.items():
            ev = (m.rate >= rate).to_numpy()
            cur = scores(x >= thr[lv - 1], ev)
            t, bs = best_threshold(x, ev, grid)
            ok = ev.sum() >= MIN_EVENTS and t is not None
            rows.append({"hazard": "cold" if hz == "snow" else hz, "variable": var, "level": lv, "current": thr[lv - 1],
                         "station_best": t if ok else None, "proposed": round(to_forecast_scale(var, t, syn_all), 1) if ok else None,
                         "n": len(m), "events": int(ev.sum()), "csi_current": cur["csi"], "csi_best": bs["csi"] if ok else None,
                         "pod_best": bs["pod"] if ok else None, "far_best": bs["far"] if ok else None,
                         "pod_current": cur["pod"], "far_current": cur["far"],
                         "impact": f"{label} ≥ {rate:g}/100 tys. mieszk./dobę", "period": period})
    # zima (etap W): mróz i gołoledź na skutkach z meldunków KSRG — delta/winter_eval.py
    from . import winter_eval
    win = winter_eval.calibrate(syn_all, reg)
    rows += win["rows"]
    out = pd.DataFrame(rows)
    db.execute("DELETE FROM delta_calibration")
    db.upsert_df(out, "delta_calibration", key=["hazard", "variable", "level"])
    log.info("Kalibracja (%s):\n%s", period, out[["variable", "level", "current", "station_best", "proposed", "events",
                                                   "csi_current", "csi_best", "pod_best", "far_best"]].round(3).to_string())
    fire_reliability()
    res = write_thresholds(out, apply, cold={"tmin": win["tmin"], "freezing": win["freezing"]})
    snow_new = res["levels"]["snow"] if res.get("apply") else engine.SNOW
    winter_eval.run_eval(win, snow_new, list(engine.SNOW))
    return out


def write_thresholds(out: pd.DataFrame, apply: bool | None, cold: dict | None = None) -> dict:
    """Progi poziomów 2–3 z kalibracji (gdy CSI wyraźnie lepsze), monotoniczne z poziomami 1 i 4."""
    prev = json.loads(PATH.read_text()) if PATH.exists() else {}
    res = {"apply": prev.get("apply", False) if apply is None else apply, "source": "delta/calibrate.py", "levels": {}}
    for var, base in (("gust_max", engine.GUST_DEFAULT), ("precip", engine.PRECIP_DEFAULT), ("snow", engine.SNOW_DEFAULT)):
        t = list(base)
        for r in out[out.variable == var].itertuples():
            if r.proposed is not None and r.csi_best is not None and (r.csi_current or 0) + 0.02 < r.csi_best:
                t[r.level - 1] = float(r.proposed)
        # monotonicznie, z odstępem co najmniej połowy eksperckiego (poziom 1 „niskie” nie jest rysowany)
        t[2] = max(t[2], t[1] + (base[2] - base[1]) * 0.5)
        t[3] = max(t[3], t[2] + (base[3] - base[2]) * 0.5)
        t[0] = min(t[0], t[1] - (base[1] - base[0]) * 0.5)
        res["levels"][var] = [round(v, 1) for v in t]
    if cold is not None or "cold" in prev:
        res["cold"] = cold if cold is not None else prev["cold"]   # zima: Tmin 1–4 i reguła opadów marznących
    PATH.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def fire_reliability() -> pd.DataFrame:
    """Klasa ryzyka pożarowego (maks. w powiecie, prognoza na dziś) a interwencje PSP „pożar lasu” tego dnia."""
    df = db.query_df("""
        WITH r AS (SELECT g.pow_id, d.date, max(d.risk_class) rc FROM risk_daily d JOIN grid_cell g USING (h3)
                   WHERE d.lead_days = 0 AND d.date >= '2021-01-01' GROUP BY 1, 2),
             p AS (SELECT 'pow:' || substr(teryt6, 1, 4) pow_id, date, sum(n) n FROM psp_daily WHERE kind = 'forest_fire'
                   GROUP BY 1, 2)
        SELECT r.rc, count(*) pd, count(p.n) wf, coalesce(avg(coalesce(p.n, 0)), 0) mf, min(r.date) a, max(r.date) b
        FROM r LEFT JOIN p USING (pow_id, date)
        WHERE r.date <= (SELECT max(date) FROM psp_daily WHERE date < '2100-01-01')
        GROUP BY 1 ORDER BY 1""")
    if df.empty:
        return df
    period = f"{df.a.min()} – {df.b.max()}"
    out = pd.DataFrame({"risk_class": df.rc.astype(int), "powiat_days": df.pd, "with_fire": df.wf,
                        "rate": df.wf / df.pd, "mean_fires": df.mf.round(3), "period": period})
    db.execute("DELETE FROM delta_fire_reliability")
    db.upsert_df(out, "delta_fire_reliability", key=["risk_class"])
    log.info("Rzetelność klas ryzyka pożarowego:\n%s", out)
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run(apply=True if "apply" in sys.argv[1:] else None)
