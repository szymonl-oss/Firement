"""Dodatkowe otwarte źródła (etap Y3–Y5): jakość powietrza GIOŚ, wyłączenia prądu OSD, wyładowania i ogień z satelity
geostacjonarnego. Każda odpowiedź ma `zrodlo` i czas pobrania; brak danych = pusta lista z powodem, nigdy wartości
domyślne. Ten sam format zapisuje eksport demo (export_static osint → osint/*.json)."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter

router = APIRouter(prefix="/api/osint")
_AIRQ: dict = {}


@router.get("/airq")
def airq():
    """Indeks jakości powietrza GIOŚ na stacjach (ostatni odczyt; odświeżany co godzinę przez harmonogram,
    a gdy plik jest starszy niż 2 h — przy zapytaniu, najwyżej raz na 10 min)."""
    from ..ingest import airq as A
    d = A.latest()
    old = not d or (datetime.now(timezone.utc) - datetime.fromisoformat(d["pobrano"])).total_seconds() > 7200
    if old and time.time() - _AIRQ.get("try", 0) > 600:
        _AIRQ["try"] = time.time()
        try:
            A.update()
            d = A.latest()
        except Exception as e:  # noqa: BLE001 — zostaje ostatni odczyt
            _AIRQ["err"] = str(e)[:200]
    return d or {"zrodlo": A.SOURCE, "pobrano": None, "s": [], "powod": _AIRQ.get("err", "brak odczytu")}


_OUT: dict = {}


@router.get("/outages")
def outages():
    """Wyłączenia prądu PGE i Tauron (awarie i planowane, teraz + 48 h) — źródła nieoficjalne. Harmonogram co 15 min;
    plik starszy niż 30 min odświeżany przy zapytaniu (najwyżej raz na 5 min). Ten sam kształt co web/api/osint/outages.js."""
    from ..ingest import outages as O
    d = O.latest()
    old = not d or (datetime.now(timezone.utc) - datetime.fromisoformat(d["pobrano"])).total_seconds() > 1800
    if old and time.time() - _OUT.get("try", 0) > 300:
        _OUT["try"] = time.time()
        try:
            O.update()
            d = O.latest()
        except Exception as e:  # noqa: BLE001 — zostaje ostatni odczyt
            _OUT["err"] = str(e)[:200]
    return d or {"zrodlo": O.SOURCE, "pobrano": None, "op": {}, "o": [], "powod": _OUT.get("err", "brak odczytu")}


@router.get("/snow")
def snow():
    """Obciążenie śniegiem gruntu z ECMWF IFS (teraz i maksimum 0–72 h) na siatce 0,25° nad Polską, z s_k strefy 1
    (założenie). Odświeżane po biegach 00/12 UTC przez harmonogram."""
    from ..ingest import snow_load as S
    return S.latest() or {"zrodlo": S.SOURCE, "bieg": None, "now": [], "max": [], "powod": "brak pobranej prognozy"}


_AC: dict = {}
AC_KEEP = ("hex", "flight", "r", "t", "lat", "lon", "alt_baro", "gs", "track", "category", "squawk", "emergency", "seen_pos")


@router.get("/aircraft")
def aircraft(lat: float, lon: float, r: float = 20):
    """Statki powietrzne (ADS-B) w promieniu r mil morskich (≤ 40) od punktu — ADSB.lol (ODbL), bez klucza.
    Ten sam kształt co funkcja demo `web/api/osint/aircraft.js`. Pamięć 30 s na zaokrąglony punkt."""
    import httpx
    from fastapi import HTTPException
    from ..config import HTTP_HEADERS
    if not (48 <= lat <= 56 and 13 <= lon <= 26):
        raise HTTPException(400, "punkt poza Polską i pograniczem")
    r = int(min(40, max(1, r)))
    key = (round(lat, 2), round(lon, 2), r)
    hit = _AC.get(key)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    try:
        x = httpx.get(f"https://api.adsb.lol/v2/point/{key[0]:.2f}/{key[1]:.2f}/{r}", headers=HTTP_HEADERS, timeout=10)
        x.raise_for_status()
        d = x.json()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"ADSB.lol nie odpowiada: {str(e)[:120]}")
    ac = [{k: a[k] for k in AC_KEEP if k in a} for a in d.get("ac") or [] if a.get("lat") is not None and a.get("lon") is not None]
    out = {"zrodlo": "ADSB.lol (ODbL)", "t": datetime.fromtimestamp((d.get("now") or time.time() * 1000) / 1000, timezone.utc).isoformat(),
           "lat": key[0], "lon": key[1], "r": r, "ac": ac}
    if len(_AC) > 200:
        _AC.clear()
    _AC[key] = (time.time(), out)
    return out
