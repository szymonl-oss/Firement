"""Pogoda w punkcie: obserwacja przed prognozą, wiek i odległość pomiaru, etykiety braków, korekta tylko z danych."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pozoga import db
from pozoga.weather import obs as OBS
from pozoga.weather import point as WP
from pozoga.weather import verify_point as V

SCHEMA = "pozoga_test_wx"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
P = (54.35, 18.65)        # punkt zdarzenia


@pytest.fixture()
def wdb(monkeypatch):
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
    OBS.ensure()
    db.execute(V.DDL)
    yield
    pool.close()


def _fc_rows(wind_kmh=20.0, gust_kmh=40.0, temp=5.0, run=NOW - timedelta(hours=3)):
    rows = []
    for lead in range(0, 10):
        rows.append({"lead_h": lead, "valid": (run + timedelta(hours=lead)).isoformat(), "gust_kmh": gust_kmh if lead else None,
                     "wind_kmh": wind_kmh, "wdir": 270, "temp": temp, "rh": 80, "precip": 0.0, "precip_h": 1})
    return {"model": "icon-d2", "label": "ICON-D2 (DWD, 2,2 km)", "run": run.isoformat(), "cell_km": 1.0, "rows": rows}


def test_tele_keeps_time_of_each_field(wdb):
    items = [{"kod_stacji": "1", "nazwa_stacji": "A", "lat": "54.36", "lon": "18.66", "wysokosc_npm": "10",
              "opad_10min": "0.2", "opad_10min_data": "2026-12-05 11:50:00",
              "wiatr_poryw_10min": "25", "wiatr_poryw_10min_data": "2026-11-28 09:00:00",     # poryw sprzed tygodnia
              "wiatr_srednia_predkosc": "5", "wiatr_srednia_predkosc_data": "2026-12-05 11:50:00"}]
    st, vals = OBS.from_tele(items)
    t = {f: ts for _, f, ts, _ in vals}
    assert t["gust"] == datetime(2026, 11, 28, 9, tzinfo=timezone.utc)      # prawdziwy czas pola, nie czas zapytania
    OBS.store("imgw_tele", st, vals)
    n = OBS.nearest(*P, now=NOW, max_age_min=180)
    assert n and "gust" not in n[0]["values"] and n[0]["values"]["wind"]["age_min"] == 10   # stary poryw nie udaje bieżącego


def test_far_or_old_observation_is_labelled_not_used(wdb, monkeypatch):
    far = (P[0] + 0.4, P[1])            # ~44 km
    OBS.store("imgw_synop", [{"id": "s1", "name": "Daleka", "lat": far[0], "lon": far[1]}],
              [("s1", "wind", NOW - timedelta(minutes=10), 5.0), ("s1", "wdir", NOW - timedelta(minutes=10), 270.0)])
    OBS.store("imgw_tele", [{"id": "t1", "name": "Bliska", "lat": P[0] + 0.01, "lon": P[1]}],
              [("t1", "temp", NOW - timedelta(minutes=90), 3.0)])       # blisko, ale pomiar sprzed 1,5 h
    from pozoga.ingest import dwd_icon
    monkeypatch.setattr(dwd_icon, "series", lambda lat, lon, g=None: None)
    p = WP.point(*P, now=NOW)
    assert p["now"]["wind"]["near"] is False and p["now"]["wind"]["label"] == "brak bliskiej obserwacji"
    assert p["now"]["temp"]["near"] is False
    assert "brak bliskiej obserwacji" in p["labels"]
    assert "brak prognozy ICON (DWD) na serwerze" in p["labels"]
    assert not p["forecast"]["rows"] and p["usable_for_auto"] is False
    assert "brak bliskiej obserwacji wiatru" in WP.brief(p)


def test_correction_only_with_enough_pairs_and_raw_kept(wdb, monkeypatch):
    from pozoga.ingest import dwd_icon
    monkeypatch.setattr(dwd_icon, "series", lambda lat, lon, g=None: _fc_rows())
    p = WP.point(*P, now=NOW, hours=6)
    r = p["forecast"]["rows"][1]
    assert r["value"]["wind"] == r["raw"]["wind"] == 20                  # brak par → brak korekty
    assert any(x.startswith("bez korekty błędu") for x in p["labels"])
    # 30 par z obciążeniem +2 m/s (prognoza zawyża wiatr) na stacji 10 km od punktu
    OBS.store("imgw_synop", [{"id": "s2", "name": "Okolica", "lat": P[0] + 0.09, "lon": P[1]}], [])
    db.execute("""INSERT INTO wx_skill VALUES (%s,'icon-d2','wind',0,6,'imgw_synop','s2',30,2.0,2.0)""", (NOW.date(),))
    db.execute("""INSERT INTO wx_skill VALUES (%s,'icon-d2','wind',7,12,'imgw_synop','s2',30,2.0,2.0)""", (NOW.date(),))
    p = WP.point(*P, now=NOW, hours=6)
    r = p["forecast"]["rows"][4]
    assert r["raw"]["wind"] == 20 and r["value"]["wind"] == round(20 - 2.0 * 3.6)
    assert p["skill"]["wind_3"]["mae"] == pytest.approx(7.2)


def test_stale_run_not_for_auto(wdb, monkeypatch):
    from pozoga.ingest import dwd_icon
    monkeypatch.setattr(dwd_icon, "series", lambda lat, lon, g=None: _fc_rows(run=NOW - timedelta(hours=20)))
    p = WP.point(*P, now=NOW, hours=6)
    assert p["usable_for_auto"] is False and any("prognoza nieaktualna" in x for x in p["labels"])


def test_verification_gust_is_hour_max(wdb):
    st = [{"id": "t1", "name": "A", "lat": 54.0, "lon": 18.0}]
    valid = datetime(2026, 12, 4, 13, tzinfo=timezone.utc)
    vals = [("t1", "gust", valid - timedelta(minutes=m), g) for m, g in ((50, 8.0), (40, 7.0), (30, 12.0), (20, 6.0), (0, 9.0))]
    vals += [("t1", "gust", valid - timedelta(minutes=70), 30.0)]        # poza godziną przed terminem — nie liczy się
    vals += [("t1", "wind", valid, 4.0)]
    OBS.store("imgw_tele", st, vals)
    db.execute("""INSERT INTO wx_fc VALUES ('icon-d2', %s, 'imgw_tele', 't1', 3, %s, 14.0, 5.0, 270, NULL, NULL, NULL)""",
               (valid - timedelta(hours=3), valid))
    pr = V.pairs(valid.date())
    g = pr[pr.field == "gust"].iloc[0]
    assert g.ob == 12.0 and g.fc == 14.0
    assert V.verify_day(valid.date()) >= 2
    rows = {(r["field"]): r for r in V.summary(days=3650)}
    assert rows["gust"]["bias"] == pytest.approx(2.0) and rows["wind"]["mae"] == pytest.approx(1.0)


def test_verification_needs_full_hour_and_nearest_instant(wdb):
    """Poryw z < 5 pomiarów w godzinie nie jest weryfikowany; wiatr chwilowy z pomiaru ±10 min od terminu."""
    st = [{"id": "t2", "name": "B", "lat": 54.0, "lon": 18.0}]
    valid = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
    vals = [("t2", "gust", valid - timedelta(minutes=m), 20.0) for m in (40, 10)]   # 2 pomiary — za mało
    vals += [("t2", "wind", valid + timedelta(minutes=7), 6.0), ("t2", "wind", valid - timedelta(minutes=20), 1.0)]
    OBS.store("imgw_tele", st, vals)
    db.execute("""INSERT INTO wx_fc VALUES ('icon-d2', %s, 'imgw_tele', 't2', 3, %s, 14.0, 5.0, 270, NULL, NULL, NULL)""",
               (valid - timedelta(hours=3), valid))
    pr = V.pairs(valid.date())
    pr = pr[pr.station == "t2"]
    assert pr[pr.field == "gust"].empty
    w = pr[pr.field == "wind"].iloc[0]
    assert w.ob == 6.0 and w.fc == 5.0


def test_synop_bez_tabeli_stacji_bierze_wspolrzedne_z_pliku(monkeypatch):
    """Potok wx-hourly nie ma tabeli weather_point — synop nie może wtedy przepaść (0 pomiarów)."""
    from pozoga.weather import obs as O

    def no_table(*a, **k):
        raise RuntimeError("relation weather_point does not exist")
    monkeypatch.setattr(O.db, "query_rows", no_table)
    item = {"id_stacji": "12155", "stacja": "Gdańsk", "data_pomiaru": "2026-12-06", "godzina_pomiaru": "12",
            "temperatura": "1.5", "predkosc_wiatru": "4", "kierunek_wiatru": "250", "wilgotnosc_wzgledna": "88",
            "suma_opadu": ""}
    st, vals = O.from_synop([item, {**item, "id_stacji": "99999"}])
    assert [s["id"] for s in st] == ["12155"] and 54 < st[0]["lat"] < 55
    assert {f for _, f, _, _ in vals} == {"temp", "wind", "wdir", "rh"}   # pusty opad pominięty, nie zero
