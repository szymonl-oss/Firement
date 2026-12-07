"""Jakość powietrza GIOŚ (etap Y3): indeks ogólny i indeksy wskaźników (PM10, PM2,5, NO₂, SO₂, O₃) na ~290 stacjach
Państwowego Monitoringu Środowiska. API `api.gios.gov.pl/pjp-api/v1/rest` jest otwarte, bez klucza; nie pozwala na
odczyt z przeglądarki z innej domeny (CORS), więc dane idą przez serwer (co godzinę) albo eksport demo.

Zastosowanie w PSP: dym z pożaru (PM10 / PM2,5 przy stacji z wiatrem od pożaru) i wsparcie przy zdarzeniu chemicznym
(NO₂, SO₂). To odczyt stacji, nie pomiar w miejscu zdarzenia — w karcie i na mapie jawnie z odległością i godziną.

Wynik: `DATA_DIR/airq/latest.json` = {"zrodlo", "pobrano", "s": [[id, nazwa, miasto, lat, lon, indeks, kategoria,
czas_danych, {wskaźnik: indeks}], …]}; skala GIOŚ 0 bardzo dobry … 5 bardzo zły, brak indeksu = null.
Lista stacji odświeżana raz na dobę (`stations.json`) — usługa ogranicza zapytania o listę.
"""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
BASE = "https://api.gios.gov.pl/pjp-api/v1/rest"
SOURCE = "GIOŚ — Państwowy Monitoring Środowiska, indeks jakości powietrza (api.gios.gov.pl)"
OUT = DATA_DIR / "airq"
POLL = ("PM10", "PM2.5", "NO2", "SO2", "O3")
CATS = ["bardzo dobry", "dobry", "umiarkowany", "dostateczny", "zły", "bardzo zły"]
TZ = ZoneInfo("Europe/Warsaw")
STATIONS_TTL = 24 * 3600


def parse_stations(d: dict) -> list[dict]:
    """Lista stacji z findAll (klucze po polsku, współrzędne jako tekst)."""
    out = []
    for s in d.get("Lista stacji pomiarowych") or []:
        try:
            out.append({"id": int(s["Identyfikator stacji"]), "name": s.get("Nazwa stacji") or "",
                        "city": s.get("Nazwa miasta") or "", "lat": round(float(s["WGS84 φ N"]), 5),
                        "lon": round(float(s["WGS84 λ E"]), 5)})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _local_iso(s: str | None) -> str | None:
    """'2026-12-07 13:00:00' (czas polski) → ISO UTC."""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def parse_index(d: dict) -> dict | None:
    """Indeks stacji z getIndex: ogólny (wartość, kategoria, czas danych) i per wskaźnik. Brak indeksu → None."""
    a = d.get("AqIndex") or {}
    if not a:
        return None
    v = a.get("Wartość indeksu")
    per = {}
    for p in POLL:
        x = a.get(f"Wartość indeksu dla wskaźnika {p}")
        if isinstance(x, (int, float)) and x >= 0:
            per[p] = int(x)
    at = a.get("Data danych źródłowych, z których policzono wartość indeksu dla wskaźnika st")
    if not at:      # starsze stacje bez indeksu ogólnego: najnowsza z dat wskaźników
        at = max((a.get(f"Data danych źródłowych, z których policzono wartość indeksu dla wskaźnika {p}") or "" for p in POLL),
                 default="") or None
    idx = int(v) if isinstance(v, (int, float)) and v >= 0 else None
    return {"idx": idx, "cat": CATS[idx] if idx is not None and idx < len(CATS) else None, "at": _local_iso(at), "per": per}


def stations(client: httpx.Client) -> list[dict]:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / "stations.json"
    if f.exists() and time.time() - f.stat().st_mtime < STATIONS_TTL:
        return json.loads(f.read_text())
    r = client.get(f"{BASE}/station/findAll", params={"size": 500})
    r.raise_for_status()
    st = parse_stations(r.json())
    if st:
        f.write_text(json.dumps(st, ensure_ascii=False))
    return st


def fetch() -> dict:
    with httpx.Client(headers=HTTP_HEADERS, timeout=30) as c:
        st = stations(c)

        def one(s):
            try:
                r = c.get(f"{BASE}/aqindex/getIndex/{s['id']}")
                return s, (parse_index(r.json()) if r.status_code == 200 else None)
            except Exception:  # noqa: BLE001 — pojedyncza stacja nie zatrzymuje reszty
                return s, None

        with ThreadPoolExecutor(4) as ex:
            res = list(ex.map(one, st))
    rows = [[s["id"], s["name"], s["city"], s["lat"], s["lon"], i["idx"], i["cat"], i["at"], i["per"]]
            for s, i in res if i and (i["idx"] is not None or i["per"])]
    return {"zrodlo": SOURCE, "pobrano": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stacje": len(st),
            "skala": CATS, "s": rows}


def update() -> dict:
    d = fetch()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "latest.json").write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
    log.info("GIOŚ: %d stacji z indeksem z %d", len(d["s"]), d["stacje"])
    return {"stacje": d["stacje"], "z_indeksem": len(d["s"])}


def latest() -> dict | None:
    f = OUT / "latest.json"
    return json.loads(f.read_text()) if f.exists() else None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(update())
