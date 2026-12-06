"""Gotowe plany reagowania: dla każdego zagrożenia z prognozy 72 h (obszar × zagrożenie) i dla trwającego zdarzenia.
Raport i mapa składane z danych, które system już ma — patrz `delta/response_plan.py` i `incident_plan.py`."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException

from ..delta import response_plan
from .delta import _scn

router = APIRouter(prefix="/api/plans")


def _issue(scenario: str, issued: date | None) -> date:
    d = issued or response_plan.latest_issue(scenario)
    if d is None:
        raise HTTPException(404, "Brak wydania prognozy")
    return d


@router.get("")
def plans(scope: str | None = None, scenario: str | None = None, issued: date | None = None):
    """Lista planów: obszar × zagrożenie z rekomendacjami w wydaniu (najgroźniejsze i najwcześniejsze najpierw)."""
    s = _scn(scenario)
    d = _issue(s, issued)
    return {"issued": d.isoformat(), "scenario": s or None, "items": response_plan.plans_index(d, s, scope)}


@router.get("/delta/{area_id}/{hazard}")
def delta_plan(area_id: str, hazard: str, scenario: str | None = None, issued: date | None = None):
    s = _scn(scenario)
    p = response_plan.build(_issue(s, issued), area_id, hazard, s)
    if p is None:
        raise HTTPException(404, "Brak rekomendacji dla tego obszaru i zagrożenia w wydaniu")
    return p


@router.get("/incident/{iid}")
def incident_plan(iid: int):
    """Plan działań dla zdarzenia (z obrazu taktycznego, wytycznych dysponowania, listy działań i planu terenowego)."""
    from .. import incident_plan as ip
    from .live import _inc
    _inc(iid)                       # ten sam zakres widoczności co karta zdarzenia
    try:
        return ip.build(iid)
    except LookupError as e:
        raise HTTPException(404, str(e))
