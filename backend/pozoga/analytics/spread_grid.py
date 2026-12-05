"""Rozprzestrzenianie pożaru na siatce 30 m z rzeźbą terenu i zmiennym paliwem — czas dojścia ognia.

Rozszerzenie modelu eliptycznego (`analytics/spread.py`) o to, czego elipsa nie widzi:
* paliwo z ESA WorldCover 10 m (las → FBP C-3 albo M-1 wg udziału sosny z BDL, trawy / krzewy → O-1b, uprawy i mokradła
  z obniżeniem, zabudowa / woda / odsłonięte → niepalne — rzeki, jeziora i zabudowa zatrzymują ogień);
* spadek terenu z NMT (kafle Mapterhorn, w Polsce NMT 1 m GUGiK, tu przeliczone do 30 m): pod górę ogień przyspiesza
  wg współczynnika FBP `SF = exp(3,533·(GS/100)^1,2)` (Forestry Canada 1992, ST-X-3; GS — spadek w %, ograniczony
  do 60%), z góry — bez przyspieszenia;
* kierunek: prędkość w kierunku φ od czoła z elipsy FBP (ten sam LB i stosunek czoło/tył co w modelu eliptycznym).

Czas dojścia liczony algorytmem Dijkstry na grafie komórek (16 sąsiadów; czas przejścia = połowa odległości przez
prędkość w każdej z dwóch komórek). To podejście „minimalnego czasu przejścia” (jak FARSITE / MTT w uproszczeniu).

To NADAL model poglądowy: stały wiatr (bez kanałowania w dolinach), brak działań gaśniczych, brak ognia
wierzchołkowego i przerzutów, paliwo z klasy pokrycia (a nie z mapy paliw), uprawy i trawy z typowym stopniem
przesuszenia. Służy do planowania (czas na ewakuację, bezpieczne miejsce SD), nie do przewidywania co do minuty.
"""
from __future__ import annotations

import io
import logging
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from ..config import DATA_DIR, HTTP_HEADERS
from .spread import head_ros, length_to_breadth

log = logging.getLogger(__name__)

RES_M = 30.0
MAX_HALF_M = 7500.0                     # do 15 × 15 km
DEM_URL = "https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"
DEM_Z = 12                              # ~6–7 m/piksel w Polsce przy kaflu 512 px — wystarcza dla siatki 30 m
DEM_CACHE = DATA_DIR / "derived" / "dem_tiles"
FUEL_REGIONS = DATA_DIR / "derived" / "fuel"
WC_DIR = DATA_DIR / "raw" / "worldcover"
SLOPE_MAX_PCT = 60.0

# klasy WorldCover → (typ paliwa FBP, mnożnik ROS); None = niepalne
WC_FUEL = {10: ("las", 1.0), 20: ("trawy", 0.8), 30: ("trawy", 1.0), 40: ("trawy", 0.5), 50: (None, 0.0),
           60: (None, 0.0), 70: (None, 0.0), 80: (None, 0.0), 90: ("trawy", 0.5), 95: (None, 0.0), 100: ("trawy", 0.3)}
WC_LABEL = {10: "las", 20: "krzewy", 30: "trawy", 40: "uprawy", 50: "zabudowa", 60: "odsłonięte", 70: "śnieg",
            80: "woda", 90: "mokradła", 95: "namorzyny", 100: "mchy"}


# ---------------------------------------------------------------------- funkcje czyste
def slope_factor(gs_pct: np.ndarray | float) -> np.ndarray:
    """Współczynnik spadku FBP (ST-X-3, r. 39) dla spadku w % (tylko pod górę; ograniczony do 60%)."""
    g = np.clip(np.asarray(gs_pct, np.float64), 0.0, SLOPE_MAX_PCT)
    return np.exp(3.533 * (g / 100.0) ** 1.2)


def direction_factor(phi: np.ndarray, lb: float) -> np.ndarray:
    """Prędkość w kierunku φ (od kierunku czoła) jako ułamek prędkości czoła — punkt na elipsie FBP z zapłonem w ognisku."""
    root = math.sqrt(max(lb * lb - 1.0, 0.0))
    hbr = (lb + root) / (lb - root) if lb > 1.0001 else 1.0
    back = 1.0 / hbr
    a = (1.0 + back) / 2.0
    b = a / lb
    c = a - back
    cphi, sphi = np.cos(phi), np.sin(phi)
    A = cphi ** 2 / a ** 2 + sphi ** 2 / b ** 2
    B = -2 * c * cphi / a ** 2
    C = c ** 2 / a ** 2 - 1
    return (-B + np.sqrt(np.maximum(B * B - 4 * A * C, 0.0))) / (2 * A)


OFFSETS = [(dy, dx) for dy in range(-2, 3) for dx in range(-2, 3)
           if (dy, dx) != (0, 0) and math.gcd(abs(dy), abs(dx)) == 1]          # 16 kierunków


def arrival_minutes(ros_head: np.ndarray, elev: np.ndarray | None, res_m: float, wind_from_deg: float, lb: float,
                    ignition: list[tuple[int, int]], limit_min: float = 720.0) -> np.ndarray:
    """Czas dojścia ognia [min] w każdej komórce. `ros_head` — prędkość czoła w komórce [m/min] (0 = niepalne),
    `elev` — wysokość [m] (None = płasko), siatka północ-u-góry: wiersz 0 = północ, kolumna 0 = zachód."""
    ny, nx = ros_head.shape
    heading = math.radians((wind_from_deg + 180.0) % 360.0)        # kierunek, w którym idzie czoło
    idx = np.arange(ny * nx).reshape(ny, nx)
    rows, cols, data = [], [], []
    for dy, dx in OFFSETS:
        ys0, ys1 = max(0, -dy), min(ny, ny - dy)
        xs0, xs1 = max(0, -dx), min(nx, nx - dx)
        a = idx[ys0:ys1, xs0:xs1]
        b = idx[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx]
        ra = ros_head[ys0:ys1, xs0:xs1]
        rb = ros_head[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx]
        dist = res_m * math.hypot(dy, dx)
        bearing = math.atan2(dx, -dy)                     # 0 = północ (wiersz w górę), zgodnie ze wskazówkami zegara
        f = float(direction_factor(np.array([bearing - heading]), lb)[0])
        if elev is not None:
            ea = elev[ys0:ys1, xs0:xs1]
            eb = elev[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx]
            sf = slope_factor(np.maximum(eb - ea, 0.0) / dist * 100.0)
        else:
            sf = 1.0
        ok = (ra > 0) & (rb > 0)
        with np.errstate(divide="ignore"):
            t = (dist / 2) / (ra * f * sf) + (dist / 2) / (rb * f * sf)
        rows.append(a[ok]); cols.append(b[ok]); data.append(np.asarray(t)[ok] if np.ndim(t) else np.full(ok.sum(), t))
    m = csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(ny * nx, ny * nx))
    src = [int(idx[y, x]) for y, x in ignition if 0 <= y < ny and 0 <= x < nx]
    d = dijkstra(m, directed=True, indices=src, min_only=True, limit=limit_min)
    return d.reshape(ny, nx)


# ---------------------------------------------------------------------- dane: paliwo i NMT
class Grid:
    """Siatka lon/lat ~30 m wokół punktu (wiersz 0 = północ)."""

    def __init__(self, lat: float, lon: float, half_m: float, res_m: float = RES_M):
        self.lat0, self.lon0, self.res = lat, lon, res_m
        self.n = int(2 * math.ceil(half_m / res_m) + 1)
        self.dlat = res_m / 110_540.0
        self.dlon = res_m / (111_320.0 * math.cos(math.radians(lat)))
        self.c = self.n // 2
        self.west = lon - (self.c + 0.5) * self.dlon
        self.north = lat + (self.c + 0.5) * self.dlat

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (self.west, self.north - self.n * self.dlat, self.west + self.n * self.dlon, self.north)

    def centers(self) -> tuple[np.ndarray, np.ndarray]:
        j = np.arange(self.n)
        lon = self.west + (j + 0.5) * self.dlon
        lat = self.north - (j + 0.5) * self.dlat
        return np.meshgrid(lon, lat)

    def rc(self, lon: float, lat: float) -> tuple[int, int]:
        return int((self.north - lat) / self.dlat), int((lon - self.west) / self.dlon)

    def transform(self):
        from rasterio.transform import from_origin
        return from_origin(self.west, self.north, self.dlon, self.dlat)


def fuel_classes(grid: Grid) -> np.ndarray | None:
    """Klasy WorldCover na siatce (moda z 10 m). Najpierw wycinki regionalne (demo / CI), potem kafle WorldCover."""
    x0, y0, x1, y1 = grid.bbox
    for p in sorted(FUEL_REGIONS.glob("*.npz")) if FUEL_REGIONS.exists() else []:
        z = np.load(p)
        bx0, by0, bx1, by1 = z["bbox"]
        if bx0 <= x0 and by0 <= y0 and bx1 >= x1 and by1 >= y1:
            lon, lat = grid.centers()
            r = ((by1 - lat) / z["dlat"]).astype(int).clip(0, z["cls"].shape[0] - 1)
            c = ((lon - bx0) / z["dlon"]).astype(int).clip(0, z["cls"].shape[1] - 1)
            return z["cls"][r, c]
    tifs = sorted(WC_DIR.glob("*.tif")) if WC_DIR.exists() else []
    if not tifs:
        return None
    import rasterio
    from rasterio.warp import Resampling, reproject
    dst = np.zeros((grid.n, grid.n), np.uint8)
    for t in tifs:
        with rasterio.open(t) as src:
            b = src.bounds
            if b.right < x0 or b.left > x1 or b.top < y0 or b.bottom > y1:
                continue
            reproject(rasterio.band(src, 1), dst, dst_transform=grid.transform(), dst_crs="EPSG:4326",
                      resampling=Resampling.mode, src_nodata=0, dst_nodata=0, init_dest_nodata=False)
    return dst if dst.any() else None


def _dem_tile(z: int, x: int, y: int) -> np.ndarray | None:
    p = DEM_CACHE / str(z) / str(x) / f"{y}.webp"
    if not p.exists():
        import httpx
        try:
            r = httpx.get(DEM_URL.format(z=z, x=x, y=y), headers=HTTP_HEADERS, timeout=30)
        except httpx.HTTPError as e:
            log.warning("NMT %s/%s/%s: %s", z, x, y, e)
            return None
        if r.status_code != 200:
            return None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(r.content)
    from PIL import Image
    a = np.asarray(Image.open(io.BytesIO(p.read_bytes())).convert("RGB"), np.float64)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768


def elevation_points(lon: np.ndarray, lat: np.ndarray, z: int = DEM_Z) -> np.ndarray:
    """Wysokość [m] w punktach (dwuliniowo z kafli terrarium Mapterhorn; NaN, gdy kafla brak)."""
    lon, lat = np.asarray(lon, np.float64), np.asarray(lat, np.float64)
    n = 2 ** z
    X = (lon + 180) / 360 * n
    Y = (1 - np.arcsinh(np.tan(np.radians(lat))) / math.pi) / 2 * n
    out = np.full(lon.shape, np.nan)
    if not lon.size:
        return out
    TX, TY = X.astype(int), Y.astype(int)
    for tx, ty in set(zip(TX.ravel().tolist(), TY.ravel().tolist())):
        m = (TX == tx) & (TY == ty)
        t = _dem_tile(z, tx, ty)
        if t is None:
            continue
        s = t.shape[0]
        px = np.clip((X[m] - tx) * s - 0.5, 0, s - 1.001)
        py = np.clip((Y[m] - ty) * s - 0.5, 0, s - 1.001)
        ix, iy = px.astype(int), py.astype(int)
        fx, fy = px - ix, py - iy
        out[m] = (t[iy, ix] * (1 - fx) * (1 - fy) + t[iy, ix + 1] * fx * (1 - fy)
                  + t[iy + 1, ix] * (1 - fx) * fy + t[iy + 1, ix + 1] * fx * fy)
    return out


def elevation(grid: Grid, z: int = DEM_Z) -> np.ndarray | None:
    """Wysokość [m] w środkach komórek siatki."""
    lon, lat = grid.centers()
    out = elevation_points(lon, lat, z)
    if np.isnan(out).all():
        return None
    if np.isnan(out).any():
        out[np.isnan(out)] = np.nanmean(out)
    return out


# ---------------------------------------------------------------------- model dla zdarzenia
class Result:
    def __init__(self, grid: Grid, minutes: np.ndarray, cls: np.ndarray | None, elev: np.ndarray | None, meta: dict):
        self.grid, self.minutes, self.cls, self.elev, self.meta = grid, minutes, cls, elev, meta

    def at(self, lon: float, lat: float, radius_m: float = 0.0) -> float:
        """Czas dojścia ognia [min] w punkcie (najmniejszy w promieniu) — inf, gdy poza zasięgiem modelu."""
        r, c = self.grid.rc(lon, lat)
        k = int(radius_m // self.grid.res)
        if r + k < 0 or c + k < 0 or r - k >= self.grid.n or c - k >= self.grid.n:
            return math.inf
        win = self.minutes[max(0, r - k):r + k + 1, max(0, c - k):c + k + 1]
        return float(win.min()) if win.size else math.inf

    def isochrone(self, hours: float, simplify_m: float = 20.0) -> dict | None:
        import shapely
        from rasterio.features import shapes
        from shapely.geometry import mapping, shape
        mask = (self.minutes <= hours * 60).astype(np.uint8)
        if not mask.any():
            return None
        polys = [shape(g) for g, v in shapes(mask, mask=mask.astype(bool), transform=self.grid.transform()) if v == 1]
        u = shapely.union_all(polys).simplify(simplify_m / 111_000.0)
        return mapping(u)

    def feature(self, hours: float) -> dict | None:
        g = self.isochrone(hours)
        if g is None:
            return None
        burned = self.minutes <= hours * 60
        area_ha = float(burned.sum()) * self.grid.res ** 2 / 10_000
        r0, c0 = self.grid.c, self.grid.c
        ys, xs = np.nonzero(burned)
        d = np.hypot((ys - r0) * self.grid.res, (xs - c0) * self.grid.res)
        props = {"hours": hours, "model": "siatka", "area_ha": round(area_ha, 1), "head_m": round(float(d.max()) if len(d) else 0),
                 "ros_m_min": self.meta.get("ros_head"), "fuel": self.meta.get("fuel"), "lb": self.meta.get("lb"),
                 "fuels": self.fuel_mix(burned), "slope_max_pct": self.slope_max(burned)}
        return {"type": "Feature", "geometry": g, "properties": props}

    def fuel_mix(self, mask: np.ndarray) -> dict:
        if self.cls is None or not mask.any():
            return {}
        v, n = np.unique(self.cls[mask], return_counts=True)
        tot = n.sum()
        return {WC_LABEL.get(int(k), str(k)): round(float(c) / float(tot), 2) for k, c in zip(v, n) if c / tot >= 0.05}

    def slope_max(self, mask: np.ndarray) -> float | None:
        if self.elev is None or not mask.any():
            return None
        gy, gx = np.gradient(self.elev, self.grid.res)
        s = np.hypot(gx, gy)[mask]
        return round(float(np.percentile(s, 95)) * 100, 1)


def _forest_type(lat: float, lon: float) -> str:
    """C-3 (sosna) albo M-1 (mieszane) wg udziału sosny z BDL w komórce siatki; bez danych — mieszane."""
    try:
        import h3

        from .. import db
        from ..config import H3_GRID
        r = db.query_rows("SELECT bdl_pine, bdl_n FROM grid_cell WHERE h3 = %s", (h3.latlng_to_cell(lat, lon, H3_GRID),))
        if r and r[0]["bdl_n"] and r[0]["bdl_pine"] is not None:
            return "las" if r[0]["bdl_pine"] >= 0.5 else "mieszane"
    except Exception:       # noqa: BLE001
        pass
    return "mieszane"


@lru_cache(maxsize=16)
def _run(lat: float, lon: float, isi: float, wind_kmh: float, wind_from: float, landcover: str | None,
         hours_max: float, forest: str | None) -> Result | None:
    lb = length_to_breadth(wind_kmh)
    ros_fast = max(head_ros(isi, "trawy"), head_ros(isi, "las"), head_ros(isi, "mieszane"))
    half = min(MAX_HALF_M, max(1500.0, ros_fast * 60 * hours_max * 1.15))
    grid = Grid(lat, lon, half)
    cls = fuel_classes(grid)
    elev = elevation(grid)
    if cls is None:
        return None
    ftype = forest or _forest_type(lat, lon)
    ros = np.zeros(cls.shape)
    for k, (fu, mult) in WC_FUEL.items():
        if fu:
            ros[cls == k] = head_ros(isi, ftype if fu == "las" else fu) * mult
    # punkt zapłonu: komórka zdarzenia; jeśli niepalna (np. droga przez las w klasie „zabudowa”) — najbliższa palna
    c = grid.c
    ign = [(c, c)]
    if ros[c, c] <= 0:
        ys, xs = np.nonzero(ros > 0)
        if not len(ys):
            return None
        k = int(np.argmin((ys - c) ** 2 + (xs - c) ** 2))
        ign = [(int(ys[k]), int(xs[k]))]
    minutes = arrival_minutes(ros, elev, grid.res, wind_from, lb, ign, limit_min=hours_max * 60 * 1.5)
    meta = {"ros_head": round(float(head_ros(isi, ftype)), 2), "fuel": ftype, "lb": round(lb, 2),
            "dem": elev is not None, "res_m": grid.res, "extent_km": round(grid.n * grid.res / 1000, 1)}
    return Result(grid, minutes, cls, elev, meta)


def run(lat: float, lon: float, cond: dict, hours_max: float = 6.0) -> Result | None:
    """Model dla zdarzenia; None, gdy brak danych o paliwie (wtedy zostaje elipsa)."""
    try:
        return _run(round(lat, 5), round(lon, 5), round(float(cond["isi"]), 1), round(float(cond["wind_kmh"]), 1),
                    round(float(cond["wind_from"])), cond.get("landcover"), hours_max, cond.get("forest_type"))
    except Exception as e:      # noqa: BLE001 — model rozszerzony nie może zablokować obrazu taktycznego
        log.warning("spread_grid: %s", e)
        return None


def export_fuel_region(name: str, bbox: tuple[float, float, float, float], res_m: float = RES_M) -> Path:
    """Wycinek klas WorldCover (30 m) dla obszaru — do gałęzi demo-ref (CI nie ma kafli WorldCover)."""
    x0, y0, x1, y1 = bbox
    lat = (y0 + y1) / 2
    half = max((x1 - x0) * 111_320 * math.cos(math.radians(lat)), (y1 - y0) * 110_540) / 2
    g = Grid(lat, (x0 + x1) / 2, half, res_m)
    cls = fuel_classes(g)
    FUEL_REGIONS.mkdir(parents=True, exist_ok=True)
    p = FUEL_REGIONS / f"{name}.npz"
    np.savez_compressed(p, cls=cls, bbox=np.array(g.bbox), dlat=g.dlat, dlon=g.dlon)
    return p
