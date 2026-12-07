"""Obciążenie śniegiem (etap Y5): prognoza ECMWF IFS (open data, 0,25°, CC BY 4.0) — ekwiwalent wodny pokrywy śnieżnej
`sd` [m wody] → obciążenie gruntu s = sd × 1000 kg/m³ × 9,81 m/s² = sd × 9,81 kN/m².

Do czego: przesiew hal (handlowe, magazyny, hale sportowe) przed opadami i odwilżą — „kontrola dachów”. Porównanie
z wartością charakterystyczną obciążenia gruntu s_k strefy 1 wg PN-EN 1991-1-3 (załącznik krajowy): 0,7 kN/m² —
najniższa wartość w Polsce, więc przesiew jest ostrożny (w strefach 2–5 i w górach s_k jest wyższe). Dach płaski:
s = μ₁·s_k z μ₁ = 0,8 — ten sam współczynnik po obu stronach, więc stosunek prognozy do s_k jest stosunkiem obciążenia
dachu do obciążenia projektowego. **Założenie** (etykieta w UI): strefa 1, brak zasp i worków śnieżnych przy attykach
i uskokach (lokalnie nawet 2× więcej), budynek zaprojektowany na normę; model daje średnią komórki ~25 km.

Wynik: `DATA_DIR/snow/latest.json` = {"zrodlo", "bieg", "sk", "lat0", "lon0", "d", "nlat", "nlon",
"now": [kN/m² ×100, …], "max": [maks. z kroków 0–72 h ×100], "tmax": [krok maksimum, h]} — wiersze od północy
(lat0 = najdalej na północ), kolumny od zachodu. Ten sam plik w demo: export_static osint → osint/snow.json.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
import numpy as np

from ..config import DATA_DIR, HTTP_HEADERS
from .ecmwf_ens import BASE, coalesce, crop_index, split_grib, _get

log = logging.getLogger(__name__)
OUT = DATA_DIR / "snow"
SOURCE = "ECMWF IFS open data 0,25° (CC BY 4.0) — ekwiwalent wodny pokrywy śnieżnej (sd)"
SK_ZONE1 = 0.7          # kN/m², PN-EN 1991-1-3 NA, strefa 1 — założenie: najniższa w Polsce
G = 9.81
STEPS = tuple(range(0, 73, 6))


def run_prefix(run: datetime) -> str:
    return f"{BASE}/{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000"


def latest_run(client: httpx.Client, now: datetime | None = None) -> datetime:
    """Najnowszy bieg 00/12 UTC z opublikowanym krokiem 72 h."""
    now = now or datetime.now(timezone.utc)
    base = now.replace(minute=0, second=0, microsecond=0, hour=12 if now.hour >= 12 else 0)
    for k in range(6):
        run = base - timedelta(hours=12 * k)
        if client.head(f"{run_prefix(run)}-{STEPS[-1]}h-oper-fc.index").status_code == 200:
            return run
    raise RuntimeError("ECMWF Open Data: brak biegu IFS z ostatnich 3 dób")


def decode_field(msg: bytes):
    """Komunikat GRIB biegu deterministycznego (bez numeru członka) → (pole w bboxie PL, lats, lons)."""
    import eccodes
    g = eccodes.codes_new_from_message(msg)
    try:
        g_ = lambda k: eccodes.codes_get(g, k)  # noqa: E731
        ni, nj = g_("Ni"), g_("Nj")
        js, ii, lats, lons = crop_index(float(g_("latitudeOfFirstGridPointInDegrees")), float(g_("longitudeOfFirstGridPointInDegrees")),
                                        float(g_("iDirectionIncrementInDegrees")), ni, nj)
        return eccodes.codes_get_values(g).reshape(nj, ni)[js][:, ii].astype(np.float32), lats, lons
    finally:
        eccodes.codes_release(g)


def load_kn(sd_m: np.ndarray) -> np.ndarray:
    """Ekwiwalent wodny [m] → obciążenie gruntu [kN/m²]."""
    return np.clip(sd_m, 0, None) * G


def ratio(load: float, sk: float = SK_ZONE1) -> float:
    return load / sk


def summarize(fields: dict[int, np.ndarray]) -> dict:
    """Pola sd per krok → now (krok 0), maksimum 0–72 h i krok maksimum."""
    steps = sorted(fields)
    stack = np.stack([load_kn(fields[s]) for s in steps])
    arg = stack.argmax(axis=0)
    return {"now": stack[0], "max": stack.max(axis=0), "tmax": np.asarray(steps)[arg]}


def fetch(now: datetime | None = None) -> dict:
    with httpx.Client(headers=HTTP_HEADERS, timeout=60, follow_redirects=True) as c:
        run = latest_run(c, now)
        fields, lats, lons = {}, None, None
        for s in STEPS:
            url = f"{run_prefix(run)}-{s}h-oper-fc"
            ent = [d for d in (json.loads(x) for x in _get(c, url + ".index").text.splitlines() if x.strip())
                   if d.get("param") == "sd" and d.get("levtype") == "sfc"]
            if not ent:
                continue
            (a, b), = coalesce(ent[:1])
            r = _get(c, url + ".grib2", {"Range": f"bytes={a}-{b}"})
            for m in split_grib(r.content):
                v, lats, lons = decode_field(m)
                fields[s] = v
    if 0 not in fields:
        raise RuntimeError("ECMWF: brak pola sd w kroku 0")
    sm = summarize(fields)
    q = lambda a: [int(round(x * 100)) for x in a.ravel()]  # noqa: E731
    return {"zrodlo": SOURCE, "bieg": run.isoformat(), "pobrano": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sk": SK_ZONE1, "sk_opis": "s_k strefy 1 (PN-EN 1991-1-3 NA) — założenie: najniższa wartość w Polsce",
            "lat0": float(lats[0]), "lon0": float(lons[0]), "d": float(round(lats[0] - lats[1], 4)), "nlat": len(lats), "nlon": len(lons),
            "now": q(sm["now"]), "max": q(sm["max"]), "tmax": [int(x) for x in sm["tmax"].ravel()], "kroki": sorted(fields)}


def update() -> dict:
    d = fetch()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "latest.json").write_text(json.dumps(d, separators=(",", ":")))
    mx = max(d["max"]) / 100
    log.info("śnieg: bieg %s, maks. %.2f kN/m² (%.0f%% s_k strefy 1)", d["bieg"], mx, 100 * mx / SK_ZONE1)
    return {"bieg": d["bieg"], "max_kn": mx, "punkty_50": sum(v >= 50 * SK_ZONE1 for v in d["max"])}


def latest() -> dict | None:
    f = OUT / "latest.json"
    return json.loads(f.read_text()) if f.exists() else None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(update())
