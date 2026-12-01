"""Ekspozycja: zabudowa na styku las–osiedle (WUI) i dostępność remiz.

* WUI: komórka H3 r9 z budynkami, w której otoczeniu (~700 m) drzewa zajmują >= 50%.
* station_km: odległość centroidu komórki r6 do najbliższej remizy (PSP lub OSP).
"""
from __future__ import annotations

import logging

from .. import db
from ..ingest.landcover import sample_points

log = logging.getLogger(__name__)

WUI_FOREST = 0.50


def compute() -> None:
    bc = db.query_df("SELECT h3 AS id, ST_Y(geom) lat, ST_X(geom) lon FROM building_cell")
    if not bc.empty:
        lc = sample_points(bc).rename(columns={"id": "h3", "lc_forest": "forest_frac"})
        lc["is_wui"] = (lc.forest_frac >= WUI_FOREST) & (lc.lc_urban < 0.6)
        db.update_df(lc[["h3", "forest_frac", "is_wui"]], "building_cell", key="h3", columns=["forest_frac", "is_wui"])
        log.info("Komórki zabudowy WUI: %d / %d", int(lc.is_wui.sum()), len(lc))

    db.execute("""
        UPDATE grid_cell g SET buildings = COALESCE(s.n, 0), buildings_wui = COALESCE(s.n_wui, 0)
        FROM (SELECT g2.h3, sum(b.n) n, sum(b.n) FILTER (WHERE b.is_wui) n_wui
              FROM grid_cell g2 LEFT JOIN building_cell b ON b.h3_r6 = g2.h3 GROUP BY g2.h3) s
        WHERE g.h3 = s.h3""")
    db.execute("""
        UPDATE grid_cell g SET station_km = s.km FROM (
            SELECT g2.h3, (SELECT ST_Distance(g2.centroid::geography, f.geom::geography) / 1000
                           FROM fire_station f ORDER BY f.geom <-> g2.centroid LIMIT 1) km
            FROM grid_cell g2) s
        WHERE g.h3 = s.h3""")
    db.log_job("exposure", None)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    compute()
