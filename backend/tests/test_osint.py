"""Etap Y3: parsery GIOŚ (lista stacji, indeks) i walidacja pośrednika ADS-B — bez sieci."""
from pozoga.ingest import airq as A


def test_parse_stations_skips_bad_rows():
    d = {"Lista stacji pomiarowych": [
        {"Identyfikator stacji": 400, "Nazwa stacji": "Kraków, Aleja Krasińskiego", "Nazwa miasta": "Kraków",
         "WGS84 φ N": "50.057678", "WGS84 λ E": "19.926189"},
        {"Identyfikator stacji": 401, "Nazwa stacji": "zła", "WGS84 φ N": None, "WGS84 λ E": "19"},
    ]}
    st = A.parse_stations(d)
    assert st == [{"id": 400, "name": "Kraków, Aleja Krasińskiego", "city": "Kraków", "lat": 50.05768, "lon": 19.92619}]


def test_parse_index_overall_and_per_pollutant():
    d = {"AqIndex": {"Wartość indeksu": 2, "Data danych źródłowych, z których policzono wartość indeksu dla wskaźnika st": "2026-12-07 13:00:00",
                     "Wartość indeksu dla wskaźnika PM10": 2, "Wartość indeksu dla wskaźnika PM2.5": 1,
                     "Wartość indeksu dla wskaźnika NO2": -1, "Wartość indeksu dla wskaźnika SO2": None}}
    i = A.parse_index(d)
    assert i["idx"] == 2 and i["cat"] == "umiarkowany"
    assert i["per"] == {"PM10": 2, "PM2.5": 1}                       # -1 i brak = brak indeksu wskaźnika
    assert i["at"] == "2026-12-07T12:00:00+00:00"                   # czas polski (CET) → UTC


def test_parse_index_without_overall_uses_latest_pollutant_time():
    d = {"AqIndex": {"Wartość indeksu": -1, "Wartość indeksu dla wskaźnika O3": 0,
                     "Data danych źródłowych, z których policzono wartość indeksu dla wskaźnika O3": "2026-07-01 10:00:00"}}
    i = A.parse_index(d)
    assert i["idx"] is None and i["cat"] is None and i["per"] == {"O3": 0}
    assert i["at"] == "2026-07-01T08:00:00+00:00"                   # czas letni (CEST)
    assert A.parse_index({"AqIndex": None}) is None


def test_aircraft_rejects_point_outside_poland():
    from fastapi.testclient import TestClient
    from pozoga.api.main import app
    r = TestClient(app).get("/api/osint/aircraft", params={"lat": 40.0, "lon": 20.0})
    assert r.status_code == 400
