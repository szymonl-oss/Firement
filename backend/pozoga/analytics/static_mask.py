"""Maska źródeł statycznych — usuwa z analizy anomalie termiczne przemysłu i energetyki.

Dwa kryteria (na komórkach H3 r8, ~0,74 km²):
1. FIRMS sam oznaczył wykrycia jako `type=2` (statyczne źródło lądowe) — min. 2 takie wykrycia.
   Maskujemy komórkę i jej bezpośrednich sąsiadów (zakłady są większe niż jedna komórka).
2. Własna heurystyka na historii: wykrycia w >= 4 różnych latach, w >= 6 różnych miesiącach
   kalendarzowych, w tym zimą (XI–II) w >= 2 latach. Pożary roślinności w Polsce są
   silnie sezonowe (wiosna, żniwa), więc całoroczna powtarzalność wskazuje na źródło techniczne.
"""
from __future__ import annotations

import logging

import h3
import pandas as pd

from .. import db

log = logging.getLogger(__name__)


def cell_wkt(cell: str) -> str:
    b = h3.cell_to_boundary(cell)
    return "POLYGON((" + ", ".join(f"{lng} {lat}" for lat, lng in b + (b[0],)) + "))"


def build() -> int:
    hs = db.query_df("""
        SELECT h3_r8, acq_date, firms_type FROM hotspot""")
    if hs.empty:
        return 0
    hs["acq_date"] = pd.to_datetime(hs["acq_date"])
    hs["year"] = hs.acq_date.dt.year
    hs["month"] = hs.acq_date.dt.month
    hs["winter"] = hs.month.isin([11, 12, 1, 2])

    rows = {}
    t2 = hs[hs.firms_type == 2].groupby("h3_r8").size()
    for cell, n in t2[t2 >= 2].items():
        for c in h3.grid_disk(cell, 1):
            rows.setdefault(c, {"h3_r8": c, "reason": "FIRMS type=2" + ("" if c == cell else " (sąsiad)")})

    g = hs.groupby("h3_r8").agg(years=("year", "nunique"), months=("month", "nunique"),
                                detections=("year", "size"))
    winter_years = hs[hs.winter].groupby("h3_r8")["year"].nunique()
    g["winter_years"] = winter_years.reindex(g.index).fillna(0)
    own = g[(g.years >= 4) & (g.months >= 6) & (g.winter_years >= 2)]
    for cell in own.index:
        if cell not in rows:
            rows[cell] = {"h3_r8": cell, "reason": "powtarzalność całoroczna"}

    df = pd.DataFrame(rows.values())
    df = df.merge(g[["years", "months", "detections"]], left_on="h3_r8", right_index=True, how="left")
    df["wkt"] = [cell_wkt(c) for c in df.h3_r8]
    db.execute("DELETE FROM static_source WHERE source = 'auto'")  # komórki dodane przez analityka zostają
    db.upsert_df(df, "static_source", key=["h3_r8"], columns=["h3_r8", "years", "months", "detections", "reason", "wkt"],
                 geom_sql={"geom": "ST_GeomFromText(wkt, 4326)"})
    db.execute("UPDATE hotspot SET is_static = false")
    db.execute("""UPDATE hotspot h SET is_static = true
                  WHERE h.firms_type = 2 OR EXISTS (SELECT 1 FROM static_source s WHERE s.h3_r8 = h.h3_r8)""")
    from ..ops.feedback import apply_mask_feedback
    apply_mask_feedback()
    n_static = int(db.query_df("SELECT count(*) n FROM hotspot WHERE is_static")["n"].iloc[0])
    log.info("Maska statyczna: %d komórek r8, %d hotspotów odfiltrowanych", len(df), n_static)
    db.log_job("static_mask", len(df))
    return len(df)


def apply_to_new() -> None:
    """Dla nowych (NRT) hotspotów — oznacz te w znanych źródłach statycznych."""
    db.execute("""UPDATE hotspot h SET is_static = true WHERE NOT h.is_static
                  AND EXISTS (SELECT 1 FROM static_source s WHERE s.h3_r8 = h.h3_r8)""")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build()
