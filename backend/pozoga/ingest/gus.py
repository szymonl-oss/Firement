"""Statystyki pożarów z GUS (Bank Danych Lokalnych) — punkt odniesienia dla wykryć satelitarnych.

Zmienne (poziom województw, dane roczne, źródło pierwotne: PSP / Lasy Państwowe):
  P2806  pożary lasów według przyczyn (2009+): liczba 151909, powierzchnia [ha] 151910
  P1987  pożary upraw rolnych, łąk, rżysk i nieużytków (2003+): liczba 10619 (ogółem),
         10620 (uprawy, łąki, rżyska), 10621 (nieużytki); powierzchnia 10622/10623/10624
"""
from __future__ import annotations

import logging
import time

import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
API = "https://bdl.stat.gov.pl/api/v1"

VARIABLES = {
    151909: ("forest", "count"),
    151910: ("forest", "area_ha"),
    151893: ("forest_cause_unknown", "count"),
    151907: ("forest_cause_arson", "count"),
    151903: ("forest_cause_adults", "count"),
    151901: ("forest_cause_lightning", "count"),
    10620: ("agri", "count"),
    10623: ("agri", "area_ha"),
    10621: ("wasteland", "count"),
    10624: ("wasteland", "area_ha"),
}

DDL = """
CREATE TABLE IF NOT EXISTS official_fire_stats (
  woj_id text NOT NULL,
  year int NOT NULL,
  category text NOT NULL,      -- forest | agri | wasteland | forest_cause_*
  count int,
  area_ha double precision,
  source text DEFAULT 'GUS BDL',
  PRIMARY KEY (woj_id, year, category)
);
"""


def fetch_variable(var_id: int) -> pd.DataFrame:
    rows = []
    with httpx.Client(headers=HTTP_HEADERS, timeout=60) as c:
        for attempt in range(5):
            r = c.get(f"{API}/data/by-variable/{var_id}",
                      params={"format": "json", "unit-level": 2, "page-size": 100, "lang": "pl"})
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        for unit in r.json()["results"]:
            woj = "woj:" + unit["id"][2:4]
            for v in unit["values"]:
                rows.append({"woj_id": woj, "year": int(v["year"]), "value": v["val"]})
    return pd.DataFrame(rows)


def update() -> int:
    db.execute(DDL)
    parts = []
    for var_id, (cat, measure) in VARIABLES.items():
        df = fetch_variable(var_id)
        df["category"], df["measure"] = cat, measure
        parts.append(df)
        time.sleep(0.5)
    df = pd.concat(parts)
    wide = df.pivot_table(index=["woj_id", "year", "category"], columns="measure", values="value", aggfunc="first").reset_index()
    for col in ("count", "area_ha"):
        if col not in wide:
            wide[col] = None
    known = {r["id"] for r in db.query_rows("SELECT id FROM admin_unit WHERE level='woj'")}
    wide = wide[wide.woj_id.isin(known)]
    db.upsert_df(wide[["woj_id", "year", "category", "count", "area_ha"]], "official_fire_stats", ["woj_id", "year", "category"])
    db.log_job("gus_stats", len(wide))
    log.info("GUS: %d wierszy", len(wide))
    return len(wide)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    update()
