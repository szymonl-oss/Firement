"""Obserwacje 10-minutowe DWD (Niemcy) ze stacji przy granicy z Polską — DWD Open Data (CDC), licencja otwarta.

Po co: w pasie przygranicznym (zachodniopomorskie, lubuskie, dolnośląskie) najbliższa stacja bywa po stronie
niemieckiej. Pobieramy tylko stacje na wschód od 13,8°E (≤ ok. 80 km od granicy): wiatr (FF_10, DD_10),
porywy (FX_10), temperaturę i wilgotność (TT_10, RF_10). Czas w plikach „now” jest w UTC.
Wartości -999 (brak) są pomijane. Wynik trafia do wspólnego magazynu `obs_value` (źródło `dwd`).
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx

from ..config import HTTP_HEADERS
from ..weather import obs as OBS

log = logging.getLogger(__name__)
BASE = "https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/10_minutes"
LIST = f"{BASE}/wind/now/zehn_now_ff_Beschreibung_Stationen.txt"
MIN_LON = 13.8
PRODUCTS = {  # katalog, prefiks pliku, {kolumna: pole}
    "wind": ("wind/now", "10minutenwerte_wind_{id}_now.zip", {"FF_10": "wind", "DD_10": "wdir"}),
    "extreme_wind": ("extreme_wind/now", "10minutenwerte_extrema_wind_{id}_now.zip", {"FX_10": "gust"}),
    "air_temperature": ("air_temperature/now", "10minutenwerte_TU_{id}_now.zip", {"TT_10": "temp", "RF_10": "rh"}),
}


def stations(client: httpx.Client) -> list[dict]:
    r = client.get(LIST)
    r.raise_for_status()
    out = []
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    for line in r.content.decode("latin1").splitlines()[2:]:
        m = re.match(r"\s*(\d+)\s+(\d{8})\s+(\d{8})\s+(-?\d+)\s+([\d.]+)\s+([\d.]+)\s+(.+?)\s{2,}", line)
        if not m:
            continue
        lat, lon = float(m.group(5)), float(m.group(6))
        if lon >= MIN_LON and 49.5 <= lat <= 55.0 and m.group(3) >= today:
            out.append({"id": m.group(1), "name": m.group(7), "lat": lat, "lon": lon, "alt": float(m.group(4))})
    return out


def parse_zip(content: bytes, cols: dict[str, str], station: str, keep_last: int = 18) -> list[tuple]:
    """Plik zip DWD (txt `;`) → [(station, field, ts, value)] z ostatnich `keep_last` pomiarów (3 h)."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = next(n for n in z.namelist() if n.endswith(".txt"))
        lines = z.read(name).decode("latin1").splitlines()
    head = [h.strip() for h in lines[0].split(";")]
    idx = {c: head.index(c) for c in cols if c in head}
    it = head.index("MESS_DATUM")
    out = []
    for line in lines[1:][-keep_last:]:
        p = [x.strip() for x in line.split(";")]
        try:
            ts = datetime.strptime(p[it], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
        except (ValueError, IndexError):
            continue
        for c, i in idx.items():
            try:
                v = float(p[i])
            except (ValueError, IndexError):
                continue
            if v > -998:
                out.append((station, cols[c], ts, v))
    return out


def update() -> dict:
    with httpx.Client(headers=HTTP_HEADERS, timeout=30, follow_redirects=True) as c:
        st = stations(c)

        def one(args):
            s, (path, fn, cols) = args
            try:
                r = c.get(f"{BASE}/{path}/{fn.format(id=s['id'])}")
                if r.status_code != 200:
                    return []
                return parse_zip(r.content, cols, s["id"])
            except Exception as e:  # noqa: BLE001 — jedna stacja bez danych nie zatrzymuje reszty
                log.debug("DWD %s %s: %s", s["id"], path, e)
                return []

        jobs = [(s, p) for s in st for p in PRODUCTS.values()]
        with ThreadPoolExecutor(8) as ex:
            vals = [v for part in ex.map(one, jobs) for v in part]
    n = OBS.store("dwd", st, vals)
    out = {"stations": len(st), "values": len(vals), "new": n}
    log.info("DWD obserwacje przy granicy: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(update())
