"""Sieć opadowa IMGW: parser paczek dobowych, uzupełnianie dni bez zjawiska, położenie posterunków, cechy gmina × doba."""
from __future__ import annotations

import numpy as np
import pandas as pd

from pozoga.delta.impact import gauge_features
from pozoga.ingest import opad


def _line(st, name, y, m, d, mm, status):
    return f'{st},"{name}",{y},{m:02d},{d:02d},{mm},{status},,0,9,0,9,0,9,0,9'


def test_parse_csv_statuses_and_header():
    rows = ["Kod stacji,Nazwa stacji,dorok,domies,dodzien,suma,status,rodzaj,a,b,c,d,e,f,g,h",   # część plików ma nagłówek
            _line("250180010", "KRAKÓW-BALICE", 2025, 8, 1, "12.4", ""),
            _line("250180010", "KRAKÓW-BALICE", 2025, 8, 2, "0", "9"),     # brak zjawiska → 0
            _line("250180010", "KRAKÓW-BALICE", 2025, 8, 3, "0", "8"),     # brak pomiaru → NaN
            _line("250180010", "KRAKÓW-BALICE", 2025, 8, 4, "7.0", "Z")]   # opad zbiorczy → NaN
    df = opad.parse_csv("\n".join(rows).encode("cp1250"))
    assert list(df.date.dt.day) == [1, 2, 3, 4]
    assert df.name.iloc[0] == "KRAKÓW-BALICE"
    assert df.precip.iloc[0] == 12.4 and df.precip.iloc[1] == 0.0
    assert np.isnan(df.precip.iloc[2]) and np.isnan(df.precip.iloc[3])


def test_fill_dry_days_keeps_missing():
    df = pd.DataFrame({"station": ["A", "A"], "date": pd.to_datetime(["2024-02-03", "2024-02-10"]), "precip": [5.0, np.nan]})
    f = opad.fill_dry_days(df)
    assert len(f) == 29                                          # luty 2024: dni nieobecne = brak zjawiska
    by = dict(zip(f.date.dt.day, f.precip))
    assert by[3] == 5.0 and by[1] == 0.0 and np.isnan(by[10])   # brak pomiaru zostaje brakiem


def test_square_and_locate():
    assert opad.square("250180010") == (50, 18)
    assert opad.square("150180010") == (50, 18)
    assert opad.square("299990010") is None and opad.square("abc") is None
    places = pd.DataFrame({"name": ["Łąka", "Nowa Wieś", "Nowa Wieś", "Brzeg", "Brzeg"],
                           "lat": [50.30, 50.10, 50.80, 50.50, 49.50],
                           "lon": [18.20, 18.10, 18.90, 18.50, 18.50]})
    st = pd.DataFrame({"station": ["250180001", "250180002", "250180003", "250180004"],
                       "name": ["ŁĄKA", "NOWA WIEŚ", "BRZEG-DÓŁ", "NIEZNANA"]})
    r = opad.locate(st, places).set_index("station")
    assert r.loc["250180001", "match"] == "name" and abs(r.loc["250180001", "lat"] - 50.30) < 1e-9
    assert pd.isna(r.loc["250180002", "match"])                 # dwie „Nowe Wsie” w kwadracie, > 5 km — niejednoznaczne
    assert r.loc["250180003", "match"] == "prefix" and r.loc["250180003", "lat"] == 50.50   # Brzeg w 49° — poza kwadratem
    assert pd.isna(r.loc["250180004", "match"])


def test_gauge_features_idw_max_count():
    geo = pd.DataFrame({"teryt6": ["000001"], "lat": [52.0], "lon": [20.0], "r_km": [5.0]})
    dates = pd.to_datetime(["2024-07-01", "2024-07-02", "2024-07-03"])
    st = {"S1": (52.0, 20.05, [30.0, 0.0, np.nan]),            # ~3,4 km od środka gminy
          "S2": (52.0, 20.30, [10.0, 0.0, 2.0]),             # ~20,5 km
          "S3": (53.0, 20.00, [80.0, 80.0, 80.0])}           # ~111 km — poza IDW i zasięgiem
    obs = pd.DataFrame([{"station": k, "date": d, "precip": v[i], "lat": la, "lon": lo}
                        for k, (la, lo, v) in st.items() for i, d in enumerate(dates)])
    f = gauge_features(geo, obs).set_index("date")
    d1 = f.loc[dates[0]]
    assert 10 < d1.g_idw < 30 and d1.g_idw > 25               # bliższy posterunek dominuje (IDW²)
    assert d1.g_max == 30.0                                   # posterunek w gminie + 15 km
    assert d1.g_n20 == 1                                      # ≥ 20 mm w zasięgu: tylko S1
    d3 = f.loc[dates[2]]
    assert d3.g_idw == 2.0                                    # S1 bez pomiaru — IDW z dostępnych
    assert np.isnan(d3.g_max)                                 # w promieniu gminy brak pomiaru
    assert abs(f.g_idw3.iloc[-1] - (d1.g_idw + 0 + 2.0)) < 1e-9
