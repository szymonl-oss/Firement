"""Raport dla jednostki (nadleśnictwo, gmina, powiat, komenda PSP, województwo, RDLP).

Jedna strona, którą można wydrukować do PDF: historia pożarów, miejsca powtarzalne, sezonowość,
prognoza ryzyka na najbliższe dni, ekspozycja zabudowy, struktura lasu (BDL) i porównanie
z innymi jednostkami tego samego szczebla.
"""
from __future__ import annotations

from datetime import date

from .. import db

CELL_COL = {"woj": "g.woj_id", "pow": "g.pow_id", "gmi": "g.gmi_id", "nadl": "g.nadl_id", "kppsp": "g.kppsp_id"}
LEVEL_NAMES = {"woj": "województwo", "pow": "powiat", "gmi": "gmina", "nadl": "nadleśnictwo", "kppsp": "komenda powiatowa PSP",
               "rdlp": "regionalna dyrekcja LP"}


def _cell_filter(level: str) -> str:
    if level == "rdlp":
        return "('rdlp:' || split_part(split_part(g.nadl_id, ':', 2), '-', 1)) = %(id)s"
    return f"{CELL_COL[level]} = %(id)s"


def build(unit_id: str, today: date | None = None) -> dict:
    u = db.query_rows("""SELECT id, name, level, ST_Area(geom::geography)/1e6 km2,
                                ST_Y(ST_PointOnSurface(geom)) lat, ST_X(ST_PointOnSurface(geom)) lon,
                                ST_XMin(geom) x0, ST_YMin(geom) y0, ST_XMax(geom) x1, ST_YMax(geom) y1
                         FROM admin_unit WHERE id = %s""", (unit_id,))
    if not u:
        raise LookupError("nieznana jednostka")
    u = u[0]
    if u["level"] not in LEVEL_NAMES:
        raise ValueError("raport dostępny dla województw, powiatów, gmin, RDLP, nadleśnictw i komend PSP")
    f = _cell_filter(u["level"])
    p = {"id": unit_id}
    today = today or date.today()
    cells_cte = f"WITH cells AS (SELECT g.* FROM grid_cell g WHERE {f})"
    inc_cte = cells_cte + """, inc AS (SELECT i.* FROM incident i JOIN cells c ON c.h3 = i.h3_r6
                                       WHERE i.start_ts >= '2012-01-01'
                                         AND COALESCE(i.analyst_label,'') NOT IN ('not_fire','industrial'))"""

    terrain = db.query_rows(cells_cte + """
        SELECT count(*) n_cells, avg(lc_forest) forest, avg(lc_grass) grass, avg(lc_crop) crop, avg(lc_wetland) wetland,
               sum(buildings) buildings, sum(buildings_wui) buildings_wui,
               sum(bdl_n * bdl_pine) / NULLIF(sum(bdl_n),0) pine, sum(bdl_n * bdl_young) / NULLIF(sum(bdl_n),0) young_conif,
               sum(bdl_n * bdl_dry_site) / NULLIF(sum(bdl_n),0) dry_site, sum(bdl_n * bdl_age) / NULLIF(sum(bdl_n),0) stand_age,
               sum(bdl_n) bdl_points
        FROM cells""", p)[0]
    stations = db.query_rows(f"""
        SELECT count(*) FILTER (WHERE f.kind = 'PSP') psp, count(*) FILTER (WHERE f.kind <> 'PSP') osp
        FROM fire_station f JOIN admin_unit a ON a.id = %(id)s AND ST_Contains(a.geom, f.geom)""", p)[0]
    totals = db.query_rows(inc_cte + """
        SELECT count(*) n, round(sum(area_ha)) ha, count(*) FILTER (WHERE landcover LIKE 'las%%') forest,
               count(DISTINCT extract(year FROM start_ts)) years_with_fire,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY station_km) station_km_med,
               count(*) FILTER (WHERE buildings_2km >= 200) near_buildings,
               count(*) FILTER (WHERE analyst_label = 'confirmed_fire') confirmed
        FROM inc""", p)[0]
    yearly = db.query_rows(inc_cte + """
        SELECT extract(year FROM start_ts)::int AS year, count(*) incidents,
               count(*) FILTER (WHERE landcover LIKE 'las%%') forest,
               count(*) FILTER (WHERE landcover = 'łąki/nieużytki') grass,
               count(*) FILTER (WHERE landcover IN ('uprawy','mozaika rolna')) crop,
               count(*) FILTER (WHERE landcover = 'torfowisko/mokradło') wetland, round(sum(area_ha)) area_ha
        FROM inc GROUP BY 1 ORDER BY 1""", p)
    monthly = db.query_rows(inc_cte + """
        SELECT extract(month FROM start_ts)::int AS month, count(*) n FROM inc GROUP BY 1 ORDER BY 1""", p)
    hotspots = db.query_rows(inc_cte + """
        SELECT i.h3_r6 h3, gm.name gmina, count(DISTINCT extract(year FROM i.start_ts))::int years, count(*) n,
               round(sum(i.area_ha)) ha, mode() WITHIN GROUP (ORDER BY i.landcover) landcover,
               max(i.start_ts)::date last, ST_Y(ST_Centroid(c.geom)) lat, ST_X(ST_Centroid(c.geom)) lon
        FROM inc i JOIN cells c ON c.h3 = i.h3_r6 LEFT JOIN admin_unit gm ON gm.id = c.gmi_id
        GROUP BY i.h3_r6, gm.name, c.geom ORDER BY years DESC, n DESC LIMIT 8""", p)
    largest = db.query_rows(inc_cte + """
        SELECT i.id, i.start_ts::date d, i.landcover, round(i.area_ha) ha, i.n_days, i.severity, gm.name gmina
        FROM inc i LEFT JOIN admin_unit gm ON gm.id = i.gmi_id ORDER BY i.area_ha DESC LIMIT 8""", p)
    forecast = db.query_rows(cells_cte + """
        SELECT r.date, avg(r.p_fire) p_mean, max(r.p_fire) p_max, count(*) FILTER (WHERE r.risk_class >= 3) cells_high,
               max(r.risk_class) max_class, max(r.fwi) fwi_max
        FROM risk_daily r JOIN cells c ON c.h3 = r.h3
        WHERE r.date BETWEEN %(d0)s AND %(d0)s::date + 7 GROUP BY r.date ORDER BY r.date""", {**p, "d0": today})
    if not forecast:  # poza zakresem prognozy: ostatnie dostępne dni
        forecast = db.query_rows(cells_cte + """
            SELECT r.date, avg(r.p_fire) p_mean, max(r.p_fire) p_max, count(*) FILTER (WHERE r.risk_class >= 3) cells_high,
                   max(r.risk_class) max_class, max(r.fwi) fwi_max
            FROM risk_daily r JOIN cells c ON c.h3 = r.h3
            WHERE r.date > (SELECT max(date) FROM risk_daily) - 8 GROUP BY r.date ORDER BY r.date""", p)
    top_cells = db.query_rows(cells_cte + """
        SELECT r.h3, gm.name gmina, max(r.p_fire) p_max, max(r.risk_class) cls
        FROM risk_daily r JOIN cells c ON c.h3 = r.h3 LEFT JOIN admin_unit gm ON gm.id = c.gmi_id
        WHERE r.date = ANY(%(days)s) GROUP BY r.h3, gm.name ORDER BY p_max DESC LIMIT 5""",
                              {**p, "days": [r["date"] for r in forecast]})
    peers = db.query_rows(f"""
        WITH per AS (
          SELECT a.id, a.name, count(i.id) / (ST_Area(a.geom::geography)/1e8) per100
          FROM admin_unit a LEFT JOIN incident i ON i.{'woj' if u['level'] == 'rdlp' else u['level']}_id = a.id
               AND i.start_ts >= '2012-01-01'
          WHERE a.level = %(lvl)s GROUP BY a.id, a.name, a.geom)
        SELECT id, per100, rank() OVER (ORDER BY per100 DESC) rnk, count(*) OVER () n_units, avg(per100) OVER () avg100 FROM per""",
                          {"lvl": u["level"]}) if u["level"] in ("woj", "gmi", "nadl", "kppsp") else []
    me = next((r for r in peers if r["id"] == unit_id), None)
    feedback = db.query_rows(inc_cte + """
        SELECT f.label, count(*) n FROM feedback f WHERE f.revoked_at IS NULL
          AND f.hotspot_ids && (SELECT coalesce(array_agg(h.id), '{}') FROM hotspot h JOIN inc ON inc.id = h.incident_id)
        GROUP BY 1""", p)
    gus = db.query_rows("""SELECT year, category, count, area_ha FROM official_fire_stats
                           WHERE woj_id = %s AND category IN ('forest','agri','wasteland') ORDER BY year""", (unit_id,)) \
        if u["level"] == "woj" else []
    return {
        "unit": {**u, "level_name": LEVEL_NAMES[u["level"]]},
        "generated": today.isoformat(),
        "terrain": terrain, "stations": stations, "totals": totals,
        "density": {"per_100km2": me["per100"], "rank": me["rnk"], "of": me["n_units"], "avg": me["avg100"]} if me else None,
        "yearly": yearly, "monthly": monthly, "recurring": hotspots, "largest": largest,
        "forecast": forecast, "forecast_cells": top_cells, "feedback": feedback, "gus": gus,
    }
