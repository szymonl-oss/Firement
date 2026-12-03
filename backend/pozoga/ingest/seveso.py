"""Zakłady o dużym (ZDR) i zwiększonym (ZZR) ryzyku wystąpienia poważnej awarii przemysłowej (dyrektywa Seveso III).

Źródło: wykazy Głównego Inspektoratu Ochrony Środowiska na dane.gov.pl (zbiór 2540, stan 31.12.2024) — nazwa,
województwo, adres. Wykaz nie ma współrzędnych: adresy geokodujemy usługą GUGiK UUG (`services.gugik.gov.pl/uug`,
punkty adresowe PRG, EPSG:2180). Gdy numer nie zostanie odnaleziony, bierzemy samą miejscowość (dokładność
„miejscowość”, zapisana w atrybutach) — wtedy punkt to środek miejscowości, nie zakład.

Zakłady trafiają do tabeli `infra` jako rodzaje `seveso_zdr` / `seveso_zzr` (sektor „zakłady Seveso”), więc działają
w nich ekspozycja na zagrożenia, ISOK, dojazd PSP i wyszukiwarka. Wywoływane też na końcu `infra.update()`.
"""
from __future__ import annotations

import json
import logging
import re
import time

import h3
import httpx
import pandas as pd
from pyproj import Transformer

from .. import db
from ..config import DATA_DIR, H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)

URLS = {"zdr": "https://api.dane.gov.pl/media/resources/20251229/ZDR_stan_31122024r_vk8KX4K.xlsx",
        "zzr": "https://api.dane.gov.pl/media/resources/20251229/ZZR_stan_31122024r_V8NcOrb.xlsx"}
RAW = DATA_DIR / "raw" / "seveso"
CACHE = RAW / "geocode.json"
UUG = "https://services.gugik.gov.pl/uug/"
TO_WGS = Transformer.from_crs(2180, 4326, always_xy=True)
STAN = "GIOŚ, stan 31.12.2024"


def read() -> pd.DataFrame:
    RAW.mkdir(parents=True, exist_ok=True)
    out = []
    for k, url in URLS.items():
        p = RAW / f"{k}.xlsx"
        if not p.exists():
            p.write_bytes(httpx.get(url, headers=HTTP_HEADERS, timeout=120, follow_redirects=True).content)
        x = pd.read_excel(p, header=None).iloc[1:, :5]
        x.columns = ["lp", "woj", "name", "addr", "www"]
        x = x[x.name.notna() & x.addr.notna()]
        out.append(x.assign(cls=k, n=range(1, len(x) + 1)))
    df = pd.concat(out, ignore_index=True)
    clean = lambda s: re.sub(r"\s+", " ", str(s)).strip()  # noqa: E731
    df["name"] = df.name.map(clean)
    df["addr"] = df.addr.map(clean)
    df["www"] = df.www.map(lambda s: clean(s) if isinstance(s, str) else None)
    return df


def _q(client: httpx.Client, address: str) -> dict | None:
    for _ in range(3):
        try:
            r = client.get(UUG, params={"request": "GetAddress", "address": address}, timeout=30)
            res = (r.json().get("results") or {})
            return res.get("1")
        except Exception:  # noqa: BLE001 — chwilowy błąd usługi
            time.sleep(2)
    return None


PREFIX = re.compile(r"\s(?:ul|al|pl|os|aleja|ulica)\.?\s", re.I)


def candidates(addr: str) -> list[tuple[str, str]]:
    """Warianty zapytania od najdokładniejszego. Usługa UUG wymaga przecinka między miejscowością a ulicą.
    Adresy z wykazu: „kod poczta [miejscowość] [ul. ulica] numer” — miejscowość bywa inna niż poczta
    („59-230 Prochowice Kawice”), więc próbujemy też samych końcowych słów jako miejscowości."""
    m = re.match(r"(\d{2}-\d{3})\s+(.*)", addr)
    rest = (m.group(2) if m else addr).replace(",", " ").strip()
    rest = re.sub(r"\s+", " ", rest)
    out: list[tuple[str, str]] = []
    sp = PREFIX.search(" " + rest)
    if sp:
        city = (" " + rest)[:sp.start()].strip()
        street = (" " + rest)[sp.end():].strip()
        sm = re.match(r"(.*?)\s+(\d+\s*[A-Za-z]?)(?:[/\s].*)?$", street)
        st, num = (sm.group(1), sm.group(2).replace(" ", "")) if sm else (street, "")
        words = city.split()
        for i in range(len(words)):
            loc = " ".join(words[i:])
            out.append((f"{loc}, {st} {num}".strip(), "adres"))
        out.append((f"{words[-1] if words else city}, {st}", "ulica"))
        locs = [" ".join(words[i:]) for i in range(len(words))]
    else:
        nm = re.search(r"\s(\d+\s*[A-Za-z]{0,2})(?:/[\d/]+)?$", " " + rest)
        num = nm.group(1).replace(" ", "") if nm else ""
        base = (" " + rest)[:nm.start()].strip() if nm else rest
        base = re.sub(r"\b(Działka|dz\.|LG)\b.*$", "", base).strip()
        words = base.split()
        locs = [" ".join(words[i:]) for i in range(len(words))]
        if num:
            for loc in locs:                       # najdłuższa nazwa najpierw (najmniej dwuznaczna)
                out.append((f"{loc} {num}", "adres"))
    for loc in locs:
        out.append((loc, "miejscowość"))
    return out


def geocode(df: pd.DataFrame) -> pd.DataFrame:
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    with httpx.Client(headers=HTTP_HEADERS) as client:
        for a in df.addr.unique():
            if a in cache:
                continue
            hit = None
            code = (re.match(r"(\d{2}-\d{3})", a) or [None, None])[1]
            for q, acc in candidates(a):
                r = _q(client, q)
                if r and r.get("x"):
                    lon, lat = TO_WGS.transform(float(r["x"]), float(r["y"]))
                    if acc == "adres" and (not r.get("number") or (code and r.get("code") and r["code"] != code)):
                        continue
                    hit = {"lat": lat, "lon": lon, "acc": "adres" if acc == "adres" else ("ulica" if r.get("street") else "miejscowość"),
                           "teryt": r.get("teryt")}
                    break
                time.sleep(0.1)
            cache[a] = hit
    CACHE.write_text(json.dumps(cache, ensure_ascii=False))
    g = df.addr.map(cache)
    df = df.assign(lat=g.map(lambda v: v and v["lat"]), lon=g.map(lambda v: v and v["lon"]),
                   acc=g.map(lambda v: v and v["acc"]))
    return df


def load() -> int:
    from .infra import KINDS, _isok_classes
    df = geocode(read())
    miss = df.lat.isna()
    if miss.any():
        log.warning("Seveso: bez lokalizacji %s: %s", int(miss.sum()), df[miss].addr.tolist()[:10])
    df = df[~miss].copy()
    df["id"] = [f"seveso:{c}:{n}" for c, n in zip(df.cls, df.n)]
    df["kind"] = "seveso_" + df.cls
    df["sector"] = df.kind.map(lambda k: KINDS[k][1])
    df["crit"] = df.kind.map(lambda k: KINDS[k][3])
    df["attrs"] = [json.dumps({"adres": a, "lokalizacja": acc, "website": w, "źródło": STAN}, ensure_ascii=False)
                   for a, acc, w in zip(df.addr, df.acc, df.www)]
    df["osm"] = None
    df["ref"] = None
    df["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(df.lat, df.lon)]
    df["isok"] = _isok_classes(df.lat.to_numpy(), df.lon.to_numpy())
    df["wkt"] = [f"POINT({x:.6f} {y:.6f})" for x, y in zip(df.lon, df.lat)]
    db.execute("DELETE FROM infra WHERE kind LIKE 'seveso%'")
    cols = ["id", "osm", "kind", "sector", "name", "ref", "attrs", "crit", "lat", "lon", "h3", "isok"]
    db.upsert_df(df[cols + ["wkt"]], "infra", key=["id"], columns=cols + ["wkt"],
                 geom_sql={"geom": "ST_GeomFromText(wkt, 4326)"})
    db.execute("""UPDATE infra i SET t_psp = r.m FROM (
                    SELECT sr.h3, min(sr.minutes) m FROM station_reach sr JOIN fire_station f ON f.id = sr.station_id
                    WHERE f.kind = 'PSP' GROUP BY sr.h3) r WHERE r.h3 = i.h3 AND i.kind LIKE 'seveso%'""")
    log.info("Seveso: %s zakładów (%s dokładnie, %s wg miejscowości)", len(df), int((df.acc == "adres").sum()),
             int((df.acc != "adres").sum()))
    db.log_job("seveso", len(df))
    return len(df)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(load())
