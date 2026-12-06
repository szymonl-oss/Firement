import numpy as np

from pozoga.ingest.infra import KINDS, SECTORS, classify, crit, kv, sample_line


def test_kv_parses_multi_voltage():
    assert kv("400000;220000") == 400
    assert kv("110000") == 110
    assert kv(None) == 0 and kv("medium") == 0


def test_power():
    assert classify({"power": "line", "voltage": "220000"}, "way") == ["linia_wn"]
    assert classify({"power": "line", "voltage": "15000"}, "way") == []
    assert classify({"power": "substation", "voltage": "110000;15000"}, "area") == ["stacja_wn"]
    assert classify({"power": "substation", "voltage": "15000"}, "node") == []
    assert classify({"power": "generator", "generator:source": "wind"}, "node") == ["turbina_wiatrowa"]
    assert crit("stacja_wn", {"voltage": "400000"}) == 3
    assert crit("elektrownia", {"plant:source": "solar", "plant:output:electricity": "2 MW"}) == 2
    assert crit("elektrownia", {"plant:source": "coal"}) == 3


def test_roads_rail_bridges():
    assert classify({"highway": "trunk", "ref": "S8"}, "way") == ["droga_ekspresowa"]
    assert classify({"highway": "motorway", "ref": "S7"}, "way") == ["droga_ekspresowa"]
    assert classify({"highway": "motorway", "ref": "A1"}, "way") == ["autostrada"]
    assert classify({"highway": "trunk", "ref": "8"}, "way") == ["droga_krajowa"]
    assert classify({"highway": "motorway", "bridge": "yes"}, "way") == ["autostrada", "most_drogowy"]
    assert classify({"highway": "secondary", "bridge": "yes"}, "way") == ["most_drogowy"]
    assert classify({"highway": "secondary", "tunnel": "culvert"}, "way") == []
    assert classify({"railway": "rail", "bridge": "viaduct"}, "way") == ["linia_kolejowa", "most_kolejowy"]
    assert classify({"railway": "rail", "service": "siding"}, "way") == []
    assert classify({"railway": "station", "station": "subway"}, "node") == []


def test_water_and_vulnerable():
    assert classify({"man_made": "dyke"}, "way") == ["wal"]
    assert classify({"waterway": "dam"}, "way") == ["zapora"]
    assert classify({"natural": "water", "water": "reservoir"}, "area") == ["zbiornik"]
    assert classify({"natural": "water", "water": "pond"}, "area") == []
    assert classify({"amenity": "hospital", "emergency": "yes"}, "area") == ["szpital"]
    assert crit("szpital", {"emergency": "yes"}) == 3
    assert classify({"amenity": "social_facility", "social_facility": "nursing_home"}, "node") == ["dps"]
    assert classify({"man_made": "mast", "communication:mobile_phone": "yes"}, "node") == ["maszt_telekom"]
    assert classify({"man_made": "pipeline", "substance": "gas"}, "way") == ["gazociag"]


def test_registry_consistent():
    assert all(v[1] in SECTORS for v in KINDS.values())
    assert all(v[2] in ("point", "line") and 1 <= v[3] <= 3 for v in KINDS.values())


def test_sample_line_spacing():
    c = np.array([[17.0, 51.0], [17.0, 51.01]])          # ~1,11 km
    s = sample_line(c, 0.1)
    assert len(s) == 11 and abs(s[0, 1] - 51.0) < 0.001 and abs(s[-1, 1] - 51.01) < 0.001


def test_exposure_recommendation_rules():
    from datetime import date

    import pandas as pd

    import h3

    from pozoga.delta.infra_exposure import recommendations
    a, b = h3.latlng_to_cell(50.0, 17.0, 6), h3.latlng_to_cell(51.0, 18.0, 6)
    hz = pd.DataFrame([
        {"h3": a, "day": 1, "hazard": "flood", "level": 3, "reasons": ["x"], "kppsp_id": "kp1", "woj_id": "w"},
        {"h3": b, "day": 1, "hazard": "wind", "level": 3, "reasons": ["y"], "kppsp_id": "kp2", "woj_id": "w"}])
    pts = pd.DataFrame([
        # szpital w komórce powodziowej, ale poza strefą ISOK → nie liczy się; DPS w strefie → liczy się
        {"id": "n1:szpital", "kind": "szpital", "sector": "ratownictwo i zdrowie", "name": "S", "crit": 3, "lat": 50.0, "lon": 17.0, "h3": a, "isok": 0},
        {"id": "n2:dps", "kind": "dps", "sector": "obiekty wrażliwe", "name": "D", "crit": 3, "lat": 50.0, "lon": 17.0, "h3": a, "isok": 2},
        # oczyszczalnia przy wichurze — nieistotna dla tego zagrożenia
        {"id": "n3:oczyszczalnia", "kind": "oczyszczalnia", "sector": "woda", "name": "O", "crit": 2, "lat": 51.0, "lon": 18.0, "h3": b, "isok": 0}])
    lines = pd.DataFrame([{"h3": b, "kind": "linia_wn", "sector": "energetyka", "km": 12.0, "km_q1": 0.0}])
    ex = pd.DataFrame({"woj_id": ["w", "w"]}, index=[a, b])
    out = recommendations(hz, date(2026, 1, 1), {"kp1": "KP 1", "kp2": "KP 2"}, ex, data=(pts, lines))
    by = {r["area_id"]: r for r in out}
    assert [o["id"] for o in by["kp1"]["infra"]] == ["n2:dps"]
    assert by["kp2"]["infra"] == [] and by["kp2"]["evidence"]["km_linii"] == {"Linia elektroenergetyczna ≥ 110 kV": 12.0}
    assert all(r["kind"] == "infrastruktura" for r in out)
    assert by["kp1"]["level_name"] == "wysokie" and by["kp1"]["hazard_name"] and "km_linii" not in by["kp1"]["evidence"]


def test_exposure_missing_name_is_null():
    """Obiekt bez nazwy (NaN z pandas) musi dać null, nie NaN — inaczej zapis JSON do delta_reco pada."""
    from datetime import date

    import h3
    import pandas as pd

    from pozoga.delta.infra_exposure import recommendations
    a = h3.latlng_to_cell(50.0, 17.0, 6)
    hz = pd.DataFrame([{"h3": a, "day": 0, "hazard": "flood", "level": 4, "reasons": ["x"], "kppsp_id": "kp", "woj_id": "w"}])
    pts = pd.DataFrame([{"id": "n1:zapora", "kind": "zapora", "sector": "woda", "name": float("nan"), "crit": 3,
                         "lat": 50.0, "lon": 17.0, "h3": a, "isok": 3}])
    out = recommendations(hz, date(2026, 1, 1), {}, pd.DataFrame({"woj_id": ["w"]}, index=[a]),
                          data=(pts, pd.DataFrame(columns=["h3", "kind", "sector", "km", "km_q1"])))
    assert out[0]["infra"][0]["name"] is None


def test_exposure_ens_probability_is_hazard_not_failure():
    """P z ENS w komórkach z obiektami trafia do uzasadnienia z etykietą „zagrożenie, nie awaria”; bez P — brak pola."""
    from datetime import date

    import h3
    import pandas as pd

    from pozoga.delta.infra_exposure import recommendations
    a, b = h3.latlng_to_cell(50.0, 17.0, 6), h3.latlng_to_cell(50.3, 17.4, 6)
    pts = pd.DataFrame([{"id": "n1:szpital", "kind": "szpital", "sector": "ratownictwo i zdrowie", "name": "S", "crit": 3,
                         "lat": 50.0, "lon": 17.0, "h3": a, "isok": 0}])
    no_lines = pd.DataFrame(columns=["h3", "kind", "sector", "km", "km_q1"])
    ex = pd.DataFrame({"woj_id": ["w", "w"]}, index=[a, b])
    hz = pd.DataFrame([
        {"h3": a, "day": 0, "hazard": "wind", "level": 3, "reasons": ["x"], "prob": 0.62, "kppsp_id": "kp", "woj_id": "w"},
        # wyższe P, ale w komórce bez obiektów — nie może podbić wartości dla obiektów
        {"h3": b, "day": 0, "hazard": "wind", "level": 3, "reasons": ["x"], "prob": 0.95, "kppsp_id": "kp", "woj_id": "w"}])
    ev = recommendations(hz, date(2026, 1, 1), {}, ex, data=(pts, no_lines))[0]["evidence"]
    assert ev["prawdopodobienstwo"]["p_zagrozenia_max"] == 0.62
    assert "nie jest prawdopodobieństwo awarii" in ev["prawdopodobienstwo"]["opis"]
    ev = recommendations(hz.assign(prob=None), date(2026, 1, 1), {}, ex, data=(pts, no_lines))[0]["evidence"]
    assert "prawdopodobienstwo" not in ev


def test_static_infra_bucket_matches_frontend():
    # wartość policzona funkcją infraBucket() z web/src/api.ts
    from pozoga.export_static import infra_bucket
    assert infra_bucket("n1069820800:szpital") == 7
    assert all(0 <= infra_bucket(f"w{i}:linia_wn") < 16 for i in range(100))
