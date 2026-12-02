"""Poziomy zagrożenia 0–12 h (nowcast) i rekomendacje „najbliższe godziny”.

Progi godzinowe (jawne, nieskalibrowane — jak progi dobowe):
* porywy: jak w prognozie dobowej (55/70/90/110 km/h) → wichury i burze;
* burze: kod WMO 95 → umiarkowane, 96/99 (grad) → wysokie; potencjał wyładowań LPI (ICON-D2)
  0,5/2/5/10 J/kg → poziom 1–4 (bez porywów najwyżej wysokie); CAPE 1000/2000 J/kg → najwyżej umiarkowane
  („potencjał burzowy”, bo sama energia nie oznacza burzy);
* opad godzinowy 10/20/30/50 mm/h → powodzie i podtopienia (nawalny deszcz), jak w regule dobowej tylko
  w komórkach ze strefą ISOK, zabudową > 10% lub wodą/mokradłami.
"""
from __future__ import annotations

import pandas as pd

from .. import db
from . import engine

P_HOUR = [10, 20, 30, 50]       # mm/h
LPI = [0.5, 2, 5, 10]           # J/kg
CAPE = [1000, 2000]             # J/kg → poziom 1–2
REC_LEVEL = 3


def levels_row(r) -> list[tuple[str, int, str]]:
    """(zagrożenie, poziom, powód) dla jednego węzło-godziny."""
    out = []
    g = engine._lvl(r.gust, engine.GUST)
    if g:
        out.append(("wind", g, f"porywy do {r.gust:.0f} km/h"))
    if r.wcode in (95, 96, 99):
        out.append(("wind", 2 if r.wcode == 95 else 3, "burza" + ("" if r.wcode == 95 else " z gradem") + " (model)"))
    lp = engine._lvl(r.lpi, LPI)
    if lp:
        out.append(("wind", min(lp, 3) if not g else lp, f"potencjał wyładowań {r.lpi:.1f} J/kg"))
    cp = engine._lvl(r.cape, CAPE)
    if cp:
        out.append(("wind", cp, f"CAPE {r.cape:.0f} J/kg (potencjał burzowy)"))
    p = engine._lvl(r.precip, P_HOUR)
    if p:
        out.append(("flood", p, f"opad {r.precip:.0f} mm/h (nawalny)"))
    return out


def compute(raw: pd.DataFrame, cell_nodes: pd.DataFrame) -> pd.DataFrame:
    """raw: node_id, ts, precip, gust, cape, lpi, wcode → nowcast_cell (h3, ts, hazard, level, reasons)."""
    node_lv = []
    for r in raw.itertuples():
        for hz, lv, why in levels_row(r):
            node_lv.append((r.node_id, r.ts, hz, lv, why, r.run_at))
    if not node_lv:
        return pd.DataFrame(columns=["h3", "ts", "hazard", "level", "reasons", "run_at"])
    nl = pd.DataFrame(node_lv, columns=["node_id", "ts", "hazard", "level", "why", "run_at"])
    nl = nl.groupby(["node_id", "ts", "hazard"], as_index=False).agg(
        level=("level", "max"), reasons=("why", list), run_at=("run_at", "first"))
    m = cell_nodes[["h3", "node_id"]].merge(nl, on="node_id")
    if len(m):
        gate = db.query_df("""SELECT h3, coalesce(flood_q1_km2, 0) >= %s OR coalesce(lc_urban, 0) > 0.1
                                     OR coalesce(lc_water, 0) + coalesce(lc_wetland, 0) > 0.02 ok FROM grid_cell""",
                           (engine.ZONE_MIN_KM2,)).set_index("h3").ok
        m = m[(m.hazard != "flood") | m.h3.map(gate).fillna(False).astype(bool)]
    return m[["h3", "ts", "hazard", "level", "reasons", "run_at"]].reset_index(drop=True)


def hours() -> list[str]:
    rows = db.query_rows("SELECT DISTINCT ts FROM nowcast_raw ORDER BY ts")
    return [r["ts"].isoformat() for r in rows]


def recommendations() -> list[dict]:
    """Komendy powiatowe z poziomem ≥ wysokie w najbliższych 12 h: pierwsza godzina, szczyt, powody."""
    df = db.query_df("""SELECT n.h3, n.ts, n.hazard, n.level, n.reasons, g.kppsp_id, a.name area_name,
                               coalesce(g.buildings, 0) buildings
                        FROM nowcast_cell n JOIN grid_cell g USING (h3) LEFT JOIN admin_unit a ON a.id = g.kppsp_id
                        WHERE n.level >= %s""", (REC_LEVEL,))
    out = []
    for (kp, hz), g in df.groupby(["kppsp_id", "hazard"]):
        top = g.sort_values(["level", "ts"], ascending=[False, True]).iloc[0]
        why = list(dict.fromkeys(x for rs in g.sort_values("level", ascending=False).reasons for x in rs))[:4]
        out.append({"id": f"nowcast:{kp}:{hz}", "area_id": kp, "area_name": top.area_name, "hazard": hz,
                    "hazard_name": engine.HAZARDS[hz], "level": int(g.level.max()),
                    "level_name": engine.LEVELS[int(g.level.max())], "first": g.ts.min().isoformat(),
                    "peak": top.ts.isoformat(), "cells": sorted(g.h3.unique().tolist())[:60],
                    "n_cells": int(g.h3.nunique()), "buildings": int(g.drop_duplicates("h3").buildings.sum()),
                    "reasons": why,
                    "actions": (["Gotowość zastępów do usuwania skutków wiatru (PIL, SLRt), łączność z dyżurnymi gmin",
                                 "Komunikat dla mieszkańców (RCB/gminy): zabezpieczyć mienie, unikać lasów i drzew"]
                                if hz == "wind" else
                                ["Gotowość pomp (PNP) i worków z piaskiem w rejonach zabudowy",
                                 "Przegląd przepustów i miejsc znanych z podtopień, kontakt z zarządcami dróg"])})
    out.sort(key=lambda r: (-r["level"], r["first"], -r["buildings"]))
    for i, r in enumerate(out, 1):
        r["rank"] = i
    return out
