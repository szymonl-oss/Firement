"""API systemu Delta: wspólny obraz sytuacji (wszystkie zagrożenia, siły, ostrzeżenia) i rekomendacje."""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..delta import engine, llm, resources
from .ops import _cached, _guard_write

router = APIRouter(prefix="/api/delta")


def _issued() -> date:
    r = db.query_rows("SELECT max(issued) d FROM delta_reco")
    h = db.query_rows("SELECT min(date) d FROM hazard_cell WHERE date >= current_date - 1")
    return (r and r[0]["d"]) or (h and h[0]["d"]) or date.today()


@router.get("/meta")
def meta():
    d0 = _issued()
    res = db.query_rows("SELECT bool_or(sample) s, count(*) n FROM ops_unit")[0]
    return {"issued": d0.isoformat(), "days": [(d0 + timedelta(days=k)).isoformat() for k in range(engine.HORIZON)],
            "hazards": engine.HAZARDS, "levels": engine.LEVELS, "equipment": resources.EQUIPMENT,
            "unit_status": resources.STATUS, "llm_provider": llm.provider_name(), "sample_resources": bool(res["s"]),
            "units": res["n"], "thresholds": {"gust_kmh": engine.GUST, "tmax_c": engine.TMAX, "tmin_c": engine.TMIN,
                                               "snow_cm": engine.SNOW, "precip_mm": engine.PRECIP}}


@router.get("/hazards")
def hazards(k: int = 0):
    """Komórki z poziomem ≥ 1 na dzień k (0..3): poziomy dla każdego zagrożenia."""
    d = _issued() + timedelta(days=k)
    rows = db.query_rows("""SELECT h3, jsonb_object_agg(hazard, level) lv, max(level) mx,
                                   (array_agg(hazard ORDER BY score DESC))[1] top
                            FROM hazard_cell WHERE date = %s GROUP BY h3""", (d,))
    return [{"h3": r["h3"], "lv": r["lv"], "mx": r["mx"], "top": r["top"]} for r in rows]


@router.get("/cell/{h3}")
def cell(h3: str):
    rows = db.query_rows("""SELECT date, hazard, level, reasons FROM hazard_cell WHERE h3 = %s AND date >= %s
                            ORDER BY date, level DESC""", (h3, _issued()))
    g = db.query_rows("""SELECT g.h3, g.t_psp, g.t_osp, g.n_psp_20, g.hydrants, g.buildings, g.lc_forest,
                                a.name pow, k.name kppsp
                         FROM grid_cell g LEFT JOIN admin_unit a ON a.id = g.pow_id LEFT JOIN admin_unit k ON k.id = g.kppsp_id
                         WHERE g.h3 = %s""", (h3,))
    if not g:
        raise HTTPException(404, "Nieznana komórka")
    reach = db.query_rows("""SELECT u.id, u.name, u.status, r.minutes,
                                    coalesce((SELECT jsonb_object_agg(type, count) FROM ops_equipment e WHERE e.unit_id = u.id), '{}') equipment
                             FROM station_reach r JOIN ops_unit u ON u.station_id = r.station_id
                             WHERE r.h3 = %s ORDER BY r.minutes LIMIT 8""", (h3,))
    for r in rows:
        r["date"] = r["date"].isoformat()
    return {"cell": g[0], "hazards": rows, "nearest_psp": reach}


@router.get("/recommendations")
def recommendations(area: str | None = None, hazard: str | None = None, limit: int = 100):
    where, p = ["issued = %s"], [_issued()]
    if area:
        where.append("area_id = %s")
        p.append(area)
    if hazard:
        where.append("hazard = %s")
        p.append(hazard)
    rows = db.query_rows(f"SELECT payload FROM delta_reco WHERE {' AND '.join(where)} ORDER BY rank LIMIT %s", p + [limit])
    return [r["payload"] for r in rows]


def hazard_summary(d0: date) -> list[dict]:
    rows = db.query_rows("""
        SELECT hazard, max(level) mx, count(DISTINCT h3) FILTER (WHERE level >= 2) c2,
               (array_agg(date ORDER BY level DESC, date))[1] peak
        FROM hazard_cell WHERE date >= %s GROUP BY hazard""", (d0,))
    reasons = db.query_rows("""
        SELECT hazard, r, count(*) n FROM hazard_cell, unnest(reasons) r WHERE date >= %s AND level >= 2
        GROUP BY 1, 2 ORDER BY 1, 3 DESC""", (d0,))
    top: dict[str, list[str]] = {}
    for r in reasons:
        if len(top.setdefault(r["hazard"], [])) < 3:
            top[r["hazard"]].append(r["r"].split(":")[0] if r["r"].startswith("wodowskaz") else r["r"])
    by = {r["hazard"]: r for r in rows}
    out = []
    for hz, name in engine.HAZARDS.items():
        r = by.get(hz, {"mx": 0, "c2": 0, "peak": None})
        out.append({"hazard": hz, "name": name, "max_level": r["mx"], "level_name": engine.LEVELS[r["mx"]],
                    "cells_2plus": r["c2"], "peak_date": r["peak"].isoformat() if r["peak"] else None,
                    "top_reasons": list(dict.fromkeys(top.get(hz, [])))})
    return out


@router.get("/summary")
def summary():
    d0 = _issued()
    return {"issued": d0.isoformat(), "hazards": hazard_summary(d0), "resources": resources.summary(),
            "recommendations": db.query_rows("SELECT kind, count(*) n FROM delta_reco WHERE issued = %s GROUP BY 1", (d0,))}


@router.get("/warnings")
def warnings():
    """Ostrzeżenia IMGW w horyzoncie z geometrią obszarów (uproszczoną)."""
    d0 = _issued()
    return _cached(f"warn:{d0}", 600, lambda: _warnings(d0))


def _warnings(d0: date) -> dict:
    ws = db.query_rows("""SELECT id, source, event, level, probability, valid_from, valid_to, areas, left(text, 600) text
                          FROM hazard_warning WHERE valid_to >= %s AND valid_from < %s ORDER BY level DESC, valid_from""",
                       (d0, d0 + timedelta(days=engine.HORIZON)))
    areas = sorted({a for w in ws for a in (w["areas"] or [])})
    geo = db.query_rows("""SELECT id, name, ST_AsGeoJSON(ST_SimplifyPreserveTopology(geom, 0.01), 3) g
                           FROM admin_unit WHERE id = ANY(%s)""", (areas,))
    by = {g["id"]: g for g in geo}
    feats = []
    for a in areas:
        if a not in by:
            continue
        here = [w for w in ws if a in (w["areas"] or [])]
        hz = [engine.warning_hazard(w["event"]) for w in here]
        lv = max(engine.warning_level(w["source"], w["level"], w["event"]) for w in here)
        feats.append({"type": "Feature", "geometry": json.loads(by[a]["g"]),
                      "properties": {"id": a, "name": by[a]["name"], "level": lv, "hazards": sorted({h for h in hz if h}),
                                     "events": sorted({w["event"] for w in here})}})
    for w in ws:
        w["valid_from"], w["valid_to"] = w["valid_from"].isoformat(), w["valid_to"].isoformat()
        w["hazard"] = engine.warning_hazard(w["event"])
        w["n_areas"] = len(w.pop("areas") or [])
    return {"warnings": ws, "areas": {"type": "FeatureCollection", "features": feats}}


@router.get("/hydro")
def hydro():
    rows = engine._hydro_status()
    out = []
    for r in rows.itertuples():
        lvl, why = engine.hydro_level(r)
        out.append({"id": r.id, "name": r.name, "river": r.river, "lat": round(r.lat, 4), "lon": round(r.lon, 4),
                    "level_cm": r.level_cm, "warn_cm": None if r.warn_cm != r.warn_cm else r.warn_cm,
                    "alarm_cm": None if r.alarm_cm != r.alarm_cm else r.alarm_cm, "status": lvl, "why": why,
                    "ts": r.ts.isoformat()})
    return out


@router.get("/units")
def units(kind: str | None = None):
    """Kompaktowa lista jednostek na mapę: [id, nazwa, rodzaj, ksrg, status, lat, lon, {sprzęt}]."""
    return [[u["id"], u["name"], u["kind"], u["ksrg"], u["status"], u["lat"], u["lon"], u["equipment"]]
            for u in resources.list_units(kind=kind)]


@router.get("/units/{uid}")
def unit(uid: str):
    u = resources.list_units_by_id(uid)
    if not u:
        raise HTTPException(404, "Nieznana jednostka")
    return u


@router.get("/points")
def points():
    try:
        return db.query_rows("""SELECT id, kind, subkind, name, round(ST_Y(geom)::numeric, 5) lat, round(ST_X(geom)::numeric, 5) lon
                                FROM ops_point""")
    except Exception:  # noqa: BLE001 — przed pierwszym przebiegiem OSM
        return []


@router.get("/briefing")
def briefing():
    d0 = _issued()

    def make():
        recs = recommendations(limit=15)
        ws = _warnings(d0)["warnings"]
        ctx = {"issued": d0.isoformat(), "hazard_summary": hazard_summary(d0), "recommendations": recs,
               "warnings": list(dict.fromkeys(f"{w['event']} ({w['n_areas']} obsz.)" for w in ws if w["level"] != -1)),
               "sample_resources": meta()["sample_resources"]}
        return llm.briefing(ctx)
    return _cached(f"brief:{d0}", 900, make)


# ------------------------------------------------------------------ zapis (rejestr sił i środków)
class UnitIn(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(PSP|OSP|inna)$")
    lat: float = Field(ge=48.9, le=55.0)
    lon: float = Field(ge=14.0, le=24.3)
    ksrg: bool = True
    staff_ready: int | None = Field(default=None, ge=0, le=500)
    status: str = "gotowa"
    status_note: str | None = Field(default=None, max_length=300)
    equipment: dict[str, int] = {}


@router.put("/units/{uid}")
def put_unit(uid: str, body: UnitIn):
    _guard_write()
    if body.status not in resources.STATUS:
        raise HTTPException(422, f"status: {', '.join(resources.STATUS)}")
    bad = [t for t in body.equipment if t not in resources.EQUIPMENT]
    if bad:
        raise HTTPException(422, f"nieznany sprzęt: {', '.join(bad)}")
    return resources.upsert_unit({**body.model_dump(), "id": uid})


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(default=None, max_length=300)


@router.post("/units/{uid}/status")
def post_status(uid: str, body: StatusIn):
    _guard_write()
    try:
        resources.set_status(uid, body.status, body.note)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return resources.list_units_by_id(uid)


@router.delete("/units/{uid}")
def del_unit(uid: str):
    _guard_write()
    resources.delete_unit(uid)
    return {"ok": True}


@router.post("/units/import")
def import_units(csv_text: str = Body(..., media_type="text/csv", max_length=5_000_000)):
    _guard_write()
    try:
        return resources.import_csv(csv_text)
    except Exception as e:  # noqa: BLE001 — błędny plik
        raise HTTPException(422, f"nie udało się odczytać CSV: {e}") from e


@router.post("/run")
def run_engine():
    _guard_write()
    return engine.run()
