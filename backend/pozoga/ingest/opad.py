"""Gęsta sieć opadowa IMGW-PIB (posterunki opadowe, sumy dobowe) + hydrologia miejska z OSM — dane do modelu podtopień.

Sieć synoptyczna (~60 stacji) nie widzi lokalnych ulew, a podtopienia (`psp_daily.kind = rain`) to zjawisko lokalne.
Publiczna statystyka IMGW (`dane_meteorologiczne/dobowe/opad`, paczki miesięczne) ma ~500 posterunków dziennie
w latach 2021–2025. Publicznego archiwum radaru (sumy PAC / SRI) nie ma — radar zastępuje posterunki tylko „na dziś”
(`ingest/radar.py`, akumulacja), a klatki archiwizujemy od teraz.

Współrzędne posterunków: kod IMGW (np. 249180020) niesie kwadrat 1° × 1° (cyfry 2–3 = szerokość, 4–5 = długość),
nazwę dopasowujemy do miejscowości OSM (`place=*`) w tym kwadracie; nazwy niejednoznaczne (punkty > 5 km od siebie)
odrzucamy. Gdy dopasowanie obejmie < 60% posterunków, model podtopień nie używa sieci opadowej (raport w meta).

Z tego samego przebiegu po pliku OSM Polski: długość cieków (`waterway=stream|ditch|drain|canal|river`) i liczba
przepustów (`tunnel=culvert`) oraz wpustów (`man_made=storm_drain`, `manhole=drain`) w komórkach H3 r6.
"""
from __future__ import annotations

import io
import logging
import re
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
BASE = "https://danepubliczne.imgw.pl/data/dane_pomiarowo_obserwacyjne/dane_meteorologiczne"
RAW = DATA_DIR / "raw" / "imgw_opad"
OSM = DATA_DIR / "raw" / "osm" / "poland-latest.osm.pbf"
PLACES = DATA_DIR / "derived" / "osm_places.parquet"
HYDRO = DATA_DIR / "derived" / "osm_hydro_r6.parquet"
YEARS = range(2020, 2026)
COLS = ["station", "name", "y", "m", "d", "precip", "w_precip", "kind", "snow_cover", "w_snow_cover", "fresh_snow",
        "w_fresh_snow", "gats", "w_gats", "rpsn", "w_rpsn"]
AMBIG_KM = 5.0
MIN_SHARE = 0.6
WATERWAYS = {"stream", "ditch", "drain", "canal", "river"}
DDL = """
CREATE TABLE IF NOT EXISTS opad_station (station text PRIMARY KEY, name text, lat real, lon real, match text);
CREATE TABLE IF NOT EXISTS opad_daily (station text, date date, precip real, PRIMARY KEY (station, date));
"""


# ------------------------------------------------------------------ pobieranie i parsowanie
def _list(client: httpx.Client, url: str) -> list[str]:
    return re.findall(r'href="([^"?/]+\.zip)"', client.get(url).text)


def download(years=YEARS) -> list[Path]:
    RAW.mkdir(parents=True, exist_ok=True)
    out = []
    with httpx.Client(headers=HTTP_HEADERS, timeout=120, follow_redirects=True) as c:
        for y in years:
            for f in _list(c, f"{BASE}/dobowe/opad/{y}/"):
                p = RAW / f
                if not p.exists():
                    r = c.get(f"{BASE}/dobowe/opad/{y}/{f}")
                    r.raise_for_status()
                    p.write_bytes(r.content)
                out.append(p)
        wk = RAW / "wykaz_stacji.csv"
        if not wk.exists():
            wk.write_bytes(c.get(f"{BASE}/wykaz_stacji.csv").content)
    return out


def parse_csv(raw: bytes) -> pd.DataFrame:
    """Plik o_d_MM_RRRR.csv (cp1250, bez nagłówka) → station, name, date, precip.
    Status 9 (brak zjawiska) → 0 mm; 8 (brak pomiaru) i Z (opad zbiorczy za kilka dni) → brak wartości."""
    df = pd.read_csv(io.BytesIO(raw), header=None, names=COLS, encoding="cp1250", dtype=str, keep_default_na=False)
    df = df[df.y.str.strip().str.isdigit()]                 # część plików ma wiersz nagłówka (kansp, kapost, dorok…)
    df["station"] = df.station.str.strip()
    df["name"] = df.name.str.strip()
    v = pd.to_numeric(df.precip.str.strip().replace("", np.nan), errors="coerce")
    st = df.w_precip.str.strip()
    v = v.where(st != "9", 0.0).where(~st.isin(["8", "Z"]), np.nan)
    v = v.where(~(v.isna() & (st == "")), np.nan)
    df["date"] = pd.to_datetime(dict(year=df.y.astype(int), month=df.m.astype(int), day=df.d.astype(int)), errors="coerce")
    return pd.DataFrame({"station": df.station, "name": df.name, "date": df.date, "precip": v}).dropna(subset=["date"])


def fill_dry_days(df: pd.DataFrame) -> pd.DataFrame:
    """„Brak zjawiska to również brak dnia w istniejącym miesiącu”: dni nieobecne w miesiącu, w którym posterunek
    raportował → 0 mm. Dni z brakiem pomiaru (status 8 / Z, wiersz z NaN) zostają NaN."""
    df = df.copy()
    df["ym"] = df.date.dt.to_period("M")
    full = []
    for (st, ym), g in df.groupby(["station", "ym"], sort=False):
        days = pd.date_range(ym.start_time, ym.end_time.normalize(), freq="D")
        f = pd.DataFrame({"date": days})
        f = f.merge(g[["date", "precip"]], on="date", how="left", indicator=True)
        f.loc[f._merge == "left_only", "precip"] = 0.0
        f["station"] = st
        full.append(f[["station", "date", "precip"]])
    return pd.concat(full, ignore_index=True) if full else df[["station", "date", "precip"]]


def parse_zip(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        return pd.concat([parse_csv(z.read(n)) for n in z.namelist() if n.lower().endswith(".csv")], ignore_index=True)


# ------------------------------------------------------------------ lokalizacja posterunków
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.upper().replace("Ł", "L")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]+", " ", s).strip()


def square(code: str) -> tuple[int, int] | None:
    """Kwadrat 1° z kodu posterunku IMGW (2 RR LL xxxx: RR = szerokość, LL = długość)."""
    code = str(code).strip()
    if len(code) != 9 or not code.isdigit():
        return None
    la, lo = int(code[1:3]), int(code[3:5])
    return (la, lo) if 48 <= la <= 55 and 13 <= lo <= 24 else None


def _hav(a1, o1, a2, o2):
    a1, o1, a2, o2 = map(np.radians, (a1, o1, a2, o2))
    h = np.sin((a2 - a1) / 2) ** 2 + np.cos(a1) * np.cos(a2) * np.sin((o2 - o1) / 2) ** 2
    return 2 * 6371 * np.arcsin(np.sqrt(h))


def locate(stations: pd.DataFrame, places: pd.DataFrame) -> pd.DataFrame:
    """station, name → lat, lon, match ('name' | 'prefix' | None). places: name, lat, lon."""
    pl = places.assign(key=[norm(x) for x in places.name])
    by_key = {k: g for k, g in pl.groupby("key")}
    rows = []
    for r in stations.itertuples():
        sq = square(r.station)
        lat = lon = None
        how = None
        if sq:
            n = norm(r.name)
            cands = [(n, "name")]
            parts = re.split(r"[ -]", r.name.strip(), maxsplit=1)
            if len(parts) > 1:
                cands.append((norm(parts[0]), "prefix"))
            for key, kind in cands:
                g = by_key.get(key)
                if g is None:
                    continue
                g = g[(g.lat >= sq[0] - 0.02) & (g.lat < sq[0] + 1.02) & (g.lon >= sq[1] - 0.02) & (g.lon < sq[1] + 1.02)]
                if g.empty:
                    continue
                d = _hav(g.lat.to_numpy()[:, None], g.lon.to_numpy()[:, None], g.lat.to_numpy()[None], g.lon.to_numpy()[None])
                if d.max() <= AMBIG_KM:
                    lat, lon, how = float(g.lat.mean()), float(g.lon.mean()), kind
                    break
                # niejednoznaczne: kilka miejscowości o tej nazwie w kwadracie — pomijamy
                break
        rows.append({"station": r.station, "name": r.name, "lat": lat, "lon": lon, "match": how})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ OSM: miejscowości, cieki, przepusty, wpusty
def osm_extract(pbf: Path = OSM) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Jedno przejście po pliku OSM (filtr kluczy w C++): miejscowości i hydrologia w komórkach r6."""
    import h3
    import osmium
    from osmium.filter import KeyFilter
    places, wkm, culv, drains = [], defaultdict(float), defaultdict(int), defaultdict(int)
    fp = (osmium.FileProcessor(str(pbf)).with_locations()
          .with_filter(KeyFilter("place", "waterway", "tunnel", "man_made", "manhole")))
    for o in fp:
        t = o.tags
        if o.is_node():
            if not o.location.valid():
                continue
            if t.get("place") in ("city", "town", "village", "hamlet", "suburb", "isolated_dwelling", "locality",
                                  "neighbourhood", "quarter") and t.get("name"):
                places.append((t["name"], o.location.lat, o.location.lon, t["place"]))
            if t.get("man_made") == "storm_drain" or t.get("manhole") == "drain":
                drains[h3.latlng_to_cell(o.location.lat, o.location.lon, 6)] += 1
        elif o.is_way():
            ww, tun = t.get("waterway"), t.get("tunnel")
            if ww not in WATERWAYS and tun != "culvert":
                continue
            try:
                pts = [(n.lat, n.lon) for n in o.nodes if n.location.valid()]
            except osmium.InvalidLocationError:
                continue
            if not pts:
                continue
            if tun == "culvert":
                la, lo = pts[len(pts) // 2]
                culv[h3.latlng_to_cell(la, lo, 6)] += 1
            if ww in WATERWAYS:
                for (a1, o1), (a2, o2) in zip(pts, pts[1:]):
                    wkm[h3.latlng_to_cell((a1 + a2) / 2, (o1 + o2) / 2, 6)] += float(_hav(a1, o1, a2, o2))
    pl = pd.DataFrame(places, columns=["name", "lat", "lon", "place"])
    keys = set(wkm) | set(culv) | set(drains)
    hy = pd.DataFrame({"h3": list(keys)})
    hy["stream_km"] = [round(wkm.get(k, 0.0), 2) for k in hy.h3]
    hy["culverts"] = [culv.get(k, 0) for k in hy.h3]
    hy["drains"] = [drains.get(k, 0) for k in hy.h3]
    PLACES.parent.mkdir(parents=True, exist_ok=True)
    pl.to_parquet(PLACES)
    hy.to_parquet(HYDRO)
    log.info("OSM: %d miejscowości, %d komórek z ciekami / przepustami / wpustami", len(pl), len(hy))
    return pl, hy


def load_places() -> pd.DataFrame:
    return pd.read_parquet(PLACES) if PLACES.exists() else osm_extract()[0]


def load_hydro() -> pd.DataFrame:
    return pd.read_parquet(HYDRO) if HYDRO.exists() else osm_extract()[1]


# ------------------------------------------------------------------ zapis
def update(years=YEARS) -> dict:
    db.execute(DDL)
    files = download(years)
    raw = pd.concat([parse_zip(p) for p in files], ignore_index=True).drop_duplicates(["station", "date"])
    st = raw.drop_duplicates("station", keep="last")[["station", "name"]]
    df = fill_dry_days(raw).dropna(subset=["precip"])
    loc = locate(st, load_places())
    share = float(loc.lat.notna().mean())
    db.execute("TRUNCATE opad_station")
    db.copy_df(loc[["station", "name", "lat", "lon", "match"]], "opad_station")
    db.execute("TRUNCATE opad_daily")
    keep = df[df.station.isin(set(loc.station[loc.lat.notna()]))]
    db.copy_df(keep[["station", "date", "precip"]], "opad_daily")
    out = {"stations": len(st), "located": int(loc.lat.notna().sum()), "share": round(share, 3),
           "rows": len(keep), "years": f"{min(years)}–{max(years)}", "usable": share >= MIN_SHARE}
    log.info("Posterunki opadowe: %s", out)
    return out


def daily(d0, d1) -> pd.DataFrame:
    return db.query_df("""SELECT o.station, o.date, o.precip, s.lat, s.lon FROM opad_daily o JOIN opad_station s USING (station)
                          WHERE s.lat IS NOT NULL AND o.date BETWEEN %s AND %s""", (d0, d1))


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if sys.argv[1:] == ["osm"]:
        osm_extract()
    else:
        print(update())
