"""Testy prognozy zespołowej (P ≥ poziom), modelu skutków (dopasowanie kwantyli, reguła przyjęcia, poziomy regionu)
i zalewu z satelity (GFM: piksele → komórki / węzły, zamykanie dróg z obserwacji). Bez bazy danych."""
from __future__ import annotations

from datetime import date

import h3
import numpy as np
import pandas as pd
import pytest

from pozoga.delta import engine, flood, impact
from pozoga.ingest import ensemble, gfm


def _ens(gusts: list[float], node="n1", d=date(2026, 12, 3)) -> pd.DataFrame:
    return pd.DataFrame({"node_id": node, "date": d, "member": range(len(gusts)), "gust_max": gusts,
                         "precip": 0.0, "snow": 0.0, "tmax": 5.0, "tmin": -2.0})


def test_ens_probs_share_of_members(monkeypatch):
    monkeypatch.setattr(engine, "GUST", [55, 70, 90, 110])
    ep = engine.ens_probs(_ens([60] * 20 + [80] * 25 + [100] * 6))     # 51 członków
    P = ep[("n1", date(2026, 12, 3))]["gust_max"]
    assert P == pytest.approx([1.0, 31 / 51, 6 / 51, 0.0])
    assert engine.ens_probs(pd.DataFrame()) == {}
    assert "gust_max" not in engine.ens_probs(_ens([80] * 5))[("n1", date(2026, 12, 3))]   # za mało członków


def test_level_of_probability_rule(monkeypatch):
    monkeypatch.setattr(engine, "P_LEVEL", 0.4)
    th = [55, 70, 90, 110]
    det, fmt = "poryw {x:.0f} km/h", "poryw ≥ {t:.0f} km/h"
    lvl, why, p = engine.level_of("gust_max", 50, th, {"gust_max": [1.0, 0.65, 0.2, 0.0]}, det, fmt)
    assert (lvl, p) == (2, 0.65) and "P = 65%" in why and "ENS" in why
    lvl, why, p = engine.level_of("gust_max", 95, th, {"gust_max": [0.9, 0.25, 0.05, 0.0]}, det, fmt)
    assert lvl == 1 and "szansa 25%" in why          # szansa 10–40% → „niskie” z adnotacją, mimo 95 km/h w deterministycznej
    lvl, why, p = engine.level_of("gust_max", 95, th, {"gust_max": [0.2, 0.05, 0.0, 0.0]}, det, fmt)
    assert lvl == 0 and why is None
    lvl, why, p = engine.level_of("gust_max", 95, th, None, det, fmt)    # bez zespołu: próg na prognozie deterministycznej
    assert (lvl, why, p) == (3, "poryw 95 km/h", None)
    lvl, _, _ = engine.level_of("tmin", -22, [-10, -15, -20, -25], {"tmin": [1.0, 1.0, 0.45, 0.1]}, det, fmt, reverse=True)
    assert lvl == 3


def test_ensemble_parse_members():
    d = {"daily": {"time": ["2026-12-03", "2026-12-04"], "wind_gusts_10m_max": [50, 60],
                   "wind_gusts_10m_max_member01": [55, 65], "wind_gusts_10m_max_member02": [45, 70],
                   "precipitation_sum": [1, 2], "precipitation_sum_member01": [0, 3], "precipitation_sum_member02": [2, 2]}}
    rows = pd.DataFrame(ensemble.parse("n7", d))
    assert len(rows) == 6 and set(rows.member) == {0, 1, 2}
    r = rows[(rows.date == "2026-12-04") & (rows.member == 2)].iloc[0]
    assert r.gust_max == 70 and r.precip == 2 and r.snow is None


def test_fc_to_station_quantile_mapping(monkeypatch):
    monkeypatch.setitem(impact._CACHE, "qmap", {"gust_max": (np.array([20.0, 40.0, 60.0, 80.0]), np.array([10.0, 30.0, 55.0, 70.0]))})
    y = impact.fc_to_station("gust_max", np.array([20, 50, 80, 100]))
    assert y == pytest.approx([10, 42.5, 70, 90])      # interpolacja kwantyli; powyżej zakresu — przesunięcie
    assert impact.fc_to_station("snow", np.array([3.0])) == pytest.approx([3.0])   # brak mapy → bez zmian


def test_adoption_rule():
    win = [{"level": 2, "csi_model": 0.28, "csi_base": 0.23}, {"level": 3, "csi_model": 0.16, "csi_base": 0.10}]
    mixed = [{"level": 2, "csi_model": 0.20, "csi_base": 0.17}, {"level": 3, "csi_model": 0.16, "csi_base": 0.21}]
    assert impact.adopt(win) is True
    assert impact.adopt(mixed) is False                 # lepszy tylko na jednym poziomie → zostają progi
    assert impact.adopt([{"level": 2, "csi_model": None, "csi_base": 0.2}]) is False
    assert impact.adopt([]) is False


def test_impact_levels_from_members(monkeypatch):
    monkeypatch.setattr(impact, "meta", lambda: {"p_level": 0.4, "hazards": {"wind": {"thr": {"2": 2.0, "3": 10.0}}}})
    d = date(2026, 12, 3)
    # region stacji 100 tys. mieszkańców, dwie gminy; 10 członków: 6 × 3 interwencje (3/100 tys.), 4 × 12 (12/100 tys.)
    rows = []
    for m in range(10):
        n = 3.0 if m < 6 else 12.0
        for t, kp in (("a", "kppsp:1"), ("b", "kppsp:2")):
            rows.append({"teryt6": t, "station": 1, "kppsp_id": kp, "date": d, "member": m, "n": n / 2, "region_pop": 1e5})
    reg, kp = impact.levels(pd.DataFrame(rows), "wind")
    r = reg.iloc[0]
    assert r.p2 == pytest.approx(1.0) and r.p3 == pytest.approx(0.4) and r.level == 3
    k1 = kp[kp.kppsp_id == "kppsp:1"].iloc[0]
    assert k1.n == pytest.approx(1.5) and k1.n_hi == pytest.approx(6.0) and k1.n_lo == pytest.approx(1.5)


def test_gfm_pixels_orientation():
    m = np.zeros((gfm.SIZE, gfm.SIZE), bool)
    m[0, 0] = True                                       # wiersz 0 = północ, kolumna 0 = zachód
    lat, lon = gfm.pixels(m, 16.0, 50.0)
    assert lat[0] == pytest.approx(50.0 + gfm.SIZE * gfm.RES - gfm.RES / 2)
    assert lon[0] == pytest.approx(16.0 + gfm.RES / 2)


def test_gfm_aggregate_cells_nodes_buildings():
    # blok 20 × 20 pikseli (~0,002 × 0,0014 km² każdy) wokół punktu w dolinie Nysy
    lat0, lon0 = 50.47, 17.33
    la, lo = np.meshgrid(lat0 + np.arange(20) * gfm.RES, lon0 + np.arange(20) * gfm.RES, indexing="ij")
    lat, lon = la.ravel(), lo.ravel()
    r9 = h3.latlng_to_cell(lat0 + 0.01, lon0 + 0.01, 9)
    bld = pd.DataFrame({"h3": [r9, "89000000000ffff"], "n": [40, 99]})
    cells, nodes = gfm.aggregate(lat, lon, bld)
    assert cells.obs_km2.sum() == pytest.approx(gfm.px_km2(lat).sum())
    assert set(cells.h3) == {h3.cell_to_parent(h3.latlng_to_cell(a, b, 9), 6) for a, b in zip(lat, lon)}
    assert 0 < cells.bld_obs.sum() <= 40               # budynki tylko z zalanych komórek r9, ułamkiem zalania
    assert nodes.frac.between(0, 1).all() and nodes.frac.max() > gfm.NODE_FRAC
    e_cells, e_nodes = gfm.aggregate(np.array([]), np.array([]), bld)
    assert e_cells.empty and e_nodes.empty


def test_closures_observed_nodes(monkeypatch):
    """Droga A → … → D przez zalany węzeł C (obserwacja satelitarna): komórka r6 z D traci dojazd PSP."""
    from pozoga.delta import coverage
    start = h3.latlng_to_cell(50.40, 17.20, 8)
    end = h3.latlng_to_cell(50.40, 17.40, 8)
    path = h3.grid_path_cells(start, end)
    assert h3.cell_to_parent(path[0], 6) != h3.cell_to_parent(path[-1], 6)
    e = pd.DataFrame([(a, b, 1.0) for a, b in zip(path, path[1:])] + [(b, a, 1.0) for a, b in zip(path, path[1:])],
                     columns=["a", "b", "minutes"])
    g = coverage.Graph(e)
    monkeypatch.setattr(flood, "_graph", lambda: g)
    monkeypatch.setattr(coverage, "_stations", lambda g_: pd.DataFrame({"kind": ["PSP"], "node": [g_.idx[path[0]]]}))
    saved = {}
    monkeypatch.setattr(flood.db, "execute", lambda *a, **k: None)
    monkeypatch.setattr(flood.db, "copy_df", lambda df, t: saved.setdefault(t, df))
    cut = path[len(path) // 2]
    df = flood.closures(set(), date(2026, 12, 3), "", {cut})
    far = h3.cell_to_parent(path[-1], 6)
    assert far in set(df.h3)
    row = df[df.h3 == far].iloc[0]
    assert pd.isna(row.t_psp)                            # jedyna droga przez zalany węzeł → brak dojazdu
    assert flood.closures(set(), date(2026, 12, 3), "", set()).empty    # bez stanu alarmowego i obserwacji — nic
