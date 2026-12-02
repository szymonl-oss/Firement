"""Czasy dojazdu i pokrycie siłami: graf drogowy OSM (H3 r8) + Dijkstra.

* Graf: komórki r8 jako węzły, krawędzie z `road_r8_edges.parquet` (minuty przejazdu wozu bojowego).
* Remizy (PSP z OSM, OSP z OSM, jednostki z rejestru) przypinane do najbliższej komórki grafu.
* Dla każdej komórki analitycznej r6: czas dojazdu = mediana czasów do jej komórek r8 dostępnych z drogi
  (typowy punkt komórki, nie najkorzystniejszy).
* Wyniki: `grid_cell.t_psp` / `t_osp` (najbliższa PSP / OSP) oraz tabela `station_reach` —
  dla każdej remizy PSP czasy do komórek r6 w zasięgu 90 min (podstawa rekomendacji „przesuń siły”).

Ograniczenia: prędkości wg klasy drogi, bez korków, pory dnia i czasu wyjazdu (alarmowanie OSP ~5–10 min,
PSP ~1–2 min — doliczane osobno w `TURNOUT`).
"""
from __future__ import annotations

import logging

import h3
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

from .. import db
from ..config import DATA_DIR, H3_GRID
from ..ingest.osm_ops import EDGES_PATH, R_GRAPH

log = logging.getLogger(__name__)
LIMIT_MIN = 90.0  # zasięg odwodów (engine.RESERVE_MIN)
TURNOUT = {"PSP": 2.0, "OSP": 7.0}  # typowy czas od zadysponowania do wyjazdu [min]

DDL = """
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS t_psp real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS t_osp real;
ALTER TABLE grid_cell ADD COLUMN IF NOT EXISTS n_psp_20 int;
CREATE TABLE IF NOT EXISTS station_reach (station_id bigint, h3 text, minutes real, PRIMARY KEY (station_id, h3));
CREATE INDEX IF NOT EXISTS station_reach_h3 ON station_reach (h3);
"""


class Graph:
    def __init__(self, edges: pd.DataFrame | None = None):
        e = edges if edges is not None else pd.read_parquet(EDGES_PATH)
        cells = pd.Index(pd.unique(np.concatenate([e.a.to_numpy(), e.b.to_numpy()])))
        self.cells = cells
        self.idx = {c: i for i, c in enumerate(cells)}
        n = len(cells)
        self.m = csr_matrix((e.minutes.to_numpy(float), (cells.get_indexer(e.a), cells.get_indexer(e.b))), shape=(n, n))
        parent = np.array([h3.cell_to_parent(c, H3_GRID) for c in cells])
        self.r6_codes, self.r6 = pd.factorize(parent)

    def snap(self, lat: float, lon: float, max_k: int = 4) -> int | None:
        """Najbliższa komórka grafu (pierścienie H3 do ~4 km)."""
        c = h3.latlng_to_cell(lat, lon, R_GRAPH)
        for k in range(max_k + 1):
            ring = [x for x in (h3.grid_ring(c, k) if k else [c]) if x in self.idx]
            if ring:
                return self.idx[ring[0]]
        return None

    def r6_median(self, dist: np.ndarray) -> pd.Series:
        """Mediana czasów po komórkach r8 w każdej komórce r6 (tylko osiągalne)."""
        ok = np.isfinite(dist)
        s = pd.Series(dist[ok]).groupby(self.r6_codes[ok]).median()
        return pd.Series(s.to_numpy(), index=self.r6[s.index])


def _stations(g: Graph) -> pd.DataFrame:
    st = db.query_df("SELECT id, kind, name, ST_Y(geom) lat, ST_X(geom) lon FROM fire_station WHERE kind IN ('PSP', 'OSP')")
    st["node"] = [g.snap(a, b) for a, b in zip(st.lat, st.lon)]
    return st.dropna(subset=["node"]).astype({"node": int})


def nearest(g: Graph, nodes: np.ndarray) -> np.ndarray:
    return dijkstra(g.m, directed=True, indices=np.unique(nodes), min_only=True, limit=120.0)


def compute() -> dict:
    db.execute(DDL)
    g = Graph()
    st = _stations(g)
    log.info("graf: %d węzłów, %d krawędzi; remizy przypięte: %d", g.m.shape[0], g.m.nnz, len(st))
    out = {}
    for kind in ("PSP", "OSP"):
        d = nearest(g, st.loc[st.kind == kind, "node"].to_numpy())
        out[kind] = g.r6_median(d) + TURNOUT[kind]
    cov = pd.DataFrame({"t_psp": out["PSP"], "t_osp": out["OSP"]})

    # zasięg każdej PSP (do LIMIT_MIN), w paczkach
    psp = st[st.kind == "PSP"].drop_duplicates("id")
    reach = []
    for i in range(0, len(psp), 64):
        chunk = psp.iloc[i:i + 64]
        D = dijkstra(g.m, directed=True, indices=chunk.node.to_numpy(), limit=LIMIT_MIN)
        for sid, row in zip(chunk.id, D):
            m = g.r6_median(row) + TURNOUT["PSP"]
            m = m[m <= LIMIT_MIN]
            reach.append(pd.DataFrame({"station_id": sid, "h3": m.index, "minutes": m.to_numpy().round(1)}))
    reach = pd.concat(reach, ignore_index=True)
    cov["n_psp_20"] = reach[reach.minutes <= 20].groupby("h3").size()
    cov = cov.reindex(db.query_df("SELECT h3 FROM grid_cell").h3)
    db.execute("""UPDATE grid_cell g SET t_psp = v.a, t_osp = v.b, n_psp_20 = v.n
                  FROM unnest(%s::text[], %s::real[], %s::real[], %s::int[]) v(h3, a, b, n) WHERE g.h3 = v.h3""",
               (cov.index.tolist(), [None if pd.isna(x) else float(x) for x in cov.t_psp],
                [None if pd.isna(x) else float(x) for x in cov.t_osp], cov.n_psp_20.fillna(0).astype(int).tolist()))
    db.execute("TRUNCATE station_reach")
    db.copy_df(reach, "station_reach")
    res = {"cells": int(cov.t_psp.notna().sum()), "psp_median_min": round(float(cov.t_psp.median()), 1),
           "osp_median_min": round(float(cov.t_osp.median()), 1),
           "cells_psp_over_20": int((cov.t_psp > 20).sum()), "reach_rows": len(reach)}
    log.info("pokrycie: %s", res)
    return res


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(compute())
