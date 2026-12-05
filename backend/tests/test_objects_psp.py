"""Obiekty ważne dla PSP: źródło przy każdym obiekcie, potwierdzenie w drugim źródle, jawna rozbieżność i braki."""
from __future__ import annotations

import json

import pytest

from pozoga import db, objects_psp as O

SCHEMA = "pozoga_test_obj"


@pytest.fixture()
def odb(monkeypatch):
    from psycopg_pool import ConnectionPool
    from pozoga.config import DATABASE_URL
    try:
        with db.conn() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy: {e}")
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=2, open=True,
                          kwargs={"options": f"-c search_path={SCHEMA},public"})
    monkeypatch.setattr(db, "_pool", pool)
    db.execute("""CREATE TABLE infra (id text PRIMARY KEY, osm text, kind text, sector text, name text, ref text, attrs jsonb,
                  crit int, lat float8, lon float8, isok int, t_psp float8, geom geometry(Geometry, 4326))""")
    yield
    pool.close()


def _add(id_, kind, lat, lon, osm=None, attrs=None, name=None):
    db.execute("""INSERT INTO infra (id, osm, kind, name, attrs, crit, lat, lon, geom)
                  VALUES (%s,%s,%s,%s,%s::jsonb,3,%s,%s,ST_SetSRID(ST_MakePoint(%s,%s),4326))""",
               (id_, osm, kind, name, json.dumps(attrs or {}), lat, lon, lon, lat))


def test_near_has_source_and_cross_confirmation(odb):
    _add("osm:1", "szpital", 54.350, 18.650, osm="way/1", name="Szpital A")
    _add("bdot:X:szpital", "szpital", 54.3505, 18.6505, attrs={"source": "BDOT10k", "pobrano": "2026-12-05", "kondygnacje": 5})
    _add("osm:2", "stacja_lpg", 54.352, 18.652, osm="node/2")
    _add("osm:3", "szkola", 54.40, 18.70, osm="way/3")                  # ~6 km — poza promieniem
    n = O.near(54.350, 18.650, km=1.0)
    assert n["liczba"] == 3 and n["uwaga"] == O.NOTE
    assert n["obiekty"][0]["kategoria"] == "ludzie"                       # ludzie przed materiałami
    by = {o["id"]: o for o in n["obiekty"]}
    assert by["osm:1"]["zrodlo"] == "OSM" and by["osm:1"]["potwierdzone"] == "BDOT10k"
    assert by["bdot:X:szpital"]["dane_z"] == "2026-12-05" and by["bdot:X:szpital"]["atrybuty"]["kondygnacje"] == 5
    assert "potwierdzone" not in by["osm:2"]
    assert O.near(54.350, 18.650, km=1.0, categories=["materialy"])["liczba"] == 1


def test_completeness_shows_discrepancy_and_gaps(odb):
    for i in range(10):
        _add(f"bdot:{i}:szkola", "szkola", 54.0 + i * 0.01, 18.0, attrs={"source": "BDOT10k"})
    _add("osm:s", "szkola", 54.0, 18.0, osm="way/9")
    c = O.completeness()
    r = {x["rodzaj"]: x for x in c["rodzaje"]}
    assert r["szkola"]["zrodla"] == {"BDOT10k": 10, "OSM": 1} and "rozbieżność" in r["szkola"]["rozbieznosc"]
    assert r["szkola"]["bdot_z_odpowiednikiem_osm"] == 1
    assert r["zabytek"]["zrodla"] == {} and "brak danych" in r["zabytek"]["uwaga"]
    assert "budynki" in c["jednostki"]


def test_inside_zone(odb):
    _add("osm:1", "dps", 54.350, 18.650, osm="way/1", name="DPS")
    _add("osm:2", "most_drogowy", 54.3501, 18.6501, osm="way/2")      # kategoria „dostęp” — nie liczy się w regule
    zone = {"type": "Polygon", "coordinates": [[[18.64, 54.34], [18.66, 54.34], [18.66, 54.36], [18.64, 54.36], [18.64, 54.34]]]}
    ins = O.inside(zone, ["ludzie", "materialy"])
    assert [o["id"] for o in ins] == ["osm:1"] and ins[0]["zrodlo"] == "OSM"
