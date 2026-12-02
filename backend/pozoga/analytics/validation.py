"""Porównanie incydentów satelitarnych z oficjalną statystyką pożarów (GUS BDL; dane PSP i LP).

Odpowiada na pytanie: jaką część pożarów widać z orbity i czy satelita poprawnie oddaje
zmienność między latami i województwami.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from .. import db

YEARS = (2012, 2025)
SAT_GROUPS = {
    "forest": ("las", "las/mozaika"),
    "open": ("uprawy", "mozaika rolna", "łąki/nieużytki"),
}
GUS_GROUPS = {"forest": ("forest",), "open": ("agri", "wasteland")}
LABELS = {"forest": "lasy", "open": "uprawy, łąki, rżyska i nieużytki"}


def table() -> pd.DataFrame:
    """Województwo × rok × grupa: liczba i powierzchnia wg GUS oraz z satelity."""
    sat = db.query_df("""
        SELECT woj_id, extract(year FROM start_ts)::int AS year, landcover, count(*) n, sum(area_ha) ha
        FROM incident WHERE start_ts >= %s AND start_ts < %s AND woj_id IS NOT NULL
        GROUP BY 1, 2, 3""", (f"{YEARS[0]}-01-01", f"{YEARS[1] + 1}-01-01"))
    gus = db.query_df("SELECT woj_id, year, category, count, area_ha FROM official_fire_stats WHERE year BETWEEN %s AND %s",
                      YEARS)
    out = []
    for g in SAT_GROUPS:
        s = sat[sat.landcover.isin(SAT_GROUPS[g])].groupby(["woj_id", "year"]).agg(sat_n=("n", "sum"), sat_ha=("ha", "sum"))
        o = gus[gus.category.isin(GUS_GROUPS[g])].groupby(["woj_id", "year"]).agg(gus_n=("count", "sum"), gus_ha=("area_ha", "sum"))
        t = o.join(s, how="left").fillna({"sat_n": 0, "sat_ha": 0}).reset_index()
        t["group"] = g
        out.append(t)
    return pd.concat(out, ignore_index=True)


def summary() -> dict:
    t = table()
    if t.empty:
        return {"available": False}
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM admin_unit WHERE level='woj'")}
    res = {"available": True, "years": list(YEARS), "groups": {}}
    for g, sub in t.groupby("group"):
        nat = sub.groupby("year")[["gus_n", "gus_ha", "sat_n", "sat_ha"]].sum().reset_index()
        rho_years = spearmanr(nat.gus_n, nat.sat_n).statistic
        # zmienność między latami w obrębie województw (po odjęciu średnich wojewódzkich, w log)
        sub = sub.copy()
        sub["lg"], sub["ls"] = np.log1p(sub.gus_n), np.log1p(sub.sat_n)
        dev = sub.groupby("woj_id")[["lg", "ls"]].transform(lambda x: x - x.mean())
        rho_within = spearmanr(dev.lg, dev.ls).statistic
        woj = sub.groupby("woj_id")[["gus_n", "gus_ha", "sat_n", "sat_ha"]].sum()
        rho_space = spearmanr(woj.gus_n, woj.sat_n).statistic
        woj["ratio"] = woj.sat_n / woj.gus_n.replace(0, np.nan)
        woj["name"] = [names.get(i, i) for i in woj.index]
        tot = sub[["gus_n", "gus_ha", "sat_n", "sat_ha"]].sum()
        res["groups"][g] = {
            "label": LABELS[g],
            "gus_n": int(tot.gus_n), "gus_ha": float(tot.gus_ha), "sat_n": int(tot.sat_n), "sat_ha": float(tot.sat_ha),
            "detect_ratio": float(tot.sat_n / tot.gus_n),
            "area_ratio": float(tot.sat_ha / tot.gus_ha) if tot.gus_ha else None,
            "rho_years": float(rho_years), "rho_within_woj": float(rho_within), "rho_between_woj": float(rho_space),
            "national": nat.astype(float).round(1).to_dict(orient="records"),
            "by_woj": woj.reset_index().sort_values("ratio", ascending=False)[
                ["woj_id", "name", "gus_n", "sat_n", "ratio", "gus_ha", "sat_ha"]].round(4).to_dict(orient="records"),
        }
    causes = db.query_df("""SELECT category, sum(count) n FROM official_fire_stats
                            WHERE category LIKE 'forest_cause_%%' AND year BETWEEN %s AND %s GROUP BY 1""", YEARS)
    forest_total = res["groups"]["forest"]["gus_n"]
    res["forest_causes"] = {r.category.replace("forest_cause_", ""): float(r.n / forest_total) for r in causes.itertuples()}
    return res


if __name__ == "__main__":
    import json
    s = summary()
    for g, v in s["groups"].items():
        print(g, json.dumps({k: v[k] for k in v if k not in ("national", "by_woj")}, ensure_ascii=False))
        print(pd.DataFrame(v["by_woj"]).head(16).to_string())
    print(s["forest_causes"])
