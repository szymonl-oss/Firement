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


@router.get("/wx/point")
def weather_point(lat: float, lon: float, hours: int = 24):
    """Pogoda w punkcie: pomiar z najbliższej stacji (odległość, wiek), ICON-D2/EU z DWD z korektą zmierzonego błędu,
    rozrzut ENS, etykiety braków i lista źródeł („Na podstawie”)."""
    if not (48.5 <= lat <= 55.5 and 13.5 <= lon <= 24.8):
        raise HTTPException(400, "punkt poza Polską")
    from ..weather import point as WP
    p = _cached(f"wxp:{lat:.3f}:{lon:.3f}:{hours}", 300, lambda: WP.point(lat, lon, hours=max(1, min(hours, 48))))
    return {**p, "brief": WP.brief(p)}


@router.get("/wx/skill")
def weather_skill(days: int = 30):
    """Zmierzony błąd prognozy ICON na stacjach (MAE, obciążenie, liczba par) — model × pole × wyprzedzenie."""
    from ..weather import verify_point as V
    return _cached(f"wxskill:{days}", 600, lambda: {"days": days, "rows": V.summary(days),
                                                    "min_pairs": V.MIN_PAIRS, "radius_km": V.RADIUS_KM})


@router.get("/objects/psp")
def objects_psp_near(lat: float, lon: float, km: float = 1.0, categories: str | None = None, limit: int = 60):
    """Obiekty ważne dla PSP w promieniu — każdy ze źródłem (OSM / BDOT10k / GIOŚ), identyfikatorem i datą danych."""
    if not (48.5 <= lat <= 55.5 and 13.5 <= lon <= 24.8):
        raise HTTPException(400, "punkt poza Polską")
    from .. import objects_psp
    cats = [c for c in (categories or "").split(",") if c] or None
    return _cached(f"objpsp:{lat:.4f}:{lon:.4f}:{km}:{categories}:{limit}", 300,
                   lambda: objects_psp.near(lat, lon, km, cats, limit=max(1, min(limit, 200))))


@router.get("/objects/psp/catalog")
def objects_psp_catalog(bbox: str | None = None):
    """Katalog kategorii + kompletność danych per rodzaj (liczby z każdego źródła, rozbieżności, braki)."""
    from .. import objects_psp
    b = None
    if bbox:
        try:
            b = tuple(float(x) for x in bbox.split(","))
            assert len(b) == 4
        except (ValueError, AssertionError):
            raise HTTPException(400, "bbox = minlon,minlat,maxlon,maxlat") from None
    return _cached(f"objcat:{bbox}", 1800, lambda: {"katalog": objects_psp.catalog(), **objects_psp.completeness(b)})
