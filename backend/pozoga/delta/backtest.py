"""Backtest progów Delta: czy prognoza (z wyprzedzeniem 1–3 dni) przekracza progi wtedy, kiedy przekracza je pogoda?

Porównanie w węzłach siatki pogodowej (co 3. z 168, IX 2024 – II 2025):
* prognoza: archiwum przebiegów modeli (Open-Meteo Previous Runs), doba lokalna, wyprzedzenie k = 1..3;
* „obserwacja”: reanaliza ERA5 w tym samym punkcie (spójna siatkowo; stacje synop nie mają porywów w naszej bazie).
Dla każdego zjawiska i progu poziomu (≥ umiarkowane, ≥ wysokie) liczymy tablicę kontyngencji na węzło-dniach:
POD (wykrywalność) = trafienia / (trafienia + chybienia), FAR (odsetek fałszywych alarmów) =
fałszywe / (trafienia + fałszywe), CSI = trafienia / (trafienia + chybienia + fałszywe), BIAS = prognozy / obserwacje.

To ocena prognozy względem pogody, nie skutków; kalibrację progów na skutkach (interwencje PSP z dane.gov.pl)
robi `delta/calibrate.py`, a ocenę wydań z archiwum co miesiąc — `delta/verify.py`.
ERA5 (~30 km) wygładza ekstrema konwekcyjne (opad, porywy w burzach) — liczby zdarzeń „obserwowanych” są zaniżone.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .. import db
from . import engine

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS delta_backtest (
  hazard text, variable text, lead smallint, level smallint, threshold real, n int, events int, hits int, misses int,
  false_alarms int, pod real, far real, csi real, bias real, period text, PRIMARY KEY (hazard, variable, lead, level));
"""
CHECKS = [("wind", "gust_max", engine.GUST, False, "porywy [km/h]"),
          ("flood", "precip", engine.PRECIP, False, "opad dobowy [mm]"),
          ("cold", "tmin", engine.TMIN, True, "Tmin [°C]"),
          ("cold", "snow", engine.SNOW, False, "śnieg [cm/dobę]"),
          ("heat", "tmax", engine.TMAX, False, "Tmax [°C]")]


def levels(x: np.ndarray, thr: list[float], reverse: bool = False) -> np.ndarray:
    """Wektorowo jak engine._lvl: poziom 0–4 wg progów (reverse: wartości ≤ progu, np. mróz)."""
    x = np.asarray(x, dtype=float)
    out = np.zeros(x.shape, dtype=int)
    for i, t in enumerate(thr, start=1):
        out[(x <= t) if reverse else (x >= t)] = i
    out[np.isnan(x)] = 0
    return out


def scores(fc: np.ndarray, ob: np.ndarray) -> dict:
    h = int((fc & ob).sum())
    m = int((~fc & ob).sum())
    f = int((fc & ~ob).sum())
    return {"hits": h, "misses": m, "false_alarms": f, "events": int(ob.sum()),
            "pod": h / (h + m) if h + m else None, "far": f / (h + f) if h + f else None,
            "csi": h / (h + m + f) if h + m + f else None, "bias": (h + f) / (h + m) if h + m else None}


def run() -> pd.DataFrame:
    db.execute(DDL)
    df = db.query_df("""SELECT f.node_id, f.date, f.lead, f.gust_max, f.precip, f.snow, f.tmax, f.tmin,
                               o.gust_max o_gust_max, o.precip o_precip, o.snow o_snow, o.tmax o_tmax, o.tmin o_tmin
                        FROM hazard_forecast_archive f JOIN hazard_obs_era5 o USING (node_id, date)
                        WHERE f.lead BETWEEN 1 AND 3""")
    if df.empty:
        log.warning("Backtest: brak danych (uruchom pozoga.ingest.hazards_archive backtest)")
        return df
    period = f"{df.date.min()} – {df.date.max()}, {df.node_id.nunique()} węzłów"
    rows = []
    for hz, var, thr, rev, _ in CHECKS:
        for lead, g in df.groupby("lead"):
            lf, lo = levels(g[var], thr, rev), levels(g["o_" + var], thr, rev)
            for lv in (2, 3):
                s = scores(lf >= lv, lo >= lv)
                rows.append({"hazard": hz, "variable": var, "lead": int(lead), "level": lv, "threshold": thr[lv - 1],
                             "n": len(g), **s, "period": period})
    out = pd.DataFrame(rows)
    db.execute("DELETE FROM delta_backtest")
    db.upsert_df(out, "delta_backtest", key=["hazard", "variable", "lead", "level"])
    log.info("Backtest (%s):\n%s", period, out[["variable", "lead", "level", "events", "pod", "far", "csi", "bias"]].round(2))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run()
