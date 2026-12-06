"""Obserwacje 10-minutowe CHMI (Czechy) ze stacji przy granicy z Polską — otwarte dane ČHMÚ (opendata.chmi.cz).

Po co: na Dolnym i Górnym Śląsku oraz w Sudetach i Beskidach najbliższa stacja bywa po stronie czeskiej.
Pobieramy stacje z pasa przygranicznego (szer. ≥ 49,75°N, dł. ≥ 14,6°E). Elementy (opis i jednostki z metadanych
CHMI `meta2`): `Fprum` średnia prędkość wiatru 10 min [m/s], `Fmax` maks. prędkość (poryw) [m/s], `D` kierunek
[°], `T` temperatura [°C], `H` wilgotność względna [%], `SRA10M` opad 10 min [mm]. Czas w plikach jest w UTC.
Jeden plik JSON na stację i dobę (`10m-<WSI>-<RRRRMMDD>.json`). Wynik trafia do wspólnego magazynu `obs_value`
(źródło `chmi`). Warunki: dane otwarte ČHMÚ, wymagane podanie źródła („Zdroj: ČHMÚ”).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx

from ..config import HTTP_HEADERS
from ..weather import obs as OBS

log = logging.getLogger(__name__)
BASE = "https://opendata.chmi.cz/meteorology/climate/now"
MIN_LAT, MIN_LON = 49.75, 14.6
ELEMENTS = {"Fprum": "wind", "Fmax": "gust", "D": "wdir", "T": "temp", "H": "rh", "SRA10M": "precip10"}
KEEP_H = 3


def _payload(js: dict) -> tuple[list[str], list[list]]:
    d = (js.get("data") or {}).get("data") or {}
    return [h.strip() for h in str(d.get("header", "")).split(",")], d.get("values") or []


def parse_meta(js: dict) -> list[dict]:
    """meta1 (WSI, GH_ID, FULL_NAME, GEOGR1 = dł., GEOGR2 = szer., ELEVATION, BEGIN_DATE) → stacje z pasa granicy."""
    head, vals = _payload(js)
    i = {h: k for k, h in enumerate(head)}
    out = []
    for v in vals:
        try:
            lon, lat = float(v[i["GEOGR1"]]), float(v[i["GEOGR2"]])
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if lat >= MIN_LAT and lon >= MIN_LON and lat <= 51.2 and lon <= 19.0:
            alt = v[i["ELEVATION"]] if "ELEVATION" in i else None
            out.append({"id": str(v[i["WSI"]]), "name": str(v[i["FULL_NAME"]]), "lat": lat, "lon": lon,
                        "alt": float(alt) if isinstance(alt, (int, float)) else None})
    return out


def parse_data(js: dict, now: datetime | None = None, keep_h: int = KEEP_H) -> list[tuple]:
    """Plik 10m stacji → [(stacja, pole, ts, wartość)] z ostatnich `keep_h` godzin; bez wartości pustych i z przyszłości."""
    now = now or datetime.now(timezone.utc)
    head, vals = _payload(js)
    i = {h: k for k, h in enumerate(head)}
    if not {"STATION", "ELEMENT", "DT", "VAL"} <= i.keys():
        return []
    out = []
    for v in vals:
        f = ELEMENTS.get(v[i["ELEMENT"]])
        if not f or v[i["VAL"]] is None:
            continue
        try:
            ts = datetime.fromisoformat(str(v[i["DT"]]).replace("Z", "+00:00"))
            val = float(v[i["VAL"]])
        except (TypeError, ValueError):
            continue
        if ts > now or (now - ts) > timedelta(hours=keep_h):
            continue
        out.append((str(v[i["STATION"]]), f, ts, val))
    return out


def _days(now: datetime) -> list[str]:
    d = [now.strftime("%Y%m%d")]
    if now.hour < KEEP_H:   # tuż po północy UTC ostatnie godziny są w pliku z poprzedniej doby
        d.append((now - timedelta(days=1)).strftime("%Y%m%d"))
    return d


def update() -> dict:
    now = datetime.now(timezone.utc)
    with httpx.Client(headers=HTTP_HEADERS, timeout=30, follow_redirects=True) as c:
        st: list[dict] = []
        for day in (now, now - timedelta(days=1)):   # metadane z dzisiaj, a gdy jeszcze ich nie ma — z wczoraj
            r = c.get(f"{BASE}/metadata/meta1-{day:%Y%m%d}.json")
            if r.status_code == 200:
                st = parse_meta(r.json())
                break

        def one(args):
            s, day = args
            try:
                r = c.get(f"{BASE}/data/10m-{s['id']}-{day}.json")
                return parse_data(r.json(), now) if r.status_code == 200 else []
            except Exception as e:  # noqa: BLE001 — jedna stacja bez danych nie zatrzymuje reszty
                log.debug("CHMI %s %s: %s", s["id"], day, e)
                return []

        with ThreadPoolExecutor(8) as ex:
            vals = [v for part in ex.map(one, [(s, d) for s in st for d in _days(now)]) for v in part]
    have = {v[0] for v in vals}
    n = OBS.store("chmi", [s for s in st if s["id"] in have], vals)
    out = {"stations": len(have), "values": len(vals), "new": n}
    log.info("CHMI obserwacje przy granicy: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update())
