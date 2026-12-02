"""Struktura drzewostanów z Banku Danych o Lasach (BDL, Lasy Państwowe).

BDL nie udostępnia publicznie pobierania warstw wektorowych ani kategorii zagrożenia pożarowego
nadleśnictw, ale jego usługa WMS odpowiada na GetFeatureInfo atrybutami wydzielenia: gatunek
panujący, wiek, typ siedliskowy lasu. Próbkujemy więc kilka punktów leżących w zadrzewieniach
(wg WorldCover) w każdej komórce H3 r6 i agregujemy:

  bdl_pine     — udział punktów z sosną jako gatunkiem panującym (SO*)
  bdl_conif    — udział gatunków iglastych
  bdl_young    — udział młodych drzewostanów iglastych (≤ 40 lat; najbardziej palne)
  bdl_dry_site — udział siedlisk borowych suchych i świeżych (Bs, Bśw, BMśw)
  bdl_age      — średni wiek drzewostanu
  bdl_n        — liczba trafień (punkty w wydzieleniach)

Zapytania są wolne (kilka na sekundę, 4 równoległe), a wyniki zapisujemy przyrostowo w
forest_stand_sample, więc przerwany przebieg można wznowić.
"""
from __future__ import annotations

import asyncio
import logging
import re

import h3
import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS
from .landcover import sample_points

log = logging.getLogger(__name__)
WMS = "https://mapserver.bdl.lasy.gov.pl/ArcGIS/services/WMS_BDL/mapserver/WMSServer"
POINTS_PER_CELL = 4
CONCURRENCY = 4
CONIFERS = ("SO", "ŚW", "SW", "MD", "JD", "DG")
DRY_SITES = {"BS", "BŚW", "BSW", "BMŚW", "BMSW"}

DDL = """
CREATE TABLE IF NOT EXISTS forest_stand_sample (
  h3 text NOT NULL, k int NOT NULL, lat double precision, lon double precision,
  hit boolean, species text, age int, site_type text, area_type text, prot text, owner text,
  PRIMARY KEY (h3, k)
);
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_pine real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_conif real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_young real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_dry_site real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_age real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS bdl_n int;
"""
FIELD = re.compile(r'(\w+)="([^"]*)"')


def candidate_points(min_forest: float = 0.1) -> pd.DataFrame:
    """Do POINTS_PER_CELL losowych środków komórek r8 w zadrzewieniach dla każdej leśnej komórki r6."""
    done = {r["h3"] for r in db.query_rows("SELECT DISTINCT h3 FROM forest_stand_sample")}
    cells = [r["h3"] for r in db.query_rows("SELECT h3 FROM grid_cell WHERE lc_forest >= %s", (min_forest,))
             if r["h3"] not in done]
    rows = []
    for c in cells:
        for ch in h3.cell_to_children(c, 8):
            lat, lon = h3.cell_to_latlng(ch)
            rows.append((c, ch, lat, lon))
    pts = pd.DataFrame(rows, columns=["h3", "id", "lat", "lon"])
    if pts.empty:
        return pts
    lc = sample_points(pts[["id", "lat", "lon"]], half_window=0)
    pts = pts.merge(lc[["id", "lc_forest"]], on="id")
    pts = pts[pts.lc_forest >= 1.0]
    pts = pts.sample(frac=1, random_state=7).groupby("h3").head(POINTS_PER_CELL)
    pts["k"] = pts.groupby("h3").cumcount()
    return pts[["h3", "k", "lat", "lon"]]


def parse(xml: str) -> dict | None:
    m = re.search(r"<FIELDS ([^>]*)>", xml)
    if not m:
        return None
    f = {k: v.strip() for k, v in FIELD.findall(m.group(1))}
    age = f.get("species_age", "")
    return {"species": f.get("species_cd_d") or None, "age": int(age) if age.isdigit() else None,
            "site_type": f.get("site_type_cd") or None, "area_type": f.get("area_type_cd") or None,
            "prot": f.get("prot_category_cd") or None, "owner": "LP" if "subarea_id" in f else None}


async def _query(client: httpx.AsyncClient, sem: asyncio.Semaphore, lat: float, lon: float) -> dict | None:
    d = 0.0005
    params = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetFeatureInfo", "LAYERS": "1,0", "QUERY_LAYERS": "1,0",
              "CRS": "EPSG:4326", "BBOX": f"{lat - d},{lon - d},{lat + d},{lon + d}", "WIDTH": 11, "HEIGHT": 11,
              "I": 5, "J": 5, "INFO_FORMAT": "text/xml", "STYLES": "", "FORMAT": "image/png", "FEATURE_COUNT": 1}
    async with sem:
        for attempt in range(4):
            try:
                r = await client.get(WMS, params=params)
                if r.status_code == 200:
                    return parse(r.text)
            except httpx.HTTPError:
                pass
            await asyncio.sleep(2 ** attempt)
    return None


async def _run(pts: pd.DataFrame, batch: int = 400) -> None:
    sem = asyncio.Semaphore(CONCURRENCY)
    async with httpx.AsyncClient(headers={**HTTP_HEADERS, "User-Agent": "Mozilla/5.0 " + HTTP_HEADERS["User-Agent"]},
                                 timeout=30) as client:
        for start in range(0, len(pts), batch):
            chunk = pts.iloc[start:start + batch]
            res = await asyncio.gather(*[_query(client, sem, r.lat, r.lon) for r in chunk.itertuples()])
            out = chunk.copy()
            out["hit"] = [r is not None for r in res]
            for col in ("species", "age", "site_type", "area_type", "prot", "owner"):
                out[col] = [(r or {}).get(col) for r in res]
            db.upsert_df(out, "forest_stand_sample", ["h3", "k"])
            log.info("BDL: %d/%d punktów, trafienia %.0f%%", start + len(chunk), len(pts), 100 * out.hit.mean())


def aggregate() -> int:
    df = db.query_df("SELECT h3, species, age, site_type FROM forest_stand_sample WHERE hit AND species IS NOT NULL")
    if df.empty:
        return 0
    sp = df.species.str.upper().str.strip()
    df["pine"] = sp.str.startswith("SO")
    df["conif"] = sp.str.startswith(CONIFERS)
    df["young"] = df.conif & (df.age.fillna(999) <= 40)
    df["dry"] = df.site_type.fillna("").str.upper().str.strip().isin(DRY_SITES)
    agg = df.groupby("h3").agg(bdl_pine=("pine", "mean"), bdl_conif=("conif", "mean"), bdl_young=("young", "mean"),
                               bdl_dry_site=("dry", "mean"), bdl_age=("age", "mean"), bdl_n=("pine", "size")).reset_index()
    db.update_df(agg, "grid_cell", "h3", ["bdl_pine", "bdl_conif", "bdl_young", "bdl_dry_site", "bdl_age", "bdl_n"])
    db.log_job("bdl_stands", len(agg))
    return len(agg)


def update() -> int:
    db.execute(DDL)
    pts = candidate_points()
    log.info("BDL: %d punktów do odpytania w %d komórkach", len(pts), pts.h3.nunique() if len(pts) else 0)
    if len(pts):
        asyncio.run(_run(pts))
    return aggregate()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(update())
