"""Endpointy operacyjne: walidacja z GUS, spalone obszary, uwagi analityka, subskrypcje, raport jednostki."""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db
from ..analytics import validation
from ..ops import alerts, feedback, unit_report

router = APIRouter(prefix="/api")
READ_ONLY = os.environ.get("POZOGA_READ_ONLY") == "1"
_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def _guard_write(perm: str | None = None) -> dict | None:
    """Zapis: instancja nie tylko do odczytu + (przy kontach) zalogowany użytkownik z uprawnieniem `perm`."""
    if READ_ONLY:
        raise HTTPException(403, "Instancja tylko do odczytu")
    if perm is None:
        return None
    from .auth import require
    return require(perm)


def _audit(action: str, otype: str | None, oid: str | None, payload: dict, area: str | None = None) -> None:
    from .. import auth
    if auth.enabled():
        auth.audit(action, otype, oid, payload, area)


def _author(u: dict | None, typed: str | None) -> str | None:
    """Podpis z konta; bez kont (POZOGA_AUTH=0) — tekst z formularza."""
    from .. import auth
    return auth.signature(u) if u else typed


# ------------------------------------------------------------------ walidacja
@router.get("/stats/validation")
def stats_validation():
    return _cached("validation", 3600, validation.summary)


# ------------------------------------------------------------------ spalone obszary
@router.get("/burned/{incident_id}")
def burned(incident_id: int):
    r = db.query_rows("""SELECT incident_id, pre_scene, pre_date, post_scene, post_date, burned_ha, burned_ha_low, dnbr_mean,
                                severity_share, valid_share, status, ST_AsGeoJSON(geom, 5) geom
                         FROM burned_area WHERE incident_id = %s""", (incident_id,))
    if not r:
        raise HTTPException(404, "Brak analizy Sentinel-2 dla tego incydentu")
    r = r[0]
    r["geom"] = json.loads(r["geom"]) if r["geom"] else None
    for k in ("pre_date", "post_date"):
        r[k] = r[k].isoformat() if r[k] else None
    return r


@router.get("/stats/burned")
def stats_burned():
    rows = db.query_rows("""
        SELECT b.incident_id, i.start_ts::date d, i.landcover, round(i.area_ha::numeric) footprint_ha,
               round(b.burned_ha_low::numeric) burned_ha, round(b.burned_ha::numeric) burned_mod_ha,
               round(b.valid_share::numeric, 2) valid_share, b.status, gm.name gmina
        FROM burned_area b JOIN incident i ON i.id = b.incident_id LEFT JOIN admin_unit gm ON gm.id = i.gmi_id
        WHERE b.status IN ('ok', 'uncertain_cropland', 'cloudy') ORDER BY b.burned_ha_low DESC NULLS LAST""")
    for r in rows:
        r["d"] = r["d"].isoformat()
    ok = [r for r in rows if r["status"] == "ok" and r["burned_ha"] is not None]
    by_lc: dict[str, dict] = {}
    for r in ok:
        g = by_lc.setdefault(r["landcover"], {"n": 0, "footprint": 0.0, "burned": 0.0})
        g["n"] += 1
        g["footprint"] += float(r["footprint_ha"] or 0)
        g["burned"] += float(r["burned_ha"] or 0)
    status = db.query_rows("SELECT status, count(*) n FROM burned_area GROUP BY 1")
    return {"incidents": rows[:200], "by_landcover": by_lc, "status": {r["status"]: r["n"] for r in status}}


# ------------------------------------------------------------------ uwagi analityka
class FeedbackIn(BaseModel):
    object_type: Literal["incident", "grid_cell"]
    object_id: str = Field(max_length=40)
    label: Literal["industrial", "not_fire", "confirmed_fire", "landcover"]
    landcover: str | None = Field(default=None, max_length=40)
    comment: str | None = Field(default=None, max_length=1000)
    author: str | None = Field(default=None, max_length=80)


_feedback_lock = threading.Lock()


@router.post("/feedback")
def post_feedback(body: FeedbackIn):
    u = _guard_write("feedback")
    try:
        with _feedback_lock:
            out = feedback.submit(body.object_type, body.object_id, body.label, body.comment, body.landcover,
                                  _author(u, body.author))
        _audit("feedback", body.object_type, body.object_id, {"label": body.label, "comment": body.comment})
        return out
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.delete("/feedback/{fid}")
def delete_feedback(fid: int):
    _guard_write("feedback")
    try:
        with _feedback_lock:
            out = feedback.revoke(fid)
        _audit("feedback_revoke", "feedback", str(fid), {})
        return out
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/feedback")
def get_feedback(object_type: str | None = None, object_id: str | None = None, limit: int = 50):
    return feedback.history(object_type, object_id, min(limit, 500))


@router.get("/feedback/options")
def feedback_options():
    return {"labels": feedback.LABELS, "landcovers": feedback.LANDCOVERS, "read_only": READ_ONLY}


# ------------------------------------------------------------------ subskrypcje
class SubscriptionIn(BaseModel):
    area_id: str = Field(max_length=40)
    channel: Literal["webhook", "email"]
    target: str = Field(max_length=500)
    min_severity: Literal["niski", "średni", "wysoki", "bardzo wysoki"] = "średni"
    near_buildings: bool = False
    name: str | None = Field(default=None, max_length=120)
    topic: Literal["incident", "delta"] = "incident"
    min_level: int = Field(default=3, ge=2, le=4)


@router.post("/subscriptions")
def post_subscription(body: SubscriptionIn):
    u = _guard_write("subscriptions")
    from .auth import require_area
    require_area(u, body.area_id)
    try:
        out = alerts.create(body.area_id, body.channel, body.target, body.min_severity, body.near_buildings, body.name,
                            body.topic, body.min_level)
        _audit("subscription", "subscription", str(out.get("id") if isinstance(out, dict) else ""),
               {"channel": body.channel, "topic": body.topic, "name": body.name}, body.area_id)
        return out
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/subscriptions")
def get_subscriptions(area_id: str | None = None):
    return alerts.list_for(area_id)


@router.delete("/subscriptions/{sid}")
def delete_subscription(sid: str):
    _guard_write("subscriptions")
    alerts.delete(sid)
    _audit("subscription_delete", "subscription", sid, {})
    return {"deleted": sid}


@router.post("/subscriptions/{sid}/test")
def test_subscription(sid: str):
    _guard_write("subscriptions")
    try:
        out = alerts.test(sid)
        _audit("subscription_test", "subscription", sid, {})
        return out
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


# ------------------------------------------------------------------ raport jednostki
@router.get("/report/unit/{unit_id}")
def report_unit(unit_id: str, day: date | None = None):
    try:
        r = unit_report.build(unit_id, day)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return json.loads(json.dumps(r, default=lambda o: o.isoformat() if hasattr(o, "isoformat") else float(o)))
