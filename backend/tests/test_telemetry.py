"""Telemetria IMGW, kalibracja radaru (mean-field bias + leave-one-out), korekta przy posterunkach, progi doby 0."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import h3
import numpy as np
import pandas as pd

from pozoga.delta import observed
from pozoga.ingest import radar, telemetry

NOW = datetime(2026, 12, 3, 19, 10, tzinfo=timezone.utc)


def _item(sid, p, pt, g=None, gt=None, lat="52.1", lon="21.0"):
    return {"kod_stacji": sid, "nazwa_stacji": f"ST {sid}", "lat": lat, "lon": lon, "opad_10min": p, "opad_10min_data": pt,
            "wiatr_poryw_10min": g, "wiatr_poryw_10min_data": gt, "temperatura_powietrza": None, "temperatura_powietrza_data": None}


def test_parse_freshness_and_merge():
    items = [_item("1", "0.4", "2026-12-03 18:50:00", "12.5", "2026-12-03 18:50:00"),   # opad + poryw o tej samej porze
             _item("2", "0", "2026-11-19 07:20:00"),                                     # nieświeży — pomijany
             _item("3", "", "2026-12-03 18:50:00"),                                      # brak wartości
             _item("4", "1.2", "2026-12-03 18:40:00", "9", "2026-12-03 18:50:00"),       # różne znaczniki → 2 wiersze
             {"kod_stacji": "5", "nazwa_stacji": "bez współrzędnych", "lat": None, "lon": None}]
    st, ob = telemetry.parse(items, NOW)
    assert set(st.id) == {"1", "2", "3", "4"}
    r1 = ob[ob.station == "1"].iloc[0]
    assert r1.precip10 == 0.4 and r1.gust10 == 12.5
    assert "2" not in set(ob.station) and "3" not in set(ob.station)
    assert len(ob[ob.station == "4"]) == 2


def test_mfb_factor_and_loo():
    rng = np.random.default_rng(1)
    rows = []
    for s in range(12):
        for h in range(5):
            r = float(rng.uniform(0.5, 5))
            rows.append({"station": f"s{s}", "g": 2.0 * r * float(rng.uniform(0.9, 1.1)), "r": r})
    out = radar.mfb(pd.DataFrame(rows))
    assert out["calibrated"] and 1.8 < out["factor"] < 2.2
    assert out["mae_after"] < out["mae_before"] / 3           # radar zaniżał o połowę — po korekcie błąd znika
    few = radar.mfb(pd.DataFrame(rows[:20]))                  # 20 par z 4 posterunków — za mało
    assert not few["calibrated"] and few["factor"] == 1.0
    clip = radar.mfb(pd.DataFrame([{"station": f"s{i % 12}", "g": 50.0, "r": 1.0} for i in range(40)]))
    assert clip["factor"] == 3.0                              # obcięcie do 0,2–3


def test_merge_gauges_corrects_near_gauge_only():
    c = h3.latlng_to_cell(52.0, 20.0, 6)
    nb = list(h3.grid_ring(c, 1))
    far = h3.latlng_to_cell(53.0, 22.0, 6)
    df = pd.DataFrame({"h3": [c, nb[0], far], "mm": [10.0, 10.0, 10.0]})
    out = radar.merge_gauges(df, pd.DataFrame({"h3": [c], "mm": [20.0]})).set_index("h3")
    assert out.loc[c, "mm"] == 20.0                           # komórka posterunku = pomiar
    assert out.loc[nb[0], "mm"] == 20.0                       # sąsiad: ta sama reszta (jedyny posterunek)
    assert out.loc[far, "mm"] == 10.0 and not out.loc[far, "merged"]
    dry = radar.merge_gauges(df, pd.DataFrame({"h3": [c], "mm": [0.0]})).set_index("h3")
    assert dry.loc[c, "mm"] == 0.0 and dry.loc[nb[1], "mm"] == 0.0   # posterunek suchy — radar wyzerowany, nie ujemny


def test_rain_levels_and_signals():
    assert observed.rain_level(29.9, 24) == 0 and observed.rain_level(30, 24) == 2
    assert observed.rain_level(55, 24) == 3 and observed.rain_level(95, 24) == 4
    assert observed.rain_level(26, 1) == 3
    a, b = h3.latlng_to_cell(52.0, 20.0, 6), h3.latlng_to_cell(52.5, 20.0, 6)
    fields = {1: {a: 26.0, b: 30.0}, 24: {a: 31.0}}
    sig = observed.rain_signals(fields, {"calibrated": True, "stations": 41}, ok_cells={a})
    assert sig == [(a, 3, "obserwacja: 26 mm / 1 h (radar skalibrowany do 41 posterunków)")]   # b — bez zabudowy/wody


def test_gust_signals_ring():
    c = h3.latlng_to_cell(52.0, 20.0, 6)
    g = pd.DataFrame({"station": ["x"], "name": ["Hel"], "h3": [c], "gust_kmh": [85.0],
                      "ts": [pd.Timestamp("2026-12-03 18:50", tz="UTC")]})
    valid = {c, *h3.grid_ring(c, 1)}
    sig = observed.gust_signals(g, [48, 55, 80, 110], valid)
    assert len(sig) == 7 and all(lv == 3 for _, lv, _ in sig)
    assert "85 km/h (Hel, 19:50)" in sig[0][2]


def test_gauge_sums_requires_completeness(monkeypatch):
    t0 = pd.Timestamp("2026-12-03 10:00", tz="UTC")
    hr = pd.DataFrame({"station": ["a"] * 3 + ["b"], "hour": [t0, t0 + timedelta(hours=1), t0 + timedelta(hours=2), t0],
                       "mm": [1.0, 2.0, 3.0, 9.0], "n": [6, 6, 5, 6], "h3": ["x"] * 3 + ["y"], "lat": [52] * 4, "lon": [20] * 4})
    monkeypatch.setattr(telemetry, "hourly", lambda hours: hr)
    monkeypatch.setattr(telemetry.db, "query_df", lambda *a, **k: pd.DataFrame({"station": ["a", "b"], "name": ["A", "B"]}))
    g = telemetry.gauge_sums(3).set_index("station")
    assert list(g.index) == ["a"] and g.loc["a", "mm"] == 6.0  # b: 1 z 3 godzin — pominięty, bez dosztukowania
