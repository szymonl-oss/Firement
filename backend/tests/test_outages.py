"""Etap Y5: parsery wyłączeń prądu PGE i Tauron (próbki w kształcie odpowiedzi usług, bez sieci i bez danych odbiorców)."""
from datetime import datetime, timezone

from pozoga.ingest import outages as O

PGE = [
    {"id": 1, "type": 1, "revoked": False, "regionName": "Suwałki", "description": "Gremzdy Polskie",
     "startAt": "2026-12-07 09:15:52", "stopAt": "2026-12-07 15:15:52",
     "addresses": [{"teryt": {"communeName": "Krasnopol", "cityName": "Gremzdy Polskie", "streetName": None}}],
     "coordinates": [{"longitude": 23.19, "latitude": 54.07}, {"longitude": 23.2, "latitude": 54.08},
                     {"longitude": 23.18, "latitude": 54.09}, {"longitude": 23.19, "latitude": 54.07}]},
    {"id": 2, "type": 2, "revoked": False, "regionName": "Kielce", "description": "",
     "startAt": "2026-12-08 08:00:00", "stopAt": "2026-12-08 14:00:00",
     "addresses": [{"teryt": {"communeName": "Masłów", "cityName": "Wiśniówka", "streetName": "Leśna"}},
                   {"teryt": {"communeName": "Masłów", "cityName": "Wiśniówka", "streetName": "Polna"}}],
     "coordinates": [{"longitude": 20.7, "latitude": 50.9}]},
    {"id": 3, "type": 2, "revoked": True, "startAt": "2026-12-08 08:00:00", "stopAt": "2026-12-08 09:00:00",
     "coordinates": [{"longitude": 20.7, "latitude": 50.9}]},                          # odwołane
    {"id": 4, "type": 1, "revoked": False, "startAt": "2026-12-07 09:00:00", "stopAt": "2026-12-07 10:00:00",
     "coordinates": []},                                                                # bez położenia
]
TAURON = [
    {"OutageId": "a", "TypeId": 2, "IsActive": True, "OutageStartDate": "2026-12-07T05:04:47.117Z",
     "OutageEndDate": "2026-12-07T17:00:00Z", "Message": "Grabie ul. Cicha", "CoordinatesType": 3,
     "Coordinates": [{"lat": 50.34, "lng": 19.73}, {"lat": 50.36, "lng": 19.75}, {"lat": 50.37, "lng": 19.72}],
     "Center": {"lat": 50.357, "lng": 19.741}, "PpeNumbers": ["590000000000000001"], "AddressPointIds": [7]},
    {"OutageId": "b", "TypeId": 1, "IsActive": True, "OutageStartDate": "2026-12-08T07:00:00Z",
     "OutageEndDate": "2026-12-08T11:00:00Z", "Message": "x " * 200, "CoordinatesType": 2,
     "Coordinates": [{"lat": 49.95, "lng": 18.57}], "Center": None},
    {"OutageId": "c", "TypeId": 1, "IsActive": False, "OutageStartDate": "2026-12-08T07:00:00Z",
     "OutageEndDate": "2026-12-08T11:00:00Z", "Coordinates": [{"lat": 49.9, "lng": 18.5}]},  # nieaktywne
]


def test_pge_kinds_times_and_revoked():
    r = O.parse_pge(PGE)
    assert [x["id"] for x in r] == ["pge-1", "pge-2"]                  # odwołane i bez położenia pominięte
    a, p = r
    assert a["k"] == "awaria" and p["k"] == "planowane"                # PGE: 1 = awaria, 2 = planowane
    assert a["s"] == "2026-12-07T08:15+00:00"                          # czas polski (CET) → UTC
    assert a["poly"] and len(a["poly"]) == 4 and abs(a["lat"] - 54.08) < 0.01
    assert a["gm"] == "gm. Krasnopol (rejon Suwałki)"
    assert p["poly"] is None and p["d"] == "Wiśniówka: Leśna, Polna"


def test_tauron_kinds_and_no_customer_data():
    r = O.parse_tauron(TAURON)
    assert [x["id"] for x in r] == ["tauron-a", "tauron-b"]
    a, p = r
    assert a["k"] == "awaria" and p["k"] == "planowane"                # Tauron: odwrotnie — 2 = awaria
    assert a["poly"] and (a["lat"], a["lon"]) == (50.357, 19.741)
    assert p["poly"] is None and (p["lat"], p["lon"]) == (49.95, 18.57)
    assert len(p["d"]) <= O.DESC_MAX and p["d"].endswith("…")
    txt = repr(r)
    assert "5900000" not in txt and "AddressPoint" not in txt and "Ppe" not in txt


def test_window_drops_ended_and_far_future_awaria_first():
    rows = O.parse_pge(PGE) + O.parse_tauron(TAURON)
    now = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
    w = O.window(now, rows)
    assert [x["id"] for x in w] == ["tauron-a", "pge-2", "tauron-b"]   # pge-1 skończone o 14:15 UTC
    far = O.window(datetime(2026, 12, 5, 0, 0, tzinfo=timezone.utc), rows)
    assert all(x["s"] <= "2026-12-07T00:00" for x in far)              # poza 48 h nie wchodzi


# ---- obciążenie śniegiem (ECMWF sd) ----
import numpy as np  # noqa: E402

from pozoga.ingest import snow_load as S  # noqa: E402


def test_snow_load_conversion_and_summary():
    assert abs(S.load_kn(np.array([0.05]))[0] - 0.4905) < 1e-6     # 50 mm wody = 0,49 kN/m²
    assert S.load_kn(np.array([-0.01]))[0] == 0                     # ujemne artefakty modelu → 0
    f = {0: np.array([[0.01, 0.0]]), 24: np.array([[0.04, 0.0]]), 48: np.array([[0.02, 0.06]])}
    sm = S.summarize(f)
    assert np.allclose(sm["now"], [[0.0981, 0]])
    assert np.allclose(sm["max"], [[0.3924, 0.5886]]) and sm["tmax"].tolist() == [[24, 48]]
    assert abs(S.ratio(0.56) - 0.8) < 1e-9                          # 80% s_k strefy 1 (założenie 0,7 kN/m²)
