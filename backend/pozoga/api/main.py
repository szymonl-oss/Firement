"""Pożoga API — warstwa dostępu do ontologii, analityki i map."""
from __future__ import annotations

import json
import math
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import db
from ..analytics.fwi import effis_class
from ..analytics.spread import ellipse
from ..model.predict import CLASS_NAMES
from ..ontology.links import OBJECT_TYPES

app = FastAPI(title="Pożoga API", version="0.1.0",
              description="Platforma analityczna pożarów przyrodniczych w Polsce (dane otwarte).")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

REPORTS = Path(__file__).resolve().parents[3] / "reports"
WEB_DIST = Path(__file__).resolve().parents[3] / "web" / "dist"


def _fc(rows: list[dict], geom_key: str = "geometry") -> dict:
    feats = []
    for r in rows:
        g = r.pop(geom_key)
        feats.append({"type": "Feature", "geometry": json.loads(g) if isinstance(g, str) else g, "properties": r})
    return {"type": "FeatureCollection", "features": feats}


def _jsonable(rows: list[dict]) -> list[dict]:
    for r in rows:
        for k, v in list(r.items()):
            if isinstance(v, (date,)):
                r[k] = v.isoformat()
            elif isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                r[k] = None
    return rows


# ------------------------------------------------------------------ status / KPI
@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/meta")
def meta():
    r = db.query_rows("""
        SELECT (SELECT min(date) FROM risk_daily) risk_from, (SELECT max(date) FROM risk_daily) risk_to,
               (SELECT max(date) FROM weather_daily WHERE NOT is_forecast) weather_obs_to,
               (SELECT max(date) FROM weather_daily) weather_to,
               (SELECT min(acq_date) FROM hotspot) hotspots_from, (SELECT max(acq_date) FROM hotspot) hotspots_to,
               (SELECT count(*) FROM incident) incidents, (SELECT count(*) FROM fire_station) stations,
               COALESCE((SELECT min(date) FROM weather_daily WHERE is_forecast AND date >= current_date),
                        (SELECT max(date) FROM risk_daily WHERE date <= current_date)) default_day""")[0]
    jobs = db.query_rows("""SELECT DISTINCT ON (job) job, finished_at, rows, status FROM ingest_log
                            ORDER BY job, finished_at DESC""")
    return {**_jsonable([r])[0], "jobs": [{**j, "finished_at": j["finished_at"].isoformat()} for j in jobs],
            "risk_classes": CLASS_NAMES, "object_types": OBJECT_TYPES}


@app.get("/api/summary")
def summary(day: date | None = None):
    day = day or date.today()
    k = db.query_rows("""
        SELECT
          (SELECT count(*) FROM incident WHERE start_ts::date <= %(d)s AND end_ts >= (%(d)s::date - interval '36 hours')) active,
          (SELECT count(*) FROM hotspot WHERE NOT is_static AND acq_date BETWEEN %(d)s::date - 1 AND %(d)s) hs_24h,
          (SELECT count(*) FROM hotspot WHERE NOT is_static AND acq_date BETWEEN %(d)s::date - 7 AND %(d)s) hs_7d,
          (SELECT count(*) FROM hotspot WHERE is_static AND acq_date BETWEEN %(d)s::date - 7 AND %(d)s) hs_static_7d,
          (SELECT count(*) FROM incident WHERE extract(year FROM start_ts) = extract(year FROM %(d)s::date)
                                          AND start_ts::date <= %(d)s) incidents_ytd,
          (SELECT round(sum(area_ha)) FROM incident WHERE extract(year FROM start_ts) = extract(year FROM %(d)s::date)
                                          AND start_ts::date <= %(d)s) area_ytd,
          (SELECT max(fwi) FROM weather_daily WHERE date = %(d)s) fwi_max,
          (SELECT round(avg(fwi)::numeric, 1) FROM weather_daily WHERE date = %(d)s) fwi_mean
    """, {"d": day})[0]
    dist = db.query_rows("SELECT risk_class, count(*) n FROM risk_daily WHERE date=%s GROUP BY 1 ORDER BY 1", (day,))
    top = db.query_rows("""
        SELECT a.id, a.name, w.name AS woj, round(max(r.p_fire)::numeric, 4) p_max, round(avg(r.p_fire)::numeric, 5) p_mean,
               sum(g.buildings_wui) wui
        FROM risk_daily r JOIN grid_cell g ON g.h3 = r.h3 JOIN admin_unit a ON a.id = g.pow_id
        LEFT JOIN admin_unit w ON w.id = g.woj_id
        WHERE r.date = %s GROUP BY a.id, a.name, w.name ORDER BY avg(r.p_fire) DESC LIMIT 10""", (day,))
    fwi_cls = effis_class(float(k["fwi_max"])) if k["fwi_max"] is not None else None
    return _jsonable([{**k, "fwi_max_class": fwi_cls, "date": day.isoformat(),
                       "risk_distribution": dist, "top_powiaty": _jsonable(top)}])[0]


# ------------------------------------------------------------------ ryzyko
@app.get("/api/risk")
def risk(day: date | None = None):
    day = day or date.today()
    rows = db.query_rows("""SELECT h3, p_fire p, risk_class c, round(fwi::numeric,1) fwi, exposure e
                            FROM risk_daily WHERE date = %s""", (day,))
    return JSONResponse(_jsonable(rows), headers={"Cache-Control": "max-age=300"})


@app.get("/api/risk/cell/{h3}")
def risk_cell(h3: str, days: int = 30):
    cell = db.query_rows("""
        SELECT g.h3, g.lc_forest, g.lc_grass, g.lc_crop, g.lc_wetland, g.lc_urban, g.buildings, g.buildings_wui,
               g.road_km, g.rail_km, round(g.station_km::numeric,1) station_km, g.weather_point,
               w.name woj, p.name pow, gm.name gmi, n.name nadl, k.name kppsp, s.name station
        FROM grid_cell g LEFT JOIN admin_unit w ON w.id=g.woj_id LEFT JOIN admin_unit p ON p.id=g.pow_id
        LEFT JOIN admin_unit gm ON gm.id=g.gmi_id LEFT JOIN admin_unit n ON n.id=g.nadl_id
        LEFT JOIN admin_unit k ON k.id=g.kppsp_id LEFT JOIN imgw_station s ON s.id = g.weather_point::text
        WHERE g.h3=%s""", (h3,))
    if not cell:
        raise HTTPException(404)
    series = db.query_rows("""SELECT date, p_fire, risk_class, fwi FROM risk_daily WHERE h3=%s
                              ORDER BY date DESC LIMIT %s""", (h3, days))
    hist = db.query_rows("""SELECT extract(year FROM start_ts)::int y, count(*) n, round(sum(area_ha)) ha
                            FROM incident WHERE h3_r6=%s GROUP BY 1 ORDER BY 1""", (h3,))
    return {"cell": _jsonable(cell)[0], "series": _jsonable(series[::-1]), "incident_history": hist}


# ------------------------------------------------------------------ incydenty i wykrycia
@app.get("/api/incidents")
def incidents(start: date, end: date, min_area: float = 0, landcover: str | None = None, limit: int = 5000):
    rows = db.query_rows("""
        SELECT i.id, i.start_ts, i.end_ts, i.n_hotspots, i.n_days, round(i.area_ha::numeric) area_ha,
               round(i.sum_frp::numeric) frp, i.landcover, i.severity, i.is_active,
               round(i.fwi_at_start::numeric,1) fwi, i.buildings_2km, round(i.station_km::numeric,1) station_km,
               g.name gmina, ST_AsGeoJSON(i.centroid, 5) geometry
        FROM incident i LEFT JOIN admin_unit g ON g.id = i.gmi_id
        WHERE i.start_ts::date <= %(e)s AND i.end_ts::date >= %(s)s AND COALESCE(i.area_ha,0) >= %(a)s
          AND (%(lc)s::text IS NULL OR i.landcover = %(lc)s)
        ORDER BY i.area_ha DESC NULLS LAST LIMIT %(l)s""",
                         {"s": start, "e": end, "a": min_area, "lc": landcover, "l": limit})
    for r in rows:
        r["start_ts"] = r["start_ts"].isoformat()
        r["end_ts"] = r["end_ts"].isoformat()
    return _fc(_jsonable(rows))


@app.get("/api/hotspots")
def hotspots(start: date, end: date, include_static: bool = False, limit: int = 20000):
    rows = db.query_rows("""
        SELECT id, source, acq_ts, frp, is_static, incident_id, ST_AsGeoJSON(geom, 5) geometry
        FROM hotspot WHERE acq_date BETWEEN %s AND %s AND (%s OR NOT is_static)
        ORDER BY acq_ts DESC LIMIT %s""", (start, end, include_static, limit))
    for r in rows:
        r["acq_ts"] = r["acq_ts"].isoformat()
    return _fc(rows)


@app.get("/api/incidents/{iid}")
def incident(iid: int):
    rows = db.query_rows("""
        SELECT i.*, ST_AsGeoJSON(i.hull, 5) hull_geojson, ST_Y(i.centroid) lat, ST_X(i.centroid) lon,
               w.name woj, g.name gmina, n.name nadlesnictwo, k.name kppsp, f.name station_name, f.kind station_kind
        FROM incident i LEFT JOIN admin_unit w ON w.id=i.woj_id LEFT JOIN admin_unit g ON g.id=i.gmi_id
        LEFT JOIN admin_unit n ON n.id=i.nadl_id LEFT JOIN admin_unit k ON k.id=i.kppsp_id
        LEFT JOIN fire_station f ON f.id=i.station_id WHERE i.id=%s""", (iid,))
    if not rows:
        raise HTTPException(404, "Brak incydentu")
    r = rows[0]
    r.pop("centroid", None)
    r.pop("hull", None)
    r["hull_geojson"] = json.loads(r["hull_geojson"]) if r["hull_geojson"] else None
    for k in ("start_ts", "end_ts"):
        r[k] = r[k].isoformat()
    hs = db.query_rows("""SELECT source, acq_ts, frp, lat, lon, daynight FROM hotspot WHERE incident_id=%s
                          ORDER BY acq_ts""", (iid,))
    for h in hs:
        h["acq_ts"] = h["acq_ts"].isoformat()
    weather = db.query_rows("""
        SELECT w.date, w.t_noon, w.rh_noon, w.wind_noon, w.wdir_noon, w.precip, w.ffmc, w.dmc, w.dc, w.isi, w.bui, w.fwi,
               w.dry_days, s.name station
        FROM grid_cell g JOIN weather_daily w ON w.point_id = g.weather_point
        LEFT JOIN imgw_station s ON s.id = g.weather_point::text
        WHERE g.h3 = %s AND w.date BETWEEN %s::date - 14 AND %s::date + 2 ORDER BY w.date""",
                            (r["h3_r6"], r["start_ts"][:10], r["end_ts"][:10]))
    return {"incident": _jsonable([r])[0], "hotspots": hs, "weather": _jsonable(weather),
            "links": ontology_links("incident", str(iid))}


@app.get("/api/scenario/{iid}")
def scenario(iid: int, hours: str = "1,3,6"):
    r = db.query_rows("""
        SELECT ST_Y(i.centroid) lat, ST_X(i.centroid) lon, i.landcover, w.isi, w.wind_noon, w.wdir_noon, w.ffmc, w.date
        FROM incident i JOIN grid_cell g ON g.h3 = i.h3_r6
        LEFT JOIN weather_daily w ON w.point_id = g.weather_point AND w.date = i.start_ts::date
        WHERE i.id=%s""", (iid,))
    if not r:
        raise HTTPException(404)
    r = r[0]
    isi = r["isi"] if r["isi"] is not None else 5.0
    wind = r["wind_noon"] if r["wind_noon"] is not None else 10.0
    wdir = r["wdir_noon"] if r["wdir_noon"] is not None else 270.0
    feats = [ellipse(r["lat"], r["lon"], isi, wind, wdir, float(h), r["landcover"]) for h in hours.split(",")]
    return {"type": "FeatureCollection", "features": feats[::-1],
            "inputs": {"isi": isi, "wind_kmh": wind, "wind_from": wdir, "landcover": r["landcover"],
                       "date": r["date"].isoformat() if r["date"] else None},
            "disclaimer": "Model poglądowy (elipsa FBP): jednorodne paliwo, stały wiatr, bez działań gaśniczych."}


# ------------------------------------------------------------------ warstwy referencyjne
@app.get("/api/stations")
def stations():
    rows = db.query_rows("SELECT id, name, kind, ST_AsGeoJSON(geom, 5) geometry FROM fire_station")
    return JSONResponse(_fc(rows), headers={"Cache-Control": "max-age=3600"})


@app.get("/api/static_sources")
def static_sources():
    rows = db.query_rows("SELECT h3_r8 id, reason, years, detections, ST_AsGeoJSON(geom, 5) geometry FROM static_source")
    return JSONResponse(_fc(rows), headers={"Cache-Control": "max-age=3600"})


@app.get("/api/admin")
def admin(level: str = Query("woj", pattern="^(woj|pow|gmi|rdlp|nadl|kppsp)$"), simplify: float = 0.005):
    rows = db.query_rows("""SELECT id, name, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, %s), 4) geometry
                            FROM admin_unit WHERE level=%s""", (simplify, level))
    return JSONResponse(_fc(rows), headers={"Cache-Control": "max-age=86400"})


@app.get("/api/weather_points")
def weather_points(day: date | None = None):
    day = day or date.today()
    rows = db.query_rows("""
        SELECT p.id, s.name, w.fwi, w.isi, w.ffmc, w.dc, w.t_noon, w.rh_noon, w.wind_noon, w.is_forecast,
               ST_AsGeoJSON(p.geom, 4) geometry
        FROM weather_point p LEFT JOIN imgw_station s ON s.id = p.id::text
        LEFT JOIN weather_daily w ON w.point_id = p.id AND w.date = %s""", (day,))
    return _fc(_jsonable(rows))


@app.get("/api/weather/{point_id}")
def weather_series(point_id: int, start: date, end: date):
    rows = db.query_rows("""SELECT date, t_noon, rh_noon, wind_noon, precip, ffmc, dmc, dc, isi, bui, fwi, is_forecast
                            FROM weather_daily WHERE point_id=%s AND date BETWEEN %s AND %s ORDER BY date""",
                         (point_id, start, end))
    return _jsonable(rows)


@app.get("/api/forest_danger")
def forest_danger(day: date | None = None):
    rows = db.query_rows("""SELECT DISTINCT ON (zone_id) date, hour, zone_id, zone_name, degree FROM forest_danger
                            WHERE date <= %s ORDER BY zone_id, date DESC, hour DESC""", (day or date.today(),))
    return _jsonable(rows)


# ------------------------------------------------------------------ ontologia
def ontology_links(otype: str, oid: str) -> list[dict]:
    out = db.query_rows("""
        SELECT l.rel, l.dst_type AS type, l.dst_id AS id, l.props, 'out' AS dir,
               COALESCE(a.name, f.name, s.name,
                        CASE WHEN l.dst_type='incident' THEN 'Incydent ' || i.start_ts::date || ' (' || i.landcover || ')' END,
                        l.dst_id) AS label,
               a.level
        FROM links l
        LEFT JOIN admin_unit a ON l.dst_type='admin_unit' AND a.id=l.dst_id
        LEFT JOIN fire_station f ON l.dst_type='fire_station' AND f.id::text=l.dst_id
        LEFT JOIN imgw_station s ON l.dst_type='weather_point' AND s.id=l.dst_id
        LEFT JOIN incident i ON l.dst_type='incident' AND i.id::text=l.dst_id
        WHERE l.src_type=%s AND l.src_id=%s
        UNION ALL
        SELECT l.rel, l.src_type, l.src_id, l.props, 'in',
               CASE WHEN l.src_type='incident' THEN 'Incydent ' || i.start_ts::date || ' (' || i.landcover || ')' ELSE l.src_id END,
               NULL
        FROM links l LEFT JOIN incident i ON l.src_type='incident' AND i.id::text=l.src_id
        WHERE l.dst_type=%s AND l.dst_id=%s
        LIMIT 500""", (otype, oid, otype, oid))
    return out


@app.get("/api/ontology/{otype}/{oid}")
def ontology_object(otype: str, oid: str):
    if otype == "incident":
        return incident(int(oid))
    if otype == "admin_unit":
        a = db.query_rows("""SELECT id, level, code, name, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom,0.002),4) geom,
                                    round((ST_Area(geom::geography)/1e6)::numeric) km2 FROM admin_unit WHERE id=%s""", (oid,))
        if not a:
            raise HTTPException(404)
        a = a[0]
        a["geom"] = json.loads(a["geom"])
        col = {"woj": "woj_id", "pow": "pow_id", "gmi": "gmi_id", "nadl": "nadl_id", "kppsp": "kppsp_id"}.get(a["level"])
        stats = {}
        if col:
            stats = db.query_rows(f"""
                SELECT count(*) n_incidents, round(sum(area_ha)) area_ha,
                       count(*) FILTER (WHERE landcover LIKE 'las%%') n_forest,
                       count(*) FILTER (WHERE start_ts >= now() - interval '365 days') n_last_year
                FROM incident WHERE {col} = %s""", (oid,))[0] if col != "pow_id" else db.query_rows("""
                SELECT count(*) n_incidents, round(sum(i.area_ha)) area_ha,
                       count(*) FILTER (WHERE i.landcover LIKE 'las%%') n_forest,
                       count(*) FILTER (WHERE i.start_ts >= now() - interval '365 days') n_last_year
                FROM incident i JOIN grid_cell g ON g.h3 = i.h3_r6 WHERE g.pow_id = %s""", (oid,))[0]
            cells = db.query_rows(f"""SELECT count(*) n_cells, round(avg(lc_forest)::numeric,3) forest,
                                             sum(buildings) buildings, sum(buildings_wui) buildings_wui,
                                             count(DISTINCT weather_point) weather_points
                                      FROM grid_cell WHERE {col} = %s""", (oid,))[0]
            stations = db.query_rows("""SELECT count(*) FILTER (WHERE kind='PSP') psp, count(*) FILTER (WHERE kind='OSP') osp,
                                               count(*) total FROM fire_station f JOIN admin_unit a ON ST_Within(f.geom, a.geom)
                                        WHERE a.id=%s""", (oid,))[0]
            stats = {**stats, **cells, "stations": stations}
            top = db.query_rows(f"""SELECT id, start_ts::date d, round(area_ha) area_ha, landcover, severity FROM incident
                                    WHERE {col if col != 'pow_id' else 'h3_r6'} {'= %s' if col != 'pow_id' else 'IN (SELECT h3 FROM grid_cell WHERE pow_id = %s)'}
                                    ORDER BY area_ha DESC NULLS LAST LIMIT 10""", (oid,))
            stats["largest_incidents"] = _jsonable(top)
        return {"type": "admin_unit", "object": a, "stats": _jsonable([stats])[0] if stats else {},
                "links": ontology_links(otype, oid)}
    if otype == "fire_station":
        f = db.query_rows("""SELECT id, name, kind, ST_Y(geom) lat, ST_X(geom) lon FROM fire_station WHERE id=%s""", (int(oid),))
        if not f:
            raise HTTPException(404)
        return {"type": otype, "object": f[0], "links": ontology_links(otype, oid)}
    if otype == "grid_cell":
        return risk_cell(oid)
    if otype == "weather_point":
        s = db.query_rows("SELECT id, name, ST_Y(geom) lat, ST_X(geom) lon FROM imgw_station WHERE id=%s", (oid,))
        return {"type": otype, "object": s[0] if s else {"id": oid}, "links": ontology_links(otype, oid)}
    raise HTTPException(404, f"Nieznany typ obiektu {otype}")


from .infra import SEARCH_KINDS as INFRA_SEARCH_KINDS  # noqa: E402
from ..ingest.infra import KINDS as INFRA_KINDS  # noqa: E402


_PL_FROM, _PL_TO = "ąćęłńóśźż", "acelnoszz"
_PL_NAME = f"translate(lower(name), '{_PL_FROM}', '{_PL_TO}') LIKE %s"


@app.get("/api/search")
def search(q: str = Query(min_length=2)):
    # bez polskich znaków po obu stronach: „gdansk” znajduje „Gdańsk” (polecenia z wyspy i z rozpoznanej mowy)
    like = f"%{q.lower().translate(str.maketrans(_PL_FROM, _PL_TO))}%"
    units = db.query_rows(f"""SELECT 'admin_unit' AS type, id, name AS label, level AS sub,
                                    ST_Y(ST_PointOnSurface(geom)) lat, ST_X(ST_PointOnSurface(geom)) lon
                             FROM admin_unit WHERE {_PL_NAME} ORDER BY length(name) LIMIT 15""", (like,))
    st = db.query_rows(f"""SELECT 'fire_station' AS type, id::text, name AS label, kind AS sub, ST_Y(geom) lat, ST_X(geom) lon
                          FROM fire_station WHERE {_PL_NAME} LIMIT 10""", (like,))
    try:
        inf = db.query_rows(f"""SELECT 'infra' AS type, id, name AS label, kind AS sub, lat, lon FROM infra
                                WHERE {_PL_NAME} AND kind = ANY(%s) AND crit >= 3
                                ORDER BY length(name) LIMIT 10""", (like, list(INFRA_SEARCH_KINDS)))
    except Exception:  # noqa: BLE001 — brak tabeli infra
        inf = []
    for r in inf:
        r["sub"] = INFRA_KINDS[r["sub"]][0].lower()
    return units + st + inf


# ------------------------------------------------------------------ analityka
@app.get("/api/stats/yearly")
def stats_yearly():
    return db.query_rows("""
        SELECT extract(year FROM start_ts)::int AS year, count(*) incidents, round(sum(area_ha)) area_ha,
               count(*) FILTER (WHERE landcover LIKE 'las%%') forest,
               count(*) FILTER (WHERE landcover = 'łąki/nieużytki') grass,
               count(*) FILTER (WHERE landcover IN ('uprawy','mozaika rolna')) crop,
               count(*) FILTER (WHERE landcover = 'torfowisko/mokradło') wetland
        FROM incident WHERE start_ts >= '2012-01-01' GROUP BY 1 ORDER BY 1""")


@app.get("/api/stats/seasonality")
def stats_seasonality():
    return db.query_rows("""
        SELECT extract(month FROM acq_date)::int AS month,
               count(*) FILTER (WHERE NOT is_static) / 14.0 AS veg_per_year,
               count(*) FILTER (WHERE is_static) / 14.0 AS static_per_year
        FROM hotspot WHERE source = 'VIIRS_SNPP' AND acq_date BETWEEN '2012-01-01' AND '2025-12-31'
        GROUP BY 1 ORDER BY 1""")


@app.get("/api/stats/weekday")
def stats_weekday():
    return db.query_rows("""
        SELECT extract(isodow FROM start_ts)::int AS dow,
               count(*) FILTER (WHERE landcover IN ('łąki/nieużytki','uprawy','mozaika rolna')) AS agri,
               count(*) FILTER (WHERE landcover LIKE 'las%%') AS forest
        FROM incident WHERE start_ts >= '2012-01-01' GROUP BY 1 ORDER BY 1""")


@app.get("/api/stats/regions")
def stats_regions(level: str = "woj", order: str = Query("incidents", pattern="^(incidents|forest|area_ha|per_100km2)$")):
    col = {"woj": "woj_id", "nadl": "nadl_id", "kppsp": "kppsp_id", "gmi": "gmi_id"}.get(level, "woj_id")
    return db.query_rows(f"""
        SELECT a.id, a.name, count(*) incidents, round(sum(i.area_ha)) area_ha,
               count(*) FILTER (WHERE i.landcover LIKE 'las%%') forest,
               round((count(*) / (ST_Area(a.geom::geography) / 1e8))::numeric, 2) per_100km2
        FROM incident i JOIN admin_unit a ON a.id = i.{col}
        WHERE i.start_ts >= '2012-01-01'
        GROUP BY a.id, a.name, a.geom ORDER BY {order} DESC LIMIT 50""")


@app.get("/api/report/model")
def model_report():
    p = REPORTS / "model_metrics.json"
    if not p.exists():
        raise HTTPException(404, "Model nie został jeszcze wytrenowany")
    return json.loads(p.read_text())


@app.get("/api/alerts")
def alerts(day: date | None = None):
    day = day or date.today()
    rows = db.query_rows("""
        SELECT i.id, i.start_ts, i.end_ts, i.landcover, i.severity, round(i.area_ha::numeric) area_ha, i.buildings_2km,
               round(i.station_km::numeric,1) station_km, g.name gmina, r.p_fire, r.risk_class
        FROM incident i LEFT JOIN admin_unit g ON g.id = i.gmi_id
        LEFT JOIN risk_daily r ON r.h3 = i.h3_r6 AND r.date = %(d)s
        WHERE i.end_ts >= %(d)s::date - interval '3 days' AND i.start_ts::date <= %(d)s
        ORDER BY (COALESCE(r.risk_class,0) * 10 + LEAST(COALESCE(i.buildings_2km,0), 5000) / 500) DESC, i.end_ts DESC
        LIMIT 50""", {"d": day})
    out = []
    for r in rows:
        reasons = []
        if (r["risk_class"] or 0) >= 3:
            reasons.append("wysokie ryzyko w komórce")
        if (r["buildings_2km"] or 0) >= 200:
            reasons.append(f"{r['buildings_2km']} budynków w promieniu 2 km")
        if r["landcover"] and r["landcover"].startswith("las"):
            reasons.append("pożar w lesie")
        if r["landcover"] == "torfowisko/mokradło":
            reasons.append("torfowisko — ryzyko pożaru podziemnego")
        r["reasons"] = reasons
        r["start_ts"] = r["start_ts"].isoformat()
        r["end_ts"] = r["end_ts"].isoformat()
        out.append(r)
    return out


# ------------------------------------------------------------------ warstwa operacyjna
from .area import router as area_router  # noqa: E402
from .delta import router as delta_router  # noqa: E402
from .infra import router as infra_router  # noqa: E402
from .auth import middleware as auth_middleware  # noqa: E402
from .auth import router as auth_router  # noqa: E402
from .ops import router as ops_router  # noqa: E402
from .team import router as team_router  # noqa: E402
from .live import router as live_router  # noqa: E402
from .calls import router as calls_router  # noqa: E402
from .ai import router as ai_router  # noqa: E402
from .sluzba import router as sluzba_router  # noqa: E402
from .attention import router as attention_router  # noqa: E402
from .routing import router as routing_router  # noqa: E402
from .swarm import router as swarm_router  # noqa: E402
from .plans import router as plans_router  # noqa: E402
from .objects_pl import router as objects_pl_router  # noqa: E402
from .osint import router as osint_router  # noqa: E402

app.middleware("http")(auth_middleware)
app.include_router(auth_router)
app.include_router(ops_router)
app.include_router(area_router)
app.include_router(attention_router)
app.include_router(delta_router)
app.include_router(infra_router)
app.include_router(team_router)
app.include_router(live_router)
app.include_router(calls_router)
app.include_router(ai_router)
app.include_router(sluzba_router)
app.include_router(routing_router)
app.include_router(swarm_router)
app.include_router(plans_router)
app.include_router(objects_pl_router)
app.include_router(osint_router)


def _ai_observer_loop():
    """Obserwator akcji w procesie API (POZOGA_AI_OBSERVER=api) — gdy nie działa worker z harmonogramem."""
    import threading

    def loop():
        import logging
        import time as _t
        from ..ai import observer
        while True:
            try:
                observer.run()
            except Exception as e:  # noqa: BLE001
                logging.getLogger("pozoga.ai").warning("obserwator: %s", e)
            _t.sleep(60)
    threading.Thread(target=loop, name="ai-observer", daemon=True).start()


if __import__("os").environ.get("POZOGA_AI_OBSERVER", "").lower() == "api":
    _ai_observer_loop()


# ------------------------------------------------------------------ frontend (build produkcyjny)
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = WEB_DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(WEB_DIST / "index.html")
