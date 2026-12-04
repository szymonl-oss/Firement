"""API kolejki zgłoszeń masowych (wichura, nawalny deszcz): szybkie przyjmowanie, kolejka, przydział zastępom.
AI porządkuje (kategoria, priorytet, duplikaty, trasy) i proponuje; człowiek zatwierdza — pojedynczo albo pakietem
(`/api/ai/proposals/decide-batch`)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import auth, calls, live
from . import area as area_api
from .auth import require_area
from .live import _err, _write

router = APIRouter(prefix="/api/live/calls")


def _call(cid: int, u: dict | None = None, write: bool = False) -> dict:
    try:
        c = calls.get(cid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    cur = u if u is not None else auth.current()
    if cur is not None and not auth.in_area(cur["area_id"], c["area_id"], area_api.ancestors):
        raise HTTPException(403, "Zgłoszenie spoza obszaru Twojego konta" + (" — tylko odczyt" if write else ""))
    return c


@router.get("")
def list_calls(mode: str | None = None, done: bool = True):
    return calls.list_calls(auth.current(), area_api.ancestors, mode, include_done=done)


@router.get("/meta")
def meta():
    return {"categories": calls.CATEGORIES, "flags": calls.FLAGS, "status": calls.STATUS, "needs": calls.NEEDS,
            "work_min": calls.WORK_MIN}


@router.get("/summary")
def summary(area_id: str | None = None, mode: str | None = None):
    return calls.summary(auth.current(), area_api.ancestors, area_id, mode)


class CallIn(BaseModel):
    text: str = Field(..., min_length=2, max_length=1000)
    lat: float
    lon: float
    address: str | None = Field(None, max_length=300)
    mode: str = "real"


@router.post("")
def create(body: CallIn):
    u = _write()
    try:
        loc = live.locate(body.lat, body.lon)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    require_area(u, loc["area_id"])
    try:
        return calls.create(u, body.text, body.lat, body.lon, body.address, body.mode)
    except (ValueError, LookupError) as e:
        _err(e)


@router.get("/{cid}")
def detail(cid: int):
    return _call(cid)


class StatusIn(BaseModel):
    status: str
    note: str | None = Field(None, max_length=500)


@router.post("/{cid}/status")
def status(cid: int, body: StatusIn):
    u = _write()
    _call(cid, u, write=True)
    try:
        return calls.set_status(cid, body.status, u, body.note)
    except (ValueError, LookupError) as e:
        _err(e)


class AssignIn(BaseModel):
    calls: list[int] = Field(..., min_length=1, max_length=12)
    unit_id: str = Field(..., max_length=60)
    note: str | None = Field(None, max_length=500)


@router.post("/assign")
def assign(body: AssignIn):
    u = _write()
    for c in body.calls:
        _call(c, u, write=True)
    try:
        return calls.assign(body.calls, body.unit_id, u, body.note)
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/{cid}/done")
def done(cid: int):
    u = _write()
    _call(cid, u, write=True)
    try:
        return calls.done(cid, u)
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/{cid}/unassign")
def unassign(cid: int):
    u = _write()
    _call(cid, u, write=True)
    try:
        return calls.unassign(cid, u)
    except (ValueError, LookupError) as e:
        _err(e)


class MergeIn(BaseModel):
    into: int


@router.post("/{cid}/merge")
def merge(cid: int, body: MergeIn):
    u = _write()
    _call(cid, u, write=True)
    _call(body.into, u, write=True)
    try:
        return calls.merge(cid, body.into, u)
    except (ValueError, LookupError) as e:
        _err(e)


class PlanIn(BaseModel):
    area_id: str | None = None
    mode: str = "real"


@router.post("/plan")
def plan(body: PlanIn):
    """Planer przydziału na żądanie („Zaplanuj przydziały”) — tworzy propozycje, niczego nie przydziela."""
    u = _write()
    return calls.plan(body.area_id or (u or {}).get("area_id"), body.mode)


@router.get("/routes/{unit_id}")
def unit_route(unit_id: str, mode: str = "real"):
    return calls.route(unit_id, mode)
