"""Test FWI na danych referencyjnych Van Wagner & Pickett (1985)."""
import pandas as pd
import pytest

from pozoga.analytics.fwi import compute_series, effis_class

# miesiąc, dzień, T, RH, wiatr, opad -> FFMC, DMC, DC, ISI, BUI, FWI
REFERENCE = [
    (4, 13, 17.0, 42.0, 25.0, 0.0, 87.7, 8.5, 19.0, 10.9, 8.5, 10.1),
    (4, 14, 20.0, 21.0, 25.0, 2.4, 86.2, 10.4, 23.6, 8.8, 10.4, 9.3),  # FWI wyliczone z ISI/BUI
    (4, 15, 8.5, 40.0, 17.0, 0.0, 87.0, 11.8, 26.1, 6.5, 11.7, 7.6),
]


def test_reference_sequence():
    df = pd.DataFrame([{"point_id": 1, "date": f"2020-{m:02d}-{d:02d}", "t_noon": t, "rh_noon": rh,
                        "wind_noon": ws, "precip": p} for m, d, t, rh, ws, p, *_ in REFERENCE])
    out = compute_series(df)
    for (_, row), ref in zip(out.iterrows(), REFERENCE):
        ffmc, dmc, dc, isi, bui, fwi = ref[6:]
        assert row.ffmc == pytest.approx(ffmc, abs=0.15)
        assert row.dmc == pytest.approx(dmc, abs=0.15)
        assert row.dc == pytest.approx(dc, abs=0.15)
        assert row.isi == pytest.approx(isi, abs=0.15)
        assert row.bui == pytest.approx(bui, abs=0.15)
        assert row.fwi == pytest.approx(fwi, abs=0.15)


def test_multiple_points_independent():
    rows = []
    for pid, rh in ((1, 20.0), (2, 90.0)):
        for d in range(1, 11):
            rows.append({"point_id": pid, "date": f"2020-05-{d:02d}", "t_noon": 25.0, "rh_noon": rh,
                         "wind_noon": 15.0, "precip": 0.0})
    out = compute_series(pd.DataFrame(rows))
    last = out[out.date == "2020-05-10"].set_index("point_id")
    assert last.loc[1, "fwi"] > last.loc[2, "fwi"]
    assert last.loc[1, "dry_days"] == 10


def test_effis_class():
    assert effis_class(3) == "bardzo niskie"
    assert effis_class(25) == "wysokie"
    assert effis_class(60) == "ekstremalne"
