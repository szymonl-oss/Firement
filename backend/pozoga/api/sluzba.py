"""API widoku „Służba”: gotowość (zmiany, pojazdy, przeglądy), prewencja (karty obiektów, czynności kontrolno-
rozpoznawcze, terminy) i zestawienie dobowe. Zapis: gotowość — uprawnienie `units`, prewencja — `objects`."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .. import auth, daily, objects, readiness
from .auth import require_area
from .ops import _guard_write

router = APIRouter(prefix="/api")


def _write(perm: str) -> dict | None:
    return _guard_write(perm)


def _err(e: Exception):
    if isinstance(e, LookupError):
        raise HTTPException(404, str(e)) from e
    raise HTTPException(400, str(e)) from e


def _day(s: str | None) -> date | None:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError as e:
        raise HTTPException(400, "data: RRRR-MM-DD") from e


# ------------------------------------------------------------------ gotowość
@router.get("/readiness/summary")
def readiness_summary(area: str = "pl", day: str | None = None):
    readiness.ensure_sample()
    return readiness.summary(area, _day(day))


@router.get("/readiness/units")
def readiness_units(area: str):
    if area == "pl":
        raise HTTPException(400, "wybierz województwo, komendę albo gminę")
    readiness.ensure_sample()
    return readiness.units(area)


class ShiftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unit_id: str
    day: str | None = None
    shift: str | None = None
    ready: bool = True
    staff: int | None = None
    commanders: int | None = None
    drivers: int | None = None
    kpp: int | None = None
    divers: int | None = None
    height: int | None = None
    note: str | None = Field(None, max_length=200)


@router.post("/readiness/shift")
def shift_set(body: ShiftIn):
    """Obsada zmiany na dzień (same liczby) albo zgłoszenie gotowości OSP."""
    u = _write("units")
    require_area(u, readiness._area_of(body.unit_id))
    b = body.model_dump()
    try:
        return readiness.set_shift(b.pop("unit_id"), u, _day(b.pop("day")), **b)
    except (ValueError, LookupError) as e:
        _err(e)


class VehicleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    unit_id: str
    type: str
    mark: str | None = Field(None, max_length=40)
    state: str = "sprawny"
    inspection_due: str | None = None
    kits: list[str] = []
    note: str | None = Field(None, max_length=200)


@router.post("/readiness/vehicles")
def vehicle_set(body: VehicleIn):
    u = _write("units")
    require_area(u, readiness._area_of(body.unit_id))
    try:
        return readiness.upsert_vehicle(u, body.model_dump())
    except (ValueError, LookupError) as e:
        _err(e)


@router.get("/readiness/vehicles.csv")
def vehicles_csv(area: str = "pl"):
    return Response("﻿" + readiness.export_csv(area), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="pojazdy_{area.replace(":", "_")}.csv"'})


@router.post("/readiness/vehicles.csv")
async def vehicles_import(request: Request):
    u = _write("units")
    text = (await request.body()).decode("utf-8-sig", errors="replace")
    if len(text) > 2_000_000:
        raise HTTPException(413, "plik za duży (≤ 2 MB)")
    from .area import ancestors
    allowed = (lambda uid: auth.in_area(u["area_id"], readiness._area_of(uid), ancestors)) if u else None
    return readiness.import_csv(u, text, allowed)


# ------------------------------------------------------------------ prewencja
@router.get("/objects")
def objects_list(area: str = "pl", q: str | None = None, status: str | None = None):
    return objects.list_(area, q, status)


@router.get("/objects/deadlines")
def objects_deadlines(area: str = "pl", days: int = objects.DUE_DAYS):
    return objects.deadlines(area, days=max(1, min(days, 365)))


@router.get("/objects/{oid}")
def object_get(oid: int):
    try:
        return objects.get(oid)
    except LookupError as e:
        _err(e)


class Phone(BaseModel):
    function: str = Field(max_length=60)
    phone: str = Field(max_length=24)


class ObjectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(None, max_length=200)
    address: str | None = Field(None, max_length=200)
    lat: float | None = None
    lon: float | None = None
    object_code: str | None = None
    floors: int | None = None
    height_m: float | None = None
    persons: int | None = None
    zl: str | None = None
    pm: bool | None = None
    access: str | None = Field(None, max_length=2000)
    hydrants: str | None = Field(None, max_length=2000)
    connections: str | None = Field(None, max_length=2000)
    cutoffs: str | None = Field(None, max_length=2000)
    substances: list[str] | None = None
    hazards: str | None = Field(None, max_length=2000)
    phones: list[Phone] | None = None
    notes: str | None = Field(None, max_length=2000)
    status: str | None = None


@router.post("/objects")
def object_create(body: ObjectIn):
    u = _write("objects")
    if body.lat is None or body.lon is None:
        raise HTTPException(400, "podaj położenie obiektu")
    from .. import live
    try:
        require_area(u, live.locate(body.lat, body.lon)["area_id"])
        return objects.create(u, body.model_dump(exclude_none=True))
    except (ValueError, LookupError) as e:
        _err(e)


class CandIn(BaseModel):
    area: str


@router.post("/objects/candidates")
def objects_candidates(body: CandIn):
    """Kandydaci z OSM (szkoły, szpitale, DPS, przedszkola) i Seveso → karty „do weryfikacji”."""
    u = _write("objects")
    require_area(u, body.area)
    try:
        return objects.candidates(u, body.area)
    except ValueError as e:
        _err(e)


@router.post("/objects/{oid}")
def object_update(oid: int, body: ObjectIn):
    u = _write("objects")
    try:
        require_area(u, objects.get(oid)["area_id"])
        return objects.update(oid, u, body.model_dump(exclude_unset=True, exclude={"lat", "lon"}))
    except (ValueError, LookupError) as e:
        _err(e)


@router.delete("/objects/{oid}")
def object_remove(oid: int):
    u = _write("objects")
    try:
        require_area(u, objects.get(oid)["area_id"])
        objects.remove(oid, u)
    except LookupError as e:
        _err(e)
    return {"ok": True}


class Finding(BaseModel):
    text: str = Field(max_length=400)
    due: str | None = None
    fixed: bool = False


class InspectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object_id: int | None = None
    kind: str = "planowa"
    planned: str | None = None
    done: str | None = None
    scope: str | None = Field(None, max_length=1000)
    status: str = "zaplanowana"
    findings: list[Finding] = []
    parent_id: int | None = None


@router.post("/inspections")
def inspection_add(body: InspectionIn):
    u = _write("objects")
    if body.object_id is None:
        raise HTTPException(400, "podaj obiekt")
    try:
        require_area(u, objects.get(body.object_id)["area_id"])
        return objects.save_inspection(u, body.model_dump())
    except (ValueError, LookupError) as e:
        _err(e)


@router.post("/inspections/{iid}")
def inspection_update(iid: int, body: InspectionIn):
    u = _write("objects")
    from .. import db
    objects.ensure()
    r = db.query_rows("SELECT object_id FROM op_inspection WHERE id = %s", (iid,))
    if not r:
        raise HTTPException(404, f"Nie ma czynności #{iid}")
    try:
        require_area(u, objects.get(r[0]["object_id"])["area_id"])
        return objects.save_inspection(u, {**body.model_dump(), "object_id": r[0]["object_id"]}, iid)
    except (ValueError, LookupError) as e:
        _err(e)


# ------------------------------------------------------------------ zestawienie dobowe
@router.get("/daily")
def daily_summary(area: str = "pl", day: str | None = None, days: int = 1, mode: str = "real", zastepy: int | None = None):
    try:
        return daily.summary(area, _day(day), days, mode, zastepy)
    except ValueError as e:
        _err(e)
