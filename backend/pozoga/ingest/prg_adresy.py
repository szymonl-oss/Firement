"""Państwowy Rejestr Granic — punkty adresowe całej Polski (GUGiK, dane otwarte) → lokalne geokodowanie rejestrów.

Pobranie: `opendata.geoportal.gov.pl/prg/adresy/PunktyAdresowe/POLSKA.zip` (~565 MB, shapefile w EPSG:2180,
~8,6 mln punktów). Czytamy wprost z ZIP-a (GDAL /vsizip, bez rozpakowania) tylko potrzebne pola i zapisujemy
`DATA_DIR/derived/prg_adresy.parquet`: gmina (TERYT 7 cyfr), miejscowość, ulica, numer porządkowy, kod pocztowy, x, y.

Dopasowanie (`match`): klucz = TERYT gminy (albo powiatu / województwa, gdy rejestr podaje tylko tyle) +
miejscowość + ulica + numer, po normalizacji (małe litery, bez polskich znaków, bez „ul.”, „al.”, bez spacji
w numerze). Bez ulicy (wieś) klucz to miejscowość + numer. Trafienie tylko do NUMERU — położenie przybliżone (ulica,
miejscowość) nie jest „trafieniem”, decyduje o tym dalej `rejestry` (jawna dokładność).
"""
from __future__ import annotations

import logging
import re
import time
import unicodedata
from pathlib import Path

import httpx
import pandas as pd

from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
URL = "https://opendata.geoportal.gov.pl/prg/adresy/PunktyAdresowe/POLSKA.zip"
ZIP = DATA_DIR / "raw" / "prg" / "adresy" / "POLSKA.zip"
OUT = DATA_DIR / "derived" / "prg_adresy.parquet"
LAYER = "PRG_PunktyAdresowe_POLSKA"


def norm(s) -> str:
    if s is None or (isinstance(s, float) and s != s):
        return ""
    s = unicodedata.normalize("NFD", str(s).lower().replace("ł", "l"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"^(ul|al|pl|os|ulica|aleja|plac|osiedle)\.?\s+", "", s.strip())
    s = re.sub(r"[\"'„”.,]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_num(s) -> str:
    if s is None or (isinstance(s, float) and s != s):
        return ""
    s = str(s).lower().replace(" ", "")
    return re.split(r"[/,;]|lok", s)[0]


def download(force: bool = False) -> Path:
    if ZIP.exists() and not force:
        return ZIP
    ZIP.parent.mkdir(parents=True, exist_ok=True)
    tmp = ZIP.with_suffix(".part")
    with httpx.stream("GET", URL, headers=HTTP_HEADERS, timeout=600, follow_redirects=True) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    tmp.rename(ZIP)
    return ZIP


def build(force: bool = False) -> Path:
    """ZIP → parquet z kluczami dopasowania (raz na wydanie PRG)."""
    import pyogrio
    if OUT.exists() and not force:
        return OUT
    src = f"/vsizip/{download()}/{LAYER}.shp"
    t0 = time.time()
    df = pyogrio.read_dataframe(src, columns=["NUMER_PORZ", "KOD_POCZT", "NAZWA_ULC", "TERYT_GMI", "NAZWA_MSC"],
                                encoding="UTF-8", use_arrow=True)
    log.info("PRG: %d punktów adresowych (%.0f s)", len(df), time.time() - t0)
    out = pd.DataFrame({
        "gmi": df.TERYT_GMI.astype(str).str[:7],
        "msc": df.NAZWA_MSC.map(norm).astype("category"),
        "ulc": df.NAZWA_ULC.map(norm).astype("category"),
        "num": df.NUMER_PORZ.map(norm_num),
        "kod": df.KOD_POCZT.astype(str),
        "x": df.geometry.x.astype("float64"), "y": df.geometry.y.astype("float64"),
    })
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(OUT, index=False)
    log.info("PRG → %s (%.0f MB)", OUT, OUT.stat().st_size / 1e6)
    return OUT


_cache: pd.DataFrame | None = None


def table() -> pd.DataFrame:
    global _cache
    if _cache is None:
        _cache = pd.read_parquet(build())
        _cache["msc"] = _cache.msc.astype(str)
        _cache["ulc"] = _cache.ulc.astype(str)
    return _cache


def match(df: pd.DataFrame) -> pd.DataFrame:
    """df: city, street, num, teryt (prefiks TERYT: województwo, powiat albo gmina). Zwraca df z kolumnami x, y
    (EPSG:2180) i `prg` = True dla trafienia do numeru w PRG (jednoznacznego w obrębie prefiksu TERYT)."""
    t = table()
    q = pd.DataFrame({"msc": df.city.map(norm), "ulc": df.street.map(norm), "num": df.num.map(norm_num),
                      "pre": df.teryt.fillna("").astype(str)}, index=df.index)
    # wieś bez ulic: w PRG ulica pusta, a rejestr bywa wpisuje nazwę miejscowości jako ulicę
    q.loc[q.ulc == q.msc, "ulc"] = ""
    key = ["msc", "ulc", "num"]
    cand = t.merge(q[key].drop_duplicates(), on=key, how="inner")
    res = q.reset_index().merge(cand, on=key, how="left")
    import numpy as np
    ok = res.x.notna().to_numpy() & np.array([isinstance(g, str) and g.startswith(p) for g, p in zip(res.gmi, res.pre)], dtype=bool)
    res = res[ok]
    # adres musi być jednoznaczny w obszarze wpisu (dwie „Dąbrówki 36” w jednej gminie → brak trafienia)
    n = res.groupby("index").size()
    uniq = res[res["index"].isin(n[n == 1].index)].set_index("index")
    out = df.copy()
    out["x"], out["y"] = uniq.x.reindex(df.index), uniq.y.reindex(df.index)
    out["prg"] = out.x.notna()
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(build(force=True))
