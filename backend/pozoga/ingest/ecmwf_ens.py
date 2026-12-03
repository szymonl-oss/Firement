"""Prognoza zespołowa ECMWF IFS ENS wprost z ECMWF Open Data (data.ecmwf.int, CC BY 4.0, bez klucza i limitu zapytań).

Z każdego biegu (00 / 12 UTC) pobieramy tylko potrzebne pola: indeks JSON każdego pliku kroku podaje przesunięcie
i długość każdego komunikatu GRIB, więc jedno zapytanie HTTP z wieloma zakresami (`Range: bytes=a-b,c-d,…`) na krok
przynosi 50 członków × kilka parametrów. Komunikaty dekodujemy w pamięci (eccodes) i od razu przycinamy do Polski;
na dysk trafia tylko mała tablica dobowa (`DATA_DIR/ens/<bieg>.npz`, archiwum do weryfikacji).

Parametry (kroki co 3 h do 144 h):
- `10fg` — maksymalny poryw z ostatniej GODZINY przed krokiem (stepRange 23-24) → dobowe maksimum z 8 próbek
  zaniża maksimum z 24 h; korygujemy je współczynnikiem względem prognozy deterministycznej (mediana zespołu ↔
  prognoza w węzłach, ten sam bieg dnia), zapisanym w meta (`gust_ratio`);
- `mx2t3` / `mn2t3` — maksimum / minimum temperatury z 3 h → Tmax / Tmin doby;
- `tp` / `sf` — opad i opad śniegu (woda) narastająco od startu → różnice na granicach doby lokalnej (najbliższy
  krok 3-godzinny do północy czasu polskiego; śnieg w cm jak w prognozie deterministycznej: 1 mm wody ≈ 0,7 cm).

Wynik: (a) 168 węzłów Delty (interpolacja dwuliniowa) w `hazard_ensemble` — z nich liczy model skutków;
(b) gęsta siatka 0,25° nad Polską (`ens_grid`, węzły `ens:<i>`) — z niej silnik bierze prawdopodobieństwo dla komórek.
Kolejność źródeł (`refresh`): ECMWF Open Data → Open-Meteo Ensemble → (silnik) prognoza deterministyczna.
"""
from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
BASE = "https://data.ecmwf.int/forecasts"
WAW = ZoneInfo("Europe/Warsaw")
LAT0, LAT1, LON0, LON1 = 48.75, 55.25, 13.5, 24.5      # bbox Polski z marginesem (stopnie)
RES = 0.25
P3 = ("10fg", "mx2t3", "mn2t3")                       # pola z każdego kroku 3-godzinnego
ACC = ("tp", "sf")                                     # pola narastające — tylko na granicach doby
SNOW_CM_PER_MM = 0.7
DAYS = 4
LAND_KM = 15.0                                         # punkt siatki „nad Polską”: komórka H3 r6 w promieniu 15 km
GUST_RATIO = (1.0, 1.35)
WORKERS = 4
MAX_RANGES = 100                                       # serwer: najwyżej 128 zakresów w jednym zapytaniu
OUT = ["gust_max", "precip", "snow", "tmax", "tmin"]
SOURCE = "ECMWF Open Data (IFS ENS 0,25°)"
DDL = """
CREATE TABLE IF NOT EXISTS hazard_ensemble (node_id text, date date, member smallint, gust_max real, precip real, snow real,
  tmax real, tmin real, PRIMARY KEY (node_id, date, member));
CREATE TABLE IF NOT EXISTS hazard_ensemble_meta (id int PRIMARY KEY DEFAULT 1, model text, members int, nodes int,
  fetched_at timestamptz, requests int);
ALTER TABLE hazard_ensemble_meta ADD COLUMN IF NOT EXISTS source text;
ALTER TABLE hazard_ensemble_meta ADD COLUMN IF NOT EXISTS run timestamptz;
ALTER TABLE hazard_ensemble_meta ADD COLUMN IF NOT EXISTS points int;
ALTER TABLE hazard_ensemble_meta ADD COLUMN IF NOT EXISTS gust_ratio real;
ALTER TABLE hazard_ensemble_meta ADD COLUMN IF NOT EXISTS mbytes real;
CREATE TABLE IF NOT EXISTS ens_grid (point_id text PRIMARY KEY, lat real, lon real);
"""


# ------------------------------------------------------------------ bieg, kroki, zakresy
def run_prefix(run: datetime) -> str:
    return f"{BASE}/{run:%Y%m%d}/{run:%H}z/ifs/0p25/enfo/{run:%Y%m%d%H}0000"


def latest_run(client: httpx.Client, now: datetime | None = None, need_step: int = 96) -> datetime:
    """Najnowszy bieg 00/12 UTC, którego plik kroku `need_step` jest już opublikowany."""
    now = now or datetime.now(timezone.utc)
    base = now.replace(minute=0, second=0, microsecond=0, hour=12 if now.hour >= 12 else 0)
    for k in range(6):
        run = base - timedelta(hours=12 * k)
        r = client.head(f"{run_prefix(run)}-{need_step}h-enfo-ef.index")
        if r.status_code == 200:
            return run
    raise RuntimeError("ECMWF Open Data: brak opublikowanego biegu ENS z ostatnich 3 dób")


def plan_steps(run: datetime, d0: date, days: int = DAYS) -> tuple[list[int], list[int]]:
    """(kroki 3-godzinne z oknami w dobach d0..d0+days-1, kroki granic doby lokalnej [days+1])."""
    mids = [datetime(d.year, d.month, d.day, tzinfo=WAW).astimezone(timezone.utc)
            for d in (d0 + timedelta(days=k) for k in range(days + 1))]
    hrs = [(m - run).total_seconds() / 3600 for m in mids]
    steps = [s for s in range(3, 145, 3) if hrs[0] < s <= hrs[-1] + 1e-9]
    bounds = [int(min(max(round(h / 3) * 3, 0), 144)) for h in hrs]
    return steps, bounds


def day_index(run: datetime, step: int, d0: date) -> int:
    """Doba lokalna (0..) okna kończącego się w kroku `step` (koniec okna − 1 min)."""
    t = (run + timedelta(hours=step) - timedelta(minutes=1)).astimezone(WAW).date()
    return (t - d0).days


def select(index_text: str, params: tuple[str, ...]) -> list[dict]:
    out = []
    for line in index_text.splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("levtype") == "sfc" and d.get("param") in params and d.get("type") in ("pf", "cf"):
            out.append(d)
    return sorted(out, key=lambda d: d["_offset"])


def coalesce(entries: list[dict], gap: int = 0) -> list[tuple[int, int]]:
    """Wpisy indeksu → scalone zakresy bajtów [a, b] (włącznie)."""
    rs: list[list[int]] = []
    for d in entries:
        a, b = d["_offset"], d["_offset"] + d["_length"] - 1
        if rs and a <= rs[-1][1] + 1 + gap:
            rs[-1][1] = max(rs[-1][1], b)
        else:
            rs.append([a, b])
    return [(a, b) for a, b in rs]


def split_grib(buf: bytes):
    """Komunikaty GRIB2 z dowolnego strumienia (np. multipart/byteranges): szukamy „GRIB”, długość z sekcji 0."""
    i = buf.find(b"GRIB")
    while i >= 0 and i + 16 <= len(buf):
        n = int.from_bytes(buf[i + 8:i + 16], "big") if buf[i + 7] == 2 else int.from_bytes(buf[i + 4:i + 7], "big")
        if n <= 0 or i + n > len(buf):
            break
        yield buf[i:i + n]
        i = buf.find(b"GRIB", i + n)


# ------------------------------------------------------------------ dekodowanie i przycięcie
_CROP: dict = {}


def crop_index(lat_first: float, lon_first: float, d: float, ni: int, nj: int):
    """Wycinek siatki regularnej (szerokość malejąca od lat_first) dla bboxu PL → (slice j, indeksy i, lats, lons)."""
    key = (lat_first, lon_first, d, ni, nj)
    if key not in _CROP:
        j0, j1 = int(round((lat_first - LAT1) / d)), int(round((lat_first - LAT0) / d))
        i0 = int(round(((LON0 - lon_first) % 360) / d))
        n = int(round((LON1 - LON0) / d)) + 1
        ii = (i0 + np.arange(n)) % ni
        lats = lat_first - np.arange(j0, j1 + 1) * d
        lons = ((lon_first + ii * d + 180) % 360) - 180
        _CROP[key] = (slice(j0, j1 + 1), ii, lats, lons)
    return _CROP[key]


def decode(msg: bytes):
    """Komunikat GRIB → (param, członek, krok, pole [lat malejąco, lon rosnąco] w bboxie PL, lats, lons)."""
    import eccodes
    g = eccodes.codes_new_from_message(msg)
    try:
        g_ = lambda k: eccodes.codes_get(g, k)  # noqa: E731
        ni, nj = g_("Ni"), g_("Nj")
        js, ii, lats, lons = crop_index(float(g_("latitudeOfFirstGridPointInDegrees")),
                                        float(g_("longitudeOfFirstGridPointInDegrees")),
                                        float(g_("iDirectionIncrementInDegrees")), ni, nj)
        v = eccodes.codes_get_values(g).reshape(nj, ni)[js][:, ii].astype(np.float32)
        step = int(str(g_("stepRange")).split("-")[-1])
        return g_("shortName"), int(g_("number")), step, v, lats, lons
    finally:
        eccodes.codes_release(g)


# ------------------------------------------------------------------ pobieranie biegu
def _get(client: httpx.Client, url: str, headers: dict | None = None) -> httpx.Response:
    for attempt in range(5):
        try:
            r = client.get(url, headers=headers)
            if r.status_code == 429 and "ranges" in r.text:
                raise RuntimeError(f"ECMWF: {r.text.strip()}")
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(10 * (attempt + 1))
                continue
            r.raise_for_status()
            return r
        except httpx.TransportError as e:
            log.warning("ECMWF %s: %s", url.rsplit("/", 1)[-1], e)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"ECMWF: nie pobrano {url}")


def fetch_step(client: httpx.Client, run: datetime, step: int, params: tuple[str, ...]) -> tuple[list, int]:
    url = f"{run_prefix(run)}-{step}h-enfo-ef"
    ent = select(_get(client, url + ".index").text, params)
    if not ent:
        return [], 0
    rs = coalesce(ent)
    out, nbytes = [], 0
    for k in range(0, len(rs), MAX_RANGES):
        chunk = rs[k:k + MAX_RANGES]
        r = _get(client, url + ".grib2", {"Range": "bytes=" + ",".join(f"{a}-{b}" for a, b in chunk)})
        nbytes += len(r.content)
        if r.status_code == 200 and len(chunk) > 1:
            raise RuntimeError("ECMWF: serwer zignorował zakresy (200 zamiast 206)")
        out.extend(decode(m) for m in split_grib(r.content))
    return out, nbytes


def fetch(run: datetime, d0: date, client: httpx.Client) -> dict:
    """Bieg → dobowe pola [członek, doba, zmienna, lat, lon] dla bboxu PL + osie."""
    steps, bounds = plan_steps(run, d0)
    need: dict[int, tuple[str, ...]] = {s: P3 for s in steps}
    for b in bounds:
        need[b] = tuple(sorted(set(need.get(b, ())) | set(ACC)))
    jobs = sorted(need.items())
    t0 = time.time()
    with ThreadPoolExecutor(WORKERS) as ex:
        res = list(ex.map(lambda sp: fetch_step(client, run, sp[0], sp[1]) if sp[0] > 0 else ([], 0), jobs))
    fields = [f for r, _ in res for f in r]
    mb = sum(n for _, n in res) / 1e6
    if not fields:
        raise RuntimeError("ECMWF: brak pól w biegu")
    lats, lons = fields[0][4], fields[0][5]
    members = sorted({f[1] for f in fields})
    mi = {m: k for k, m in enumerate(members)}
    M, ny, nx = len(members), len(lats), len(lons)
    gust = np.full((M, DAYS, ny, nx), np.nan, np.float32)
    tmax = np.full_like(gust, np.nan)
    tmin = np.full_like(gust, np.nan)
    acc = {p: np.full((M, DAYS + 1, ny, nx), np.nan, np.float32) for p in ACC}
    for p, m, s, v, *_ in fields:
        if p in ACC:
            for k, b in enumerate(bounds):
                if b == s:
                    acc[p][mi[m], k] = v
            continue
        k = day_index(run, s, d0)
        if not 0 <= k < DAYS or s not in need or p not in P3:
            continue
        if p == "10fg":
            gust[mi[m], k] = np.fmax(gust[mi[m], k], v * 3.6)
        elif p == "mx2t3":
            tmax[mi[m], k] = np.fmax(tmax[mi[m], k], v - 273.15)
        elif p == "mn2t3":
            tmin[mi[m], k] = np.fmin(tmin[mi[m], k], v - 273.15)
    for k, b in enumerate(bounds):
        if b == 0:                                  # start biegu: sumy narastające = 0
            for p in ACC:
                acc[p][:, k] = 0.0
    tp = np.clip(np.diff(acc["tp"], axis=1), 0, None) * 1000.0
    sf = np.clip(np.diff(acc["sf"], axis=1), 0, None) * 1000.0 * SNOW_CM_PER_MM
    daily = np.stack([gust, tp, sf, tmax, tmin], axis=2)          # [M, DAYS, var, lat, lon]
    log.info("ECMWF ENS %s: %d członków, %d kroków, %.0f MB w %.0f s", run.strftime("%d.%m %H UTC"), M, len(jobs), mb,
             time.time() - t0)
    return {"daily": daily, "lats": lats, "lons": lons, "members": members, "mb": mb, "requests": len(jobs) * 2}


# ------------------------------------------------------------------ punkty: siatka nad Polską i węzły Delty
def land_points(lats: np.ndarray, lons: np.ndarray) -> pd.DataFrame:
    """Punkty siatki, które mają komórkę H3 r6 (Polska) w promieniu LAND_KM."""
    import h3
    from scipy.spatial import cKDTree
    cells = db.query_df("SELECT h3 FROM grid_cell")
    ll = np.array([h3.cell_to_latlng(h) for h in cells.h3])
    LA, LO = np.meshgrid(lats, lons, indexing="ij")
    k = np.cos(np.radians(52.0))
    tree = cKDTree(np.c_[ll[:, 0], ll[:, 1] * k])
    dist, _ = tree.query(np.c_[LA.ravel(), LO.ravel() * k])
    keep = dist * 111.2 <= LAND_KM
    jj, ii = np.unravel_index(np.flatnonzero(keep), LA.shape)
    return pd.DataFrame({"point_id": [f"ens:{j}_{i}" for j, i in zip(jj, ii)], "j": jj, "i": ii,
                         "lat": LA.ravel()[keep], "lon": LO.ravel()[keep]})


def bilinear(field: np.ndarray, lats: np.ndarray, lons: np.ndarray, plat: np.ndarray, plon: np.ndarray) -> np.ndarray:
    """Interpolacja dwuliniowa po dwóch ostatnich osiach (lat malejąco, lon rosnąco) w punktach (plat, plon)."""
    fy = (lats[0] - plat) / (lats[0] - lats[1])
    fx = (plon - lons[0]) / (lons[1] - lons[0])
    j0 = np.clip(np.floor(fy).astype(int), 0, len(lats) - 2)
    i0 = np.clip(np.floor(fx).astype(int), 0, len(lons) - 2)
    wy, wx = np.clip(fy - j0, 0, 1), np.clip(fx - i0, 0, 1)
    f = field
    return ((1 - wy) * (1 - wx) * f[..., j0, i0] + (1 - wy) * wx * f[..., j0, i0 + 1]
            + wy * (1 - wx) * f[..., j0 + 1, i0] + wy * wx * f[..., j0 + 1, i0 + 1])


def to_rows(vals: np.ndarray, ids: list[str], d0: date, members: list[int]) -> pd.DataFrame:
    """vals [M, DAYS, var, P] → wiersze hazard_ensemble."""
    M, D, V, P = vals.shape
    m, d, p = np.meshgrid(np.arange(M), np.arange(D), np.arange(P), indexing="ij")
    df = pd.DataFrame({"node_id": np.asarray(ids)[p.ravel()],
                       "date": [d0 + timedelta(days=int(k)) for k in d.ravel()],
                       "member": np.asarray(members, np.int16)[m.ravel()]})
    for k, v in enumerate(OUT):
        df[v] = np.round(vals[:, :, k, :].ravel().astype(float), 2)
    return df


def gust_ratio(ens_nodes: np.ndarray, det: pd.DataFrame, ids: list[str], d0: date) -> float:
    """Korekta próbkowania porywów (8 godzinnych maksimów/dobę): mediana(prognoza det.) / mediana(mediana zespołu)
    w parach węzeł × doba, gdzie obie > 20 km/h; przycięta do GUST_RATIO."""
    if det.empty:
        return 1.0
    med = np.nanmedian(ens_nodes[:, :, 0, :], axis=0)              # [DAYS, P]
    pos = {n: k for k, n in enumerate(ids)}
    a, b = [], []
    for r in det.itertuples():
        k, p = (r.date - d0).days, pos.get(str(r.node_id))
        if p is None or not 0 <= k < DAYS or r.gust_max is None:
            continue
        e = med[k, p]
        if np.isfinite(e) and e > 20 and r.gust_max > 20:
            a.append(r.gust_max)
            b.append(e)
    if len(a) < 30:
        return 1.0
    return float(np.clip(np.median(a) / np.median(b), *GUST_RATIO))


# ------------------------------------------------------------------ zapis
def update(d0: date | None = None) -> dict:
    db.execute(DDL)
    d0 = d0 or datetime.now(WAW).date()
    with httpx.Client(headers=HTTP_HEADERS, timeout=180, follow_redirects=True) as client:
        run = latest_run(client)
        res = fetch(run, d0, client)
    daily, lats, lons, members = res["daily"], res["lats"], res["lons"], res["members"]
    # doby, których bieg nie obejmuje w całości (np. dzień 0 z biegu 12 UTC wczoraj → pełny; brak → NaN)
    pts = land_points(lats, lons)
    nodes = db.query_df("SELECT id, lat, lon FROM power_node ORDER BY id")
    node_ids = [str(x) for x in nodes.id]
    v_nodes = bilinear(daily, lats, lons, nodes.lat.to_numpy(), nodes.lon.to_numpy())     # [M, D, V, N]
    v_grid = daily[..., pts.j.to_numpy(), pts.i.to_numpy()]                                 # [M, D, V, P]
    det = db.query_df("SELECT node_id, date, gust_max FROM hazard_forecast WHERE date BETWEEN %s AND %s",
                      (d0, d0 + timedelta(days=DAYS - 1)))
    ratio = gust_ratio(v_nodes, det, node_ids, d0)
    v_nodes[:, :, 0] *= ratio
    v_grid[:, :, 0] *= ratio
    df = pd.concat([to_rows(v_nodes, node_ids, d0, members), to_rows(v_grid, list(pts.point_id), d0, members)])
    df = df.dropna(subset=["gust_max", "tmax", "tmin"], how="all")
    db.execute("TRUNCATE hazard_ensemble")
    db.copy_df(df[["node_id", "date", "member", "gust_max", "precip", "snow", "tmax", "tmin"]], "hazard_ensemble")
    db.execute("TRUNCATE ens_grid")
    db.copy_df(pts[["point_id", "lat", "lon"]], "ens_grid")
    meta = {"id": 1, "model": "ecmwf_ifs025_opendata", "source": SOURCE, "run": run, "members": len(members),
            "nodes": len(node_ids), "points": len(pts), "gust_ratio": round(ratio, 3), "mbytes": round(res["mb"], 1),
            "requests": res["requests"], "fetched_at": datetime.now(timezone.utc)}
    db.upsert_df(pd.DataFrame([meta]), "hazard_ensemble_meta", key=["id"])
    out = DATA_DIR / "ens"
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / f"{run:%Y%m%d%H}.npz", daily=daily.astype(np.float16), lats=lats, lons=lons,
                        members=np.asarray(members), d0=str(d0), gust_ratio=ratio)
    log.info("ENS ECMWF: %d członków × (%d węzłów + %d punktów siatki), korekta porywów ×%.2f", len(members),
             len(node_ids), len(pts), ratio)
    return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in meta.items() if k != "fetched_at"}


def refresh() -> dict:
    """ECMWF Open Data; przy awarii — Open-Meteo Ensemble; przy kolejnej — silnik zostaje deterministyczny."""
    try:
        return update()
    except Exception as e:  # noqa: BLE001
        log.warning("ECMWF Open Data niedostępne (%s) — próba Open-Meteo Ensemble", e)
        from . import ensemble
        return ensemble.update()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(refresh())
