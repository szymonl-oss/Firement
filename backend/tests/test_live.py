"""Dziennik akcji na żywo: zgłoszenie w obszarze konta, widoczność i zapis tylko w obszarze, dysponowanie (status
jednostki w rejestrze tylko w stanie rzeczywistym), etapy zastępu, zamknięcie zwalnia jednostki, zdarzenia w strumieniu,
dziennik zmian spójny. Prawdziwy PostgreSQL w osobnym schemacie z własnym rejestrem sił; bez bazy — pomijane."""
from __future__ import annotations

import pytest

from pozoga import auth, db, live, team

SCHEMA = "pozoga_test_live"
PW = "tajne-haslo-123"
KOSCIERZYNA = (54.12, 17.98)          # gmi:2206011, KP PSP Kościerzyna, woj:22


@pytest.fixture()
def ldb(monkeypatch):
    from psycopg_pool import ConnectionPool
    from pozoga.config import DATABASE_URL
    try:
        with db.conn() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA}")
        from pozoga.api import area
        area.hierarchy()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy lub granic: {e}")
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=4, open=True,
                          kwargs={"options": f"-c search_path={SCHEMA},public"})
    monkeypatch.setattr(db, "_pool", pool)
    monkeypatch.setattr(auth, "_DDL_DONE", False)
    monkeypatch.setattr(team, "_DONE", False)
    monkeypatch.setattr(live, "_DONE", False)
    from pozoga.ai import store
    monkeypatch.setattr(store, "_DONE", False)          # propozycje AI w schemacie testu (nie w public)
    from pozoga import actions, casualties, ewidencja, objects, tactical
    monkeypatch.setattr(objects, "_DONE", False)
    monkeypatch.setattr(tactical, "_DONE", False)            # kolumna op_incident.tactical w schemacie testu
    monkeypatch.setattr(actions, "_DONE", False)
    monkeypatch.setattr(casualties, "_DONE", False)
    monkeypatch.setattr(ewidencja, "_DONE", False)
    from pozoga import calls
    monkeypatch.setattr(calls, "_DONE", False)               # kolejka zgłoszeń zawsze w schemacie testu — inaczej
    monkeypatch.setenv("POZOGA_AUTH", "1")
    # pakiet startowy AI przy tworzeniu zdarzenia / pilnym zgłoszeniu — włączany w test_autonomy.py
    monkeypatch.setenv("POZOGA_AUTONOMY_ON_CREATE", "0")
    # własny rejestr sił i dojazdy (cieniuje tabele publiczne)
    db.execute(f"""CREATE TABLE {SCHEMA}.ops_unit (id text PRIMARY KEY, station_id bigint, name text, kind text,
                   ksrg boolean, staff_ready int, status text DEFAULT 'gotowa', status_note text, sample boolean DEFAULT false,
                   updated_at timestamptz DEFAULT now(), geom geometry(Point, 4326));
                   CREATE TABLE {SCHEMA}.ops_equipment (unit_id text, type text, count int);
                   CREATE TABLE {SCHEMA}.station_reach (station_id bigint, h3 text, minutes real)""")
    from pozoga import readiness
    db.execute(readiness.DDL)                                   # pojazdy i zmiany w schemacie testu (nie w public)
    monkeypatch.setattr(readiness, "_DONE", True)
    monkeypatch.setitem(readiness._SCOPE, "t", 0.0)
    cell = live.locate(*KOSCIERZYNA)["h3"]
    for uid, sid, name, kind, m, eq in (("psp-1", 1, "JRG Kościerzyna", "PSP", 6.5, {"GBA": 2, "SLRt": 1}),
                                         ("osp-2", 2, "OSP Wąglikowice", "OSP", 9.0, {"GBA": 1}),
                                         ("osp-3", 3, "OSP Skorzewo", "OSP", 14.2, {"GCBA": 1})):
        db.execute(f"INSERT INTO {SCHEMA}.ops_unit (id, station_id, name, kind, geom) VALUES (%s, %s, %s, %s, "
                   "ST_SetSRID(ST_MakePoint(17.98, 54.12), 4326))", (uid, sid, name, kind))
        db.execute(f"INSERT INTO {SCHEMA}.station_reach VALUES (%s, %s, %s)", (sid, cell, m))
        for t, n in eq.items():
            db.execute(f"INSERT INTO {SCHEMA}.ops_equipment VALUES (%s, %s, %s)", (uid, t, n))
    auth.ensure()
    calls.ensure()            # … zapytania o zajęte zastępy czytałyby kolejkę ze schematu publicznego
    auth.create_user("dyz", PW, "dyzurny", "kpt. Jan Nowak", "SK KW PSP Gdańsk", "woj:22")
    auth.create_user("dyz2", PW, "dyzurny", "mł. kpt. Ewa Lis", "SK KP PSP Kościerzyna", "kppsp:1331913")
    auth.create_user("krk", PW, "dyzurny", "st. kpt. Adam Wójcik", "SK KW PSP Kraków", "woj:12")
    auth.create_user("obs", PW, "obserwator", "Anna Obserwator", None, "pl")
    auth.create_user("prew", PW, "prewencja", "kpt. Piotr Kontrola", "Wydz. KR KP PSP Kościerzyna", "kppsp:1331913")
    yield
    pool.close()
    monkeypatch.undo()
    with db.conn() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def _client(login):
    from fastapi.testclient import TestClient
    from pozoga.api.main import app
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"login": login, "password": PW}).status_code == 200
    c.headers["X-Pozoga-CSRF"] = c.cookies.get(auth.CSRF_COOKIE) or ""
    return c


def _unit_status(uid):
    return db.query_rows("SELECT status FROM ops_unit WHERE id = %s", (uid,))[0]["status"]


def _new(c, **kw):
    body = {"kind": "pozar_budynku", "lat": KOSCIERZYNA[0], "lon": KOSCIERZYNA[1], "note": "Pali się stodoła", **kw}
    r = c.post("/api/live/incidents", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_incident_lifecycle(ldb):
    a, b, krk = _client("dyz"), _client("dyz2"), _client("krk")
    inc = _new(a, priority=1)
    iid = inc["id"]
    assert inc["area_id"] == "gmi:2206011" and inc["kppsp_id"] == "kppsp:1331913" and inc["status"] == "zgłoszone"
    assert inc["title"].startswith("Pożar budynku") and inc["log"][0]["kind"] == "zgloszenie"
    # widoczność: obie konta z Pomorza widzą, Kraków nie; Kraków nie może pisać
    assert [i["id"] for i in b.get("/api/live/incidents").json()] == [iid]
    assert krk.get("/api/live/incidents").json() == []
    assert krk.post(f"/api/live/incidents/{iid}/log", json={"text": "x"}).status_code == 403
    assert _client("obs").post("/api/live/incidents", json={"kind": "inne", "lat": 54.1, "lon": 18.0}).status_code == 403
    # najbliższe: posortowane po dojeździe
    near = b.get(f"/api/live/incidents/{iid}/nearest").json()
    assert [u["id"] for u in near] == ["psp-1", "osp-2", "osp-3"] and near[0]["minutes"] == 6.5
    assert [u["id"] for u in b.get(f"/api/live/incidents/{iid}/nearest?equipment=GCBA").json()] == ["osp-3"]
    # dysponowanie → status w rejestrze, zdarzenie w toku, jednostka znika z najbliższych
    d = b.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "psp-1"}).json()
    assert d["status"] == "w toku" and d["dispatches"][0]["minutes"] == 6.5 and _unit_status("psp-1") == "w akcji"
    assert "psp-1" not in [u["id"] for u in b.get(f"/api/live/incidents/{iid}/nearest").json()]
    assert b.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "psp-1"}).status_code == 400
    inc2 = _new(a, kind="mz_drogowe")
    assert a.post(f"/api/live/incidents/{inc2['id']}/dispatch", json={"unit_id": "psp-1"}).status_code == 400
    # etapy i meldunek
    s = b.post(f"/api/live/incidents/{iid}/units/psp-1", json={"stage": "na miejscu"}).json()
    assert s["dispatches"][0]["onscene_at"] and s["dispatches"][0]["status"] == "na miejscu"
    m = a.post(f"/api/live/incidents/{iid}/log", json={"text": "Pożar opanowany, brak poszkodowanych"}).json()
    assert m["log"][-1]["text"].startswith("Pożar opanowany") and m["log"][-1]["author_name"] == "kpt. Jan Nowak"
    assert b.post(f"/api/live/incidents/{iid}/status", json={"status": "zła"}).status_code == 400
    # zakończenie zwalnia jednostki
    z = b.post(f"/api/live/incidents/{iid}/status", json={"status": "zakończone"}).json()
    assert z["closed_at"] and z["dispatches"][0]["status"] == "zakończony" and _unit_status("psp-1") == "gotowa"
    assert iid not in [i["id"] for i in b.get("/api/live/incidents").json()]
    assert iid in [i["id"] for i in b.get("/api/live/incidents?closed=1").json()]
    # strumień: zdarzenia akcji widoczne w obszarze, niewidoczne w Krakowie
    kinds = [e["kind"] for e in b.get("/api/team/events?limit=100").json()["events"]]
    assert {"incident", "dispatch", "incident_log"} <= set(kinds)
    assert not [e for e in krk.get("/api/team/events?limit=100").json()["events"] if e["kind"].startswith(("incident", "dispatch"))]
    assert auth.verify_chain()["ok"]
    acts = {r["action"] for r in db.query_rows("SELECT action FROM audit_log")}
    assert {"incident_create", "incident_dispatch", "incident_unit_stage", "incident_status", "incident_log"} <= acts


def test_exercise_does_not_touch_registry(ldb):
    a = _client("dyz")
    inc = _new(a, mode="exercise", kind="pozar_lasu")
    assert "[ĆWICZENIE]" in a.get("/api/team/events?limit=5").json()["events"][-1]["text"]
    db.execute("UPDATE ops_unit SET status = 'ograniczona' WHERE id = 'osp-2'")
    d = a.post(f"/api/live/incidents/{inc['id']}/dispatch", json={"unit_id": "osp-2"})
    assert d.status_code == 200 and _unit_status("osp-2") == "ograniczona"      # ćwiczenie: rejestr nietknięty
    real = _new(a)
    assert a.post(f"/api/live/incidents/{real['id']}/dispatch", json={"unit_id": "osp-2"}).status_code == 400
    assert a.post(f"/api/live/incidents/{real['id']}/dispatch", json={"unit_id": "psp-1"}).status_code == 200
    assert "osp-2" not in [u["id"] for u in a.get(f"/api/live/incidents/{inc['id']}/nearest").json()]


def test_validation(ldb):
    a = _client("dyz")
    assert a.post("/api/live/incidents", json={"kind": "x", "lat": 54.1, "lon": 18.0}).status_code == 400
    assert a.post("/api/live/incidents", json={"kind": "inne", "lat": 50.06, "lon": 19.94}).status_code == 403  # Kraków
    assert a.post("/api/live/incidents", json={"kind": "inne", "lat": 60.0, "lon": 18.0}).status_code == 400
    assert a.get("/api/live/incidents/999").status_code == 404


def test_ewidencja_psp(ldb):
    a = _client("dyz")
    inc = _new(a, kind="mz_drogowe")
    iid = inc["id"]
    assert inc["category"] == "MZ" and inc["ewid"]["mz_types"] == ["k"] and inc["ewid"]["size"] is None
    # zastępy jednocześnie liczone z dysponowania → MZ/L
    a.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "psp-1"})
    d = a.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "osp-2"}).json()
    assert d["ewid"]["auto"]["zastepy"] == 2 and d["ewid"]["size"]["class"] == "MZ/L"
    # ręczne parametry: 4 osoby zabrane przez ZRM → MZ/Ś; dodatkowy rodzaj „medyczne”
    r = a.post(f"/api/live/incidents/{iid}/ewid", json={"mz_types": ["k", "j"], "params": {"zrm": 4}})
    assert r.status_code == 200, r.text
    e = r.json()["ewid"]
    assert e["size"]["class"] == "MZ/Ś" and "ZRM" in e["size"]["why"] and e["label"].endswith("w transporcie drogowym, medyczne")
    assert r.json()["log"][-1]["text"].startswith("Ewidencja:") and "MZ/Ś" in r.json()["log"][-1]["text"]
    # AF wymaga podtypu; zmiana na AF czyści rodzaje MZ
    assert a.post(f"/api/live/incidents/{iid}/ewid", json={"category": "AF"}).status_code == 400
    af = a.post(f"/api/live/incidents/{iid}/ewid", json={"category": "AF", "af_type": "dobra_wiara"}).json()
    assert af["ewid"]["mz_types"] == [] and af["ewid"]["size"] is None and af["category_label"] == "AF · w dobrej wierze"
    assert a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"zrm": -1}}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"x": 1}}).status_code == 400
    # pożar: powierzchnia → P/Ś
    f = _new(a, kind="pozar_budynku")
    p = a.post(f"/api/live/incidents/{f['id']}/ewid", json={"params": {"area_m2": 120, "object_code": "208"}}).json()
    assert p["ewid"]["size"]["class"] == "P/Ś" and p["ewid"]["params"]["object_code"] == "208"
    assert _client("krk").post(f"/api/live/incidents/{iid}/ewid", json={"params": {"zrm": 1}}).status_code == 403
    assert "incident_psp" in {r["action"] for r in db.query_rows("SELECT action FROM audit_log")}


def test_dysponowanie_wg_wytycznych(ldb):
    a = _client("dyz")
    for uid, staff in (("psp-1", 6), ("osp-2", 6), ("osp-3", 5)):
        db.execute("UPDATE ops_unit SET staff_ready = %s WHERE id = %s", (staff, uid))
    db.execute("INSERT INTO ops_equipment VALUES ('osp-3', 'SRt', 1)")
    inc = _new(a, kind="mz_drogowe")
    iid = inc["id"]
    assert inc["wym"]["row"]["id"] == "MZ-2.2" and "pojedyncze osoby" in inc["wym"]["why"]
    d = a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"persons": 3}}).json()
    w = d["wym"]
    assert w["row"]["id"] == "MZ-2.3" and w["ok"] is False and w["cover"]["missing"] == {"GBA": 2, "SRt": 1}
    assert a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"row": "MZ-99"}}).status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"circ": ["kosmos"]}}).status_code == 400
    # dobór: JRG (2 GBA, 6 ratowników) + OSP Wąglikowice (ratownicy) + OSP Skorzewo (SRt) → wymagania spełnione
    r = a.post(f"/api/live/incidents/{iid}/requirements/propose")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["kind"] == "dysponowanie_wg" and p["params"]["unit_ids"] == ["psp-1", "osp-2", "osp-3"] and "MZ-2.3" in p["reason"]
    assert a.post(f"/api/ai/proposals/{p['id']}/decide", json={"accept": True}).status_code == 200
    d = a.get(f"/api/live/incidents/{iid}").json()
    assert d["wym"]["ok"] is True and len(d["dispatches"]) == 3 and all(x["staff"] for x in d["dispatches"])
    assert "wg wytycznych MZ-2.3" in d["log"][-1]["text"] or any("wg wytycznych" in x["text"] for x in d["log"])
    assert a.post(f"/api/live/incidents/{iid}/requirements/propose").status_code == 409
    # CBRNE (MZ-5.1): przypis *** — nie dysponować OSP; dysponowanie OSP ręcznie → ostrzeżenie
    a.post(f"/api/live/incidents/{iid}/status", json={"status": "zakończone"})
    c = _new(a, kind="cbrne")
    assert c["wym"]["row"]["id"] == "MZ-5.1" and c["wym"]["requirement"]["osp"] is False
    p = a.post(f"/api/live/incidents/{c['id']}/requirements/propose").json()
    assert p["params"]["unit_ids"] == ["psp-1"]
    d = a.post(f"/api/live/incidents/{c['id']}/dispatch", json={"unit_id": "osp-2"}).json()
    assert d["wym"]["osp_warnings"] and "nie dysponować OSP" in d["wym"]["osp_warnings"][0]


def test_poszkodowani_i_izz(ldb):
    a = _client("dyz")
    db.execute("UPDATE ops_unit SET staff_ready = 6, ksrg = (id <> 'osp-3')")
    inc = _new(a, kind="mz_drogowe")
    iid = inc["id"]
    a.post(f"/api/live/incidents/{iid}/dispatch", json={"unit_id": "psp-1"})
    # kreator START → kolor; dane osobowe odrzucane
    r = a.post(f"/api/live/incidents/{iid}/casualties", json={"start": {"walks": False, "breathes": True, "rr_over_30": True}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["cas"]["items"][0]["code"] == "P1" and d["cas"]["items"][0]["color"] == "czerwony"
    assert a.post(f"/api/live/incidents/{iid}/casualties", json={"name": "Jan Kowalski"}).status_code == 422
    a.post(f"/api/live/incidents/{iid}/casualties", json={"color": "czarny", "age": 70, "sex": "M"})
    a.post(f"/api/live/incidents/{iid}/casualties", json={"color": "żółty", "age": 9, "mdr_ff": True})
    cid = d["cas"]["items"][0]["id"]
    d = a.post(f"/api/live/incidents/{iid}/casualties/{cid}", json={"outcome": "zrm", "mdr_ff": True, "age": 30, "sex": "K"}).json()
    st = d["cas"]["stats"]
    assert st["p23"]["ranni"]["inne"] == 1 and st["p23"]["smiertelni"]["inne"] == 1 and st["p22"]["w_tym_strazacy"] == 2
    # poszkodowani zasilają klasę MZ i wiersz wytycznych (3 osoby → „większa liczba osób”)
    assert d["ewid"]["auto"]["fatalities"] == 1 and d["ewid"]["auto"]["zrm"] == 1 and d["wym"]["row"]["id"] == "MZ-2.3"
    assert any(t.startswith("Poszkodowany P2") for t in (l["text"] for l in d["log"]))
    # IzZ: szkic z akcji i meldunku, błędy blokują zatwierdzenie
    a.post(f"/api/live/incidents/{iid}/log", json={"text": "KDR: kpt. Jan Kowalski, dowódca JRG. Zużyto 2 m3 wody."})
    rep = a.get(f"/api/live/incidents/{iid}/report").json()
    assert rep["values"]["p14_jrg_poj"] == 1 and rep["values"]["p14_jrg_os"] == 6 and rep["origin"]["p14_jrg_os"] == "z akcji"
    assert rep["values"]["p31_kdr"] == "kpt. Jan Kowalski" and rep["origin"]["p31_kdr"] == "z meldunku (AI)"
    assert rep["values"]["p23"]["smiertelni"]["inne"] == 1 and rep["status"] == "szkic" and rep["errors"]
    assert a.post(f"/api/live/incidents/{iid}/report/approve").status_code == 400
    assert a.post(f"/api/live/incidents/{iid}/report", json={"fields": {"p29_przyczyna": "01"}}).json()["errors"]
    assert a.post(f"/api/live/incidents/{iid}/report", json={"fields": {"p22": 1}}).status_code == 400
    a.post(f"/api/live/incidents/{iid}/ewid", json={"params": {"object_code": "502"}})
    rep = a.post(f"/api/live/incidents/{iid}/report", json={"fields": {"p29_przyczyna": "34", "p29_opis": "wymuszenie pierwszeństwa",
                                                                         "p13_zgloszono": "tel", "p16_dzialania": ["10", "4"]}}).json()
    assert rep["errors"] == ["pkt 10: brak czasu zakończenia działań (zakończ zdarzenie albo wpisz czas)"]
    d = a.post(f"/api/live/incidents/{iid}/status", json={"status": "zakończone"}).json()
    assert "IzZ" in d["log"][-1]["text"]                                   # przypomnienie, zamknięcie nie zablokowane
    rep = a.post(f"/api/live/incidents/{iid}/report/approve").json()
    assert rep["status"] == "zatwierdzona" and rep["values"]["p36_sporzadzil"].startswith("kpt. Jan Nowak")
    csv = a.get(f"/api/live/incidents/{iid}/report.csv")
    assert csv.status_code == 200 and "Kierował działaniami" in csv.text and "z meldunku (AI)" in csv.text
    # zmiana po zatwierdzeniu → szkic
    assert a.post(f"/api/live/incidents/{iid}/report", json={"fields": {"p27_straty": 12}}).json()["status"] == "szkic"
    assert {"casualty_add", "report_approve"} <= {r["action"] for r in db.query_rows("SELECT action FROM audit_log")}
