"""ENS z ECMWF Open Data: kroki i granice doby lokalnej, scalanie zakresów indeksu, dzielenie strumienia GRIB,
wycinek siatki, interpolacja dwuliniowa, korekta porywów, wiersze tabeli i kolejność źródeł. Bez sieci i bazy."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest

from pozoga.ingest import ecmwf_ens as E


def test_plan_steps_winter_and_summer():
    run = datetime(2026, 12, 3, 0, tzinfo=timezone.utc)
    steps, bounds = E.plan_steps(run, date(2026, 12, 3))
    # zima: doba lokalna = 23 UTC poprzedniego dnia .. 23 UTC → granice zaokrąglone do kroku 3 h
    assert bounds == [0, 24, 48, 72, 96]
    assert steps[0] == 3 and steps[-1] == 93 and all(s % 3 == 0 for s in steps)
    assert E.day_index(run, 3, date(2026, 12, 3)) == 0
    assert E.day_index(run, 24, date(2026, 12, 3)) == 1          # okno 23–24 UTC = 00–01 czasu polskiego doby +1
    run12 = datetime(2026, 7, 1, 12, tzinfo=timezone.utc)        # lato, bieg 12 UTC poprzedniej doby
    steps, bounds = E.plan_steps(run12, date(2026, 7, 2))
    assert bounds == [9, 33, 57, 81, 105]                        # 22 UTC = północ CEST
    assert steps[0] == 12


def test_select_and_coalesce():
    idx = "\n".join(json.dumps(d) for d in [
        {"levtype": "sfc", "param": "10fg", "type": "pf", "number": "1", "_offset": 0, "_length": 10},
        {"levtype": "sfc", "param": "10fg", "type": "pf", "number": "2", "_offset": 10, "_length": 10},
        {"levtype": "sfc", "param": "2t", "type": "pf", "number": "1", "_offset": 20, "_length": 10},
        {"levtype": "sfc", "param": "tp", "type": "pf", "number": "1", "_offset": 30, "_length": 5},
        {"levtype": "pl", "param": "10fg", "type": "pf", "number": "1", "_offset": 40, "_length": 5},
    ])
    ent = E.select(idx, ("10fg", "tp"))
    assert [d["_offset"] for d in ent] == [0, 10, 30]
    assert E.coalesce(ent) == [(0, 19), (30, 34)]
    assert E.coalesce(ent, gap=20) == [(0, 34)]


def _grib(n: int, fill: bytes) -> bytes:
    body = b"GRIB" + b"\x00\x00" + b"\x00" + b"\x02" + n.to_bytes(8, "big")
    return body + fill * (n - len(body) - 4) + b"7777"


def test_split_grib_skips_multipart_headers():
    a, b = _grib(40, b"G"), _grib(64, b"x")      # „G” w danych nie może zmylić dzielenia (skok o długość)
    buf = b"--BOUNDARY\r\nContent-Range: bytes 0-39/999\r\n\r\n" + a + b"\r\n--BOUNDARY\r\n\r\n" + b + b"\r\n--BOUNDARY--"
    out = list(E.split_grib(buf))
    assert out == [a, b]
    assert list(E.split_grib(b"nothing")) == []


def test_crop_index_global_grid_from_180():
    js, ii, lats, lons = E.crop_index(90.0, 180.0, 0.25, 1440, 721)
    assert lats[0] == pytest.approx(E.LAT1) and lats[-1] == pytest.approx(E.LAT0)
    assert lons[0] == pytest.approx(E.LON0) and lons[-1] == pytest.approx(E.LON1)
    assert len(lons) == len(ii) == 45 and js.stop - js.start == len(lats) == 27
    assert np.all(np.diff(lons) > 0)


def test_bilinear_on_plane():
    lats = np.array([55.0, 54.75, 54.5])
    lons = np.array([14.0, 14.25, 14.5])
    LA, LO = np.meshgrid(lats, lons, indexing="ij")
    f = np.stack([2 * LA + 3 * LO, LA - LO])                     # pole liniowe → interpolacja dokładna
    v = E.bilinear(f, lats, lons, np.array([54.6, 54.9]), np.array([14.1, 14.4]))
    assert v[0] == pytest.approx([2 * 54.6 + 3 * 14.1, 2 * 54.9 + 3 * 14.4])
    assert v[1] == pytest.approx([54.6 - 14.1, 54.9 - 14.4])


def test_gust_ratio_and_rows():
    d0 = date(2026, 12, 3)
    M, D, V, P = 5, 4, 5, 10
    v = np.full((M, D, V, P), 50.0)
    ids = [f"n{i}" for i in range(P)]
    det = pd.DataFrame([{"node_id": n, "date": date(2026, 12, 3 + k), "gust_max": 60.0} for n in ids for k in range(D)])
    assert E.gust_ratio(v, det, ids, d0) == pytest.approx(1.2)
    det.gust_max = 200.0
    assert E.gust_ratio(v, det, ids, d0) == pytest.approx(E.GUST_RATIO[1])          # przycięcie
    assert E.gust_ratio(v, det.iloc[:5], ids, d0) == 1.0                            # za mało par
    rows = E.to_rows(v, ids, d0, list(range(1, M + 1)))
    assert len(rows) == M * D * P and set(rows.member) == set(range(1, M + 1))
    assert set(rows.columns) >= {"node_id", "date", "member", *E.OUT}


def test_refresh_falls_back_to_open_meteo(monkeypatch):
    from pozoga.ingest import ensemble
    monkeypatch.setattr(E, "update", lambda: (_ for _ in ()).throw(RuntimeError("ECMWF down")))
    monkeypatch.setattr(ensemble, "update", lambda: {"model": "ecmwf_ifs025", "source": "open-meteo"})
    assert E.refresh()["source"] == "open-meteo"
