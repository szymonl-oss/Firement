"""API roju agentów: stan agentów i strumień ich czynności (zdarzenie / obszar), poziomy autonomii,
cofnięcie czynności autopilota, prognoza ćwiczeniowa i ręczny takt.

Agenci tylko proponują. Autopilot wykonuje sam wyłącznie czynności niskiego ryzyka (wpisy, przypomnienia) —
czynności operacyjne (siły, trasy, strefy, ewakuacja) zawsze czekają na decyzję człowieka, niezależnie od poziomu.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import auth
from ..ai import proposals
from ..swarm import blackboard, coordinator
from ..swarm.agent import LEVEL_LABEL, LEVELS, REGISTRY, ordered
from .auth import require, require_area
from .live import _inc, _write

router = APIRouter(prefix="/api/swarm")


def _reader() -> dict | None:
    if not auth.enabled():
        return None
    return require("ai")


@router.get("/agents")
def agents():
    _reader()
    return {"agents": [a.card() for a in ordered()], "levels": LEVEL_LABEL}


@router.get("/incidents/{iid}")
def incident(iid: int, limit: int = 60):
    u = _reader()
    inc = _inc(iid, u)
    return coordinator.status(inc, limit=max(1, min(limit, 200)))


@router.get("/area")
def area(area_id: str | None = None, limit: int = 80):
    u = _reader()
    target = area_id or (u or {}).get("area_id")
    if u is not None and target:
        require_area(u, target)
    return coordinator.status(None, area_id=target, limit=max(1, min(limit, 300)))


class LevelIn(BaseModel):
    agent: str = Field(..., max_length=40)
    level: str = Field(..., max_length=10)
    incident_id: int | None = None
    area_id: str | None = Field(None, max_length=40)


@router.post("/autonomy")
def set_autonomy(body: LevelIn):
    """Poziom agenta dla zdarzenia (KDR) albo obszaru (SK). „auto” dotyczy wyłącznie czynności niskiego ryzyka."""
    u = _write("live")
    ordered()
    if body.agent not in REGISTRY:
        raise HTTPException(404, f"Nieznany agent: {body.agent}")
    if body.level not in LEVELS:
        raise HTTPException(400, f"Poziom: {', '.join(LEVELS)}")
    if body.incident_id is not None:
        inc = _inc(body.incident_id, u, write=True)
        scope = f"incident:{inc['id']}"
    elif body.area_id:
        require_area(u, body.area_id)
        scope = f"area:{body.area_id}"
    else:
        if u is not None and u["role"] != "admin":
            raise HTTPException(403, "Poziom ogólny ustawia administrator — wskaż zdarzenie albo obszar")
        scope = "global"
    blackboard.set_level(body.agent, body.level, scope, u)
    return {"agent": body.agent, "level": body.level, "scope": scope, "label": LEVEL_LABEL[body.level]}


@router.post("/proposals/{pid}/undo")
def undo(pid: int):
    u = _write("live")
    try:
        p = proposals.get(pid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    require_area(u, p["area_id"])
    if p["incident_id"]:
        _inc(p["incident_id"], u, write=True)
    try:
        return proposals.undo(pid, u)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


class WindStep(BaseModel):
    min: int = Field(..., ge=0, le=360)
    kmh: float = Field(..., ge=0, le=200)
    deg: float = Field(..., ge=0, le=360, alias="from")

    model_config = {"populate_by_name": True}


class StormIn(BaseModel):
    eta_min: int = Field(..., ge=0, le=360)
    level: int = Field(2, ge=1, le=3)
    what: str | None = Field(None, max_length=200)


class ExerciseIn(BaseModel):
    wind: list[WindStep] = Field(default_factory=list, max_length=12)
    storm: StormIn | None = None
    note: str | None = Field(None, max_length=300)


@router.post("/incidents/{iid}/exercise-forecast")
def exercise_forecast(iid: int, body: ExerciseIn):
    """Prognoza ćwiczeniowa (dane ćwiczeniowe — nie prognoza rzeczywista) dla Prognosty; od razu takt roju."""
    u = _write("live")
    inc = _inc(iid, u, write=True)
    from ..swarm.agents import forecast
    forecast.set_exercise(inc["id"], [{"min": w.min, "kmh": w.kmh, "from": w.deg} for w in body.wind],
                          body.storm.model_dump() if body.storm else None, body.note)
    return coordinator.tick([inc["id"]])


@router.post("/incidents/{iid}/tick")
def run_tick(iid: int):
    u = _write("live")
    inc = _inc(iid, u, write=True)
    return coordinator.tick([inc["id"]])
