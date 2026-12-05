"""API tras i planu terenowego: trasa A→B dla profilu pojazdu (z zamknięciami zdarzenia), plan terenowy zdarzenia
(dojazd sił, zamknięcia, ewakuacja, terminy, SD/PPS) i przeliczenie „AI: plan terenowy” z propozycjami."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..routing import closures as C, plan as terrain, profiles, route
from .live import _inc

router = APIRouter()


def _pt(s: str) -> tuple[float, float]:
    try:
        lon, lat = (float(x) for x in s.split(","))
    except ValueError as e:
        raise HTTPException(400, "punkt: lon,lat") from e
    if not (13 <= lon <= 25 and 48.5 <= lat <= 55.5):
        raise HTTPException(400, "punkt poza Polską")
    return lon, lat


def _clean(f: dict | None) -> dict | None:
    if not f:
        return f
    return {k: v for k, v in f.items() if k not in ("edges", "_legs")}


@router.get("/api/route/profiles")
def route_profiles():
    return {"profiles": profiles.listing(), "available": route.available(),
            "note": "masa i wysokość: typowe wartości (założenie) — do ustawienia w komendzie (POZOGA_PROFILES)"}


@router.get("/api/route")
def route_ab(from_: str = Query(..., alias="from"), to: str = Query(...), profile: str = "sredni",
             incident: int | None = None, alt: int = Query(1, ge=0, le=2)):
    """Trasa A→B. Z `incident` — z zamknięciami tego zdarzenia (strefy, zamknięcia, zgłoszenia, hazmat, pożar)."""
    a, b = _pt(from_), _pt(to)
    if not route.available():
        raise HTTPException(503, "brak grafu drogowego na serwerze")
    r = route.router_for(a, b)
    if r is None:
        raise HTTPException(404, "punkty poza grafem drogowym")
    prof = profiles.get(profile)
    w = r.weights(prof.id)
    used = []
    if incident:
        inc = _inc(incident)
        from .. import tactical
        w, used = C.apply(r, w, C.gather(inc, tactical.tactical(incident)), target=b, origin=a)
    best = r.route(a, b, prof.id, w)
    if not best:
        raise HTTPException(404, "brak przejazdu dla tego profilu (zamknięcia / ograniczenia masy, wysokości)")
    alts = r.alternatives(a, b, prof.id, w, n=alt, best=best) if alt else []
    return {"route": _clean(best), "alternatives": [_clean(x) for x in alts], "graph": r.name,
            "closures": [{k: v for k, v in c.public().items() if k != "geometry"} for c in used]}


@router.get("/api/live/incidents/{iid}/terrain")
def terrain_get(iid: int):
    """Ostatni policzony plan terenowy (bez liczenia)."""
    _inc(iid)
    d = terrain.latest(iid)
    return terrain.public(d) if d else {"available": route.available(), "computed": False}


@router.post("/api/live/incidents/{iid}/terrain")
def terrain_compute(iid: int):
    """„AI: plan terenowy” — przelicz teraz i zrób propozycje dla dowodzącego (decyzja należy do człowieka)."""
    _inc(iid)
    try:
        props = terrain.observe(terrain.live.get(iid), force=True)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    d = terrain.latest(iid) or terrain.build(iid, force=True)
    return {**(terrain.compact(d) or {}), "proposals": [p["id"] for p in props]}


@router.get("/api/live/incidents/{iid}/approach")
def approach_get(iid: int):
    _inc(iid)
    d = terrain.public(terrain.latest(iid)) or {}
    return d.get("approach") or {"routes": []}
