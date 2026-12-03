"""Ludność w siatce H3 (Kontur Population, wydanie 2023-11-01, H3 r8 ≈ 0,74 km², licencja CC BY 4.0).

Kontur łączy GHSL, Meta HRSL i budynki z OSM; dla Polski daje ~41,1 mln, czyli więcej niż GUS (37,5 mln, 30.06.2024),
bo m.in. liczy mieszkania okresowo zamieszkane. Sumujemy r8 → r6 (siatka Pożogi) i skalujemy jednym czynnikiem do sumy
GUS, żeby „~N mieszkańców” w zadaniach nie zawyżało ekspozycji. To szacunek modelowy (rozkład wg zabudowy),
nie meldunki; ludność w strefie Q 1% = ludność komórki × udział budynków komórki w strefie (bld_q1 / buildings).
"""
from __future__ import annotations

import gzip
import logging
import shutil

import h3
import httpx
import pandas as pd
import pyogrio

from .. import db
from ..config import DATA_DIR, H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)

URL = "https://geodata-eu-central-1-kontur-public.s3.amazonaws.com/kontur_datasets/kontur_population_PL_20231101.gpkg.gz"
RAW = DATA_DIR / "raw" / "kontur" / "pl.gpkg"
GUS_TOTAL = 37_489_087          # GUS, ludność 30.06.2024


def load() -> int:
    if not RAW.exists():
        RAW.parent.mkdir(parents=True, exist_ok=True)
        gz = RAW.with_suffix(".gpkg.gz")
        with httpx.stream("GET", URL, headers=HTTP_HEADERS, timeout=300) as r, open(gz, "wb") as f:
            for b in r.iter_bytes():
                f.write(b)
        with gzip.open(gz) as src, open(RAW, "wb") as dst:
            shutil.copyfileobj(src, dst)
        gz.unlink()
    df = pyogrio.read_dataframe(RAW, read_geometry=False)
    df["h3"] = [h3.cell_to_parent(c, H3_GRID) for c in df.h3]
    agg = df.groupby("h3", as_index=False).population.sum()
    k = GUS_TOTAL / agg.population.sum()
    agg["population"] = (agg.population * k).round().astype(int)
    db.execute("ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS population integer")
    db.execute("UPDATE grid_cell SET population = 0")
    n = db.update_df(agg, "grid_cell", "h3", ["population"])
    tot = db.query_df("SELECT sum(population) p, count(*) FILTER (WHERE population > 0) n FROM grid_cell")
    log.info("Ludność: %s komórek r6 z danymi, suma w siatce %s (współczynnik %.3f)", int(tot.n[0]), int(tot.p[0]), k)
    db.log_job("population", n)
    return n


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    load()
