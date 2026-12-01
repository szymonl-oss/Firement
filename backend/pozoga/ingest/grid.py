"""Budowa siatki analitycznej H3 dla Polski i przypisanie jednostek administracyjnych."""
from __future__ import annotations

import logging

import h3
import pandas as pd
from shapely import wkt as swkt
from shapely.geometry import mapping

from .. import db
from ..config import H3_GRID

log = logging.getLogger(__name__)


def build() -> int:
    country = db.query_df(
        "SELECT ST_AsText(ST_Buffer(ST_Union(geom)::geography, 3000)::geometry) w FROM admin_unit WHERE level='woj'"
    )["w"].iloc[0]
    geom = swkt.loads(country)
    cells = set()
    polys = getattr(geom, "geoms", [geom])
    for p in polys:
        cells |= set(h3.geo_to_cells(mapping(p), H3_GRID))
    log.info("Komórek H3 r%d: %d", H3_GRID, len(cells))

    rows = []
    for c in cells:
        boundary = h3.cell_to_boundary(c)  # (lat, lng)
        ring = ", ".join(f"{lng} {lat}" for lat, lng in boundary + (boundary[0],))
        lat, lng = h3.cell_to_latlng(c)
        rows.append({"h3": c, "wkt": f"POLYGON(({ring}))", "lat": lat, "lon": lng})
    df = pd.DataFrame(rows)
    db.execute("TRUNCATE grid_cell")
    db.upsert_df(df, "grid_cell", key=["h3"], columns=["h3", "wkt", "lat", "lon"],
                 geom_sql={"geom": "ST_GeomFromText(wkt, 4326)",
                           "centroid": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})

    # Usuń komórki, które nie przecinają Polski (bufor dodał nadmiar)
    db.execute("""
        DELETE FROM grid_cell g WHERE NOT EXISTS (
            SELECT 1 FROM admin_unit a WHERE a.level='woj' AND ST_Intersects(a.geom, g.geom))""")

    assign_units()
    n = int(db.query_df("SELECT count(*) n FROM grid_cell")["n"].iloc[0])
    db.log_job("grid", n)
    log.info("grid_cell: %d", n)
    return n


def assign_units(levels=("woj", "pow", "gmi", "nadl", "kppsp")) -> None:
    """Przypisanie jednostek: najpierw centroid, w razie braku – największe przecięcie."""
    for level in levels:
        col = f"{level}_id"
        db.execute(f"""
            UPDATE grid_cell g SET {col} = a.id FROM admin_unit a
            WHERE a.level = %s AND ST_Within(g.centroid, a.geom)""", (level,))
        db.execute(f"""
            UPDATE grid_cell g SET {col} = sub.id FROM (
                SELECT DISTINCT ON (g2.h3) g2.h3, a.id
                FROM grid_cell g2 JOIN admin_unit a ON a.level = %s AND ST_Intersects(a.geom, g2.geom)
                WHERE g2.{col} IS NULL
                ORDER BY g2.h3, ST_Area(ST_Intersection(a.geom, g2.geom)) DESC) sub
            WHERE g.h3 = sub.h3""", (level,))



if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build()
