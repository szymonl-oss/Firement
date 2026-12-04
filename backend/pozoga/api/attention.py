"""API porządku informacji: lista „Teraz” (tier wg profilu, powód) i stan źródeł danych."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from .. import attention, sources
from .ops import _cached

router = APIRouter(prefix="/api")


@router.get("/attention")
def get_attention(area: str = "pl", scenario: str | None = None):
    """Pozycje do uwagi w obszarze z tierem dla każdego profilu (kp/kw/kg/prewencja/analityk) i powodem."""
    from . import area as A
    try:
        A.unit(area)
    except HTTPException:
        raise
    return _cached(f"attention:{area}:{scenario}", 120, lambda: attention.build(area, scenario))


@router.get("/sources/status")
def sources_status():
    """Wiek danych każdego źródła względem oczekiwanego odstępu: aktualne / opóźnione / nieaktualne / brak."""
    return _cached("sources:status", 60, sources.status)
