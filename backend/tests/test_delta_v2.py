"""Testy Delta v2: strefy zalewowe ISOK (raster WMS), odtworzenie zdarzeń, backtest, pętla operacyjna, nowcasting."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from pozoga.delta import engine
from pozoga.ingest import isok


def test_isok_classify_nested_zones():
    a = np.zeros((2, 3, 4), dtype=np.uint8)
    a[0, 0] = [0, 0, 255, 255]      # tylko Q 0,2%
    a[0, 1] = [0, 255, 0, 255]      # Q 1%
    a[0, 2] = [255, 0, 0, 255]      # Q 10%
    a[1, 0] = [255, 0, 0, 40]       # półprzezroczyste (wygładzanie) — pomijane
    assert isok.classify(a).tolist() == [[1, 2, 3], [0, 0, 0]]


def test_isok_lookup_orientation():
    """Wiersz 0 kafla = północna krawędź; kolumna rośnie na wschód (WMS 1.3.0, EPSG:2180)."""
    cls = np.zeros((isok.SIZE, isok.SIZE), dtype=np.uint8)
    cls[0, 0] = 3                     # północno-zachodni róg
    cls[-1, -1] = 2                   # południowo-wschodni róg
    i, j = 10, 20
    n_top, e_left = (i + 1) * isok.SPAN - 1, j * isok.SPAN + 1
    n_bot, e_right = i * isok.SPAN + 1, (j + 1) * isok.SPAN - 1
    v = isok.lookup(cls, i, j, np.array([e_left, e_right, e_right + 50]), np.array([n_top, n_bot, n_bot]))
    assert v.tolist() == [3, 2, 0]    # ostatni punkt poza kaflem


def test_isok_sample_points_shape():
    e, n = isok.sample_points(np.array([50.44]), np.array([16.65]))
    assert e.shape == (1, 7)
    d = np.hypot(e[0, 1:] - e[0, 0], n[0, 1:] - n[0, 0])
    assert np.allclose(d, isok.OFFSET)
    assert 330_000 < e[0, 0] < 350_000 and 280_000 < n[0, 0] < 300_000   # Kłodzko w PUWG 1992


def test_flood_exposure_prefers_isok():
    ex = pd.DataFrame({"bld_q1": [500.0, 0.0], "buildings": [1000.0, 1000.0]})
    assert engine.flood_exposure(ex).tolist() == [500.0, 200.0]


# ------------------------------------------------------------------ odtworzenie i backtest
from datetime import date  # noqa: E402

from pozoga.delta import backtest, replay  # noqa: E402
from pozoga.delta import scenarios as sc  # noqa: E402
from pozoga.ingest import hazards_archive as ha  # noqa: E402


def test_replay_classify():
    d = date(2024, 9, 15)
    assert replay.classify(d, date(2024, 9, 13), date(2024, 9, 12)) == ("trafienie", 3)
    assert replay.classify(None, d, date(2024, 9, 16)) == ("spóźnienie", -1)
    assert replay.classify(d, None, None) == ("chybienie", None)
    assert replay.classify(None, None, date(2024, 9, 12)) == ("fałszywy alarm", None)
    assert replay.classify(None, None, None) == ("brak zdarzenia", None)


def test_replay_summary():
    df = pd.DataFrame({"outcome": ["trafienie", "trafienie", "chybienie", "fałszywy alarm"],
                       "lead_days": [2, 4, None, None],
                       "obs_alarm": [date(2024, 9, 14), None, date(2024, 9, 15), None]})
    s = replay.summarize(df)
    assert s["trafienie"] == 2 and s["komendy_z_alarmem"] == 2 and s["trafienia_przy_alarmie"] == 1
    assert s["mediana_wyprzedzenia_dni"] == 3.0


def test_scenario_get_replay_ids():
    assert sc.get("powodz2024@2024-09-12").kind == "replay"
    assert sc.get("powodz2024").kind == "replay"
    with pytest.raises(KeyError):
        sc.get("powodz2024@2030-01-01")
    assert sc.replay_id("powodz2024", date(2024, 9, 12)) == "powodz2024@2024-09-12"
    assert sc.get("orkan").kind == "exercise"


def test_backtest_levels_and_scores():
    assert backtest.levels(np.array([50, 70, 95, np.nan]), engine.GUST_DEFAULT).tolist() == [0, 2, 3, 0]
    assert backtest.levels(np.array([-5, -16]), engine.TMIN, reverse=True).tolist() == [0, 2]
    s = backtest.scores(np.array([True, True, False, False]), np.array([True, False, True, False]))
    assert (s["hits"], s["misses"], s["false_alarms"]) == (1, 1, 1)
    assert s["pod"] == 0.5 and s["far"] == 0.5 and s["csi"] == pytest.approx(1 / 3) and s["bias"] == 1.0


def test_parse_codz_hydro_year():
    raw = ('"150160180,KŁODZKO,Nysa Kłodzka (12),""2024"",""11"",""15"",669,707.000,,""09"""\r\n'
           '"150160180,KŁODZKO,Nysa Kłodzka (12),""2024"",""01"",""02"",120,10.0,,""11"""\r\n'
           '"150160180,KŁODZKO,Nysa Kłodzka (12),""2024"",""01"",""03"",9999,,,""11"""\r\n').encode("cp1250")
    df = ha.parse_codz(raw)
    assert df.date.tolist() == [date(2024, 9, 15), date(2023, 11, 2)]   # XI należy do poprzedniego roku
    assert df.level_cm.tolist() == [669.0, 120.0] and df.station_id.iloc[0] == "150160180"


def test_daily_from_hourly_local_day():
    h = {"time": [f"2024-09-14T{i:02d}:00" for i in range(24)],
         "precipitation_previous_day2": [2.0] * 24, "wind_gusts_10m_previous_day2": list(range(24)),
         "temperature_2m_previous_day2": [10.0] * 24, "snowfall_previous_day2": [0.0] * 24,
         "weather_code_previous_day2": [3] * 23 + [95]}
    d = ha.daily_from_hourly(h, "_previous_day2")
    assert d.precip.iloc[0] == 48.0 and d.gust_max.iloc[0] == 23 and d.wcode.iloc[0] == 95


# ------------------------------------------------------------------ optymalizacja przesunięć
from pozoga.delta import optimize  # noqa: E402


def _cand():
    # jednostka A jest najbliżej obu stref; B i C dalej; KP1 ma 2 gotowe jednostki (A i B)
    rows = [("d1", "A", "PIL", 1, 35, "kp1"), ("d2", "A", "PIL", 1, 32, "kp1"),
            ("d1", "B", "PIL", 2, 60, "kp1"), ("d2", "C", "PIL", 1, 70, "kp2")]
    return pd.DataFrame(rows, columns=["deficit", "unit_id", "type", "count", "minutes", "home_kp"]).assign(
        name=lambda d: "JRG " + d.unit_id)


def test_milp_no_double_booking():
    deficits = [{"id": "d1", "missing": {"PIL": 2}}, {"id": "d2", "missing": {"PIL": 1}}]
    g = optimize.greedy(deficits, _cand())
    assert optimize.double_booked(g) == 1                       # zachłanny: A do obu stref
    m = optimize.assign(deficits, _cand(), {"kp1": 3, "kp2": 2})
    assert optimize.double_booked(m) == 0
    assert optimize.covered(m) == 3                             # B ×2 → d1, A → d2 (albo równoważnie)
    assert {x["unit_id"] for x in m["d2"]} == {"A"}


def test_milp_keeps_home_reserve():
    deficits = [{"id": "d1", "missing": {"PIL": 2}}, {"id": "d2", "missing": {"PIL": 1}}]
    m = optimize.assign(deficits, _cand(), {"kp1": 2, "kp2": 2})   # z KP1 może wyjechać tylko 1 jednostka
    sent_kp1 = {x["unit_id"] for ms in m.values() for x in ms} & {"A", "B"}
    assert len(sent_kp1) == 1
    assert optimize.covered(m) >= 2


def test_milp_empty():
    assert optimize.assign([{"id": "d1", "missing": {"PIL": 1}}], pd.DataFrame(
        columns=["deficit", "unit_id", "type", "count", "minutes", "home_kp", "name"])) == {"d1": []}


# ---------------------------------------------------------------- pętla operacyjna
def test_action_key_strips_issue_date_only():
    from pozoga.delta.actions import key
    assert key("2026-12-02:kppsp:1:flood:gotowość") == "kppsp:1:flood:gotowość"
    assert key("orkan/2026-12-02:kppsp:1:wind:sprzęt") == "orkan/kppsp:1:wind:sprzęt"
    assert key("powodz2024@2024-09-12/2024-09-12:kppsp:1:flood:gotowość") == "powodz2024@2024-09-12/kppsp:1:flood:gotowość"


def test_delta_matching_by_area_and_level():
    from pozoga.ops.alerts import delta_matching
    recs = [{"id": "a", "level": 3, "area_id": "kppsp:1", "cells": []},
            {"id": "b", "level": 2, "area_id": "kppsp:1", "cells": []},
            {"id": "c", "level": 4, "area_id": "kppsp:2", "cells": ["x"]}]
    cell_area = {"x": {"woj_id": "woj:02"}}
    kp = {"level": "kppsp", "area_id": "kppsp:1", "min_level": 3}
    woj = {"level": "woj", "area_id": "woj:02", "min_level": 2}
    assert [r["id"] for r in delta_matching(kp, recs, cell_area)] == ["a"]
    assert [r["id"] for r in delta_matching(woj, recs, cell_area)] == ["c"]


def test_delta_alert_key_same_prefix_across_issues():
    from pozoga.ops.alerts import delta_alert_key
    p1, k1 = delta_alert_key({"id": "2026-12-02:kppsp:1:flood:gotowość", "level": 3})
    p2, k2 = delta_alert_key({"id": "2026-12-03:kppsp:1:flood:gotowość", "level": 3})
    p3, _ = delta_alert_key({"id": "2026-12-03:kppsp:1:flood:gotowość", "level": 4})
    assert p1 == p2 and k1 != k2 and p3 != p1


# ---------------------------------------------------------------- nowcast 0–12 h
def _nc(**kw):
    from types import SimpleNamespace
    base = {"gust": 20.0, "wcode": 3, "lpi": None, "cape": 0.0, "precip": 0.0}
    return SimpleNamespace(**(base | kw))


def test_nowcast_levels():
    from pozoga.delta.nowcast import levels_row
    lv = lambda **kw: {(h, l) for h, l, _ in levels_row(_nc(**kw))}  # noqa: E731
    assert lv() == set()
    assert ("wind", 3) in lv(gust=95.0)
    assert lv(lpi=12.0) == {("wind", 3)}                 # sam potencjał wyładowań: najwyżej wysokie
    assert ("wind", 4) in lv(lpi=12.0, gust=60.0)
    assert lv(cape=2500.0) == {("wind", 2)}              # CAPE: najwyżej umiarkowane
    assert lv(precip=25.0) == {("flood", 2)}
    assert lv(wcode=96) == {("wind", 3)}
    assert lv(lpi=float("nan")) == set()


def test_nowcast_node_grid():
    from pozoga.ingest.nowcast import node_of
    a = node_of(50.44, 16.65, 0.33)
    b = node_of(50.40, 16.70, 0.33)
    assert a == b and abs(a[1] - 50.44) <= 0.165 and abs(a[2] - 16.65) <= 0.165
