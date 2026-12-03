"""Miesięczna ocena trafności wydań z archiwum (automatycznie, 5. dnia miesiąca za poprzedni miesiąc).

Prognoza: ostatnie wydanie każdego dnia (archiwum `delta_issue`), poziom zagrożenia w węźle siatki pogodowej = maks.
poziom komórek przypisanych do węzła, dla wyprzedzenia 0–3 dni. Obserwacja: reanaliza ERA5 w węźle (Open-Meteo,
opóźnienie ~5 dni) przeliczona tymi samymi progami co silnik (`engine.GUST/TMAX/TMIN/SNOW/PRECIP`). Ocena: tablica
kontyngencji na węzło-dniach (POD, FAR, CSI) dla „≥ umiarkowane” i „≥ wysokie”. Powódź liczona tylko z opadu (stany
wód i ostrzeżenia nie mają odpowiednika w ERA5); pożary — bez oceny tu (osobna walidacja modelu pożarowego).
Wynik → `delta_skill_monthly`; UI: Analityka → „Trafność wydań”.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

from .. import db
from . import archive, engine
from .backtest import levels, scores

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS delta_skill_monthly (
  month text, hazard text, lead smallint, level smallint, n int, events int, hits int, misses int, false_alarms int,
  pod real, far real, csi real, issues int, PRIMARY KEY (month, hazard, lead, level));
ALTER TABLE delta_skill_monthly ADD COLUMN IF NOT EXISTS brier real;
ALTER TABLE delta_skill_monthly ADD COLUMN IF NOT EXISTS brier_ref real;
"""
OBS = {"wind": [("gust_max", engine.GUST, False)], "heat": [("tmax", engine.TMAX, False)],
       "cold": [("tmin", engine.TMIN, True), ("snow", engine.SNOW, False)], "flood": [("precip", engine.PRECIP, False)]}


def observed_levels(obs: pd.DataFrame) -> pd.DataFrame:
    """ERA5 (node_id, date, zmienne) → poziom obserwowany per zagrożenie (maks. po zmiennych zagrożenia)."""
    out = []
    for hz, specs in OBS.items():
        lv = np.zeros(len(obs), dtype=int)
        for var, thr, rev in specs:
            lv = np.maximum(lv, levels(obs[var].to_numpy(), thr, rev))
        out.append(pd.DataFrame({"node_id": obs.node_id, "date": obs.date, "hazard": hz, "o_level": lv}))
    return pd.concat(out)


def evaluate(fc: pd.DataFrame, ob: pd.DataFrame, month: str, n_issues: int) -> pd.DataFrame:
    """fc: node_id, date, lead, hazard, level (prognoza); ob: node_id, date, hazard, o_level."""
    m = ob.merge(fc, on=["node_id", "date", "hazard"], how="left")
    rows = []
    for lead in sorted(fc.lead.unique()):
        x = m[(m.lead == lead) | m.lead.isna()].copy()
        x = x.drop_duplicates(["node_id", "date", "hazard"])
        x["level"] = x.level.fillna(1)
        for hz, g in x.groupby("hazard"):
            for lv in (2, 3):
                s = scores((g.level >= lv).to_numpy(), (g.o_level >= lv).to_numpy())
                rows.append({"month": month, "hazard": hz, "lead": int(lead), "level": lv, "n": len(g), **s,
                             "issues": n_issues})
    return pd.DataFrame(rows)


def brier(pr: pd.DataFrame, ob: pd.DataFrame) -> pd.DataFrame:
    """Wynik Briera dla P(≥ umiarkowane) na węzło-dniach (hazard, lead): prognoza zespołowa vs zdarzenie ERA5 ≥ 2.
    brier_ref — klimatologia (częstość zdarzenia w próbie); brier < brier_ref = prognoza wnosi informację."""
    m = pr.merge(ob, on=["node_id", "date", "hazard"])
    rows = []
    for (hz, lead), g in m.groupby(["hazard", "lead"]):
        o = (g.o_level >= 2).to_numpy(float)
        rows.append({"hazard": hz, "lead": int(lead), "level": 2, "brier": float(np.mean((g.prob.to_numpy() - o) ** 2)),
                     "brier_ref": float(np.mean((o.mean() - o) ** 2))})
    return pd.DataFrame(rows, columns=["hazard", "lead", "level", "brier", "brier_ref"])


def run(month: str | None = None, fetch: bool = True) -> pd.DataFrame:
    db.execute(DDL)
    if month is None:
        first = date.today().replace(day=1)
        month = (first - timedelta(days=1)).strftime("%Y-%m")
    y, mo = map(int, month.split("-"))
    start = date(y, mo, 1)
    end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    fc = archive.recs_to_verify(month)
    if fc.empty:
        log.info("Ocena %s: brak wydań w archiwum", month)
        return pd.DataFrame()
    n_issues = fc.d0.nunique()
    node = db.query_df("SELECT h3, power_node node_id FROM grid_cell WHERE power_node IS NOT NULL")
    fc = fc[fc.hazard.isin(OBS)].merge(node, on="h3")
    fc = fc.groupby(["node_id", "date", "day", "hazard"], as_index=False)["level"].max().rename(columns={"day": "lead"})
    fc["date"] = pd.to_datetime(fc.date).dt.date
    if fetch:
        from ..ingest import hazards_archive
        hazards_archive.era5(start.isoformat(), min(end, date.today() - timedelta(days=5)).isoformat(), step=3)
    obs = db.query_df("SELECT * FROM hazard_obs_era5 WHERE date BETWEEN %s AND %s", (start, end))
    if obs.empty:
        log.info("Ocena %s: brak obserwacji ERA5", month)
        return pd.DataFrame()
    obs["date"] = pd.to_datetime(obs.date).dt.date
    ob = observed_levels(obs)
    ob = ob[ob.date.isin(set(fc.date))]
    out = evaluate(fc[fc.node_id.isin(set(obs.node_id))], ob, month, n_issues)
    pr = archive.probs_to_verify(month)
    if len(pr):
        pr = pr[pr.hazard.isin(OBS)].merge(node, on="h3")
        pr = pr.groupby(["node_id", "date", "day", "hazard"], as_index=False)["prob"].max().rename(columns={"day": "lead"})
        pr["date"] = pd.to_datetime(pr.date).dt.date
        out = out.merge(brier(pr, ob), on=["hazard", "lead", "level"], how="left")
    db.execute("DELETE FROM delta_skill_monthly WHERE month = %s", (month,))
    db.upsert_df(out, "delta_skill_monthly", key=["month", "hazard", "lead", "level"])
    log.info("Ocena %s (%d wydań):\n%s", month, n_issues, out[["hazard", "lead", "level", "events", "pod", "far", "csi"]])
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run(sys.argv[1] if len(sys.argv) > 1 else None)
