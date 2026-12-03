"""Praca zespołowa: przydział (obszar, rola), komentarze z wzmiankami, skrzynka, SSE z filtrem obszaru i dogonieniem
po Last-Event-ID, przekazanie dyżuru z potwierdzeniem — każdy zapis w dzienniku zmian, łańcuch spójny.

Prawdziwy PostgreSQL w osobnym schemacie (jak test_auth); bez bazy — pomijane."""
from __future__ import annotations

import json

import pytest

from pozoga import auth, db, team

SCHEMA = "pozoga_test_team"
PW = "tajne-haslo-123"
R1, R2 = "2026-12-03:r1", "2026-12-03:r2"


@pytest.fixture()
def tdb(monkeypatch):
    from psycopg_pool import ConnectionPool
    from pozoga.config import DATABASE_URL
    try:
        with db.conn() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"brak bazy: {e}")
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=4, open=True,
                          kwargs={"options": f"-c search_path={SCHEMA},public"})
    monkeypatch.setattr(db, "_pool", pool)
    monkeypatch.setattr(auth, "_DDL_DONE", False)
    monkeypatch.setattr(team, "_DONE", False)
    monkeypatch.setenv("POZOGA_AUTH", "1")
    db.execute(f"""CREATE TABLE {SCHEMA}.delta_reco (id text PRIMARY KEY, issued date, scenario text NOT NULL DEFAULT '',
                   area_id text, payload jsonb, rank int, level int)""")
    for rid, a, t in ((R1, "kppsp:A", "Podtopienia — Opole"), (R2, "kppsp:B", "Wichura — Kraków")):
        db.execute(f"INSERT INTO {SCHEMA}.delta_reco VALUES (%s, '2026-12-03', '', %s, %s, 1, 3)",
                   (rid, a, json.dumps({"id": rid, "title": t, "area_id": a, "level": 3})))
    from pozoga.api import area
    parents = {"kppsp:A": ["woj:1"], "kppsp:B": ["woj:2"], "woj:1": [], "woj:2": []}
    monkeypatch.setattr(area, "ancestors", lambda aid: parents.get(aid, []))
    auth.ensure()
    auth.create_user("dyz", PW, "dyzurny", "kpt. Jan Nowak", "SK KW PSP Opole", "woj:1")
    auth.create_user("dyz2", PW, "dyzurny", "mł. kpt. Ewa Lis", "SK KW PSP Opole", "woj:1")
    auth.create_user("krk", PW, "dyzurny", "st. kpt. Adam Wójcik", "SK KW PSP Kraków", "woj:2")
    auth.create_user("ana", PW, "analityk", "Ola Analityk", None, "woj:1")
    auth.create_user("obs", PW, "obserwator", "Anna Obserwator", None, "pl")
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


def _sse(c, **params):
    with c.stream("GET", "/api/team/stream", params={"once": 1, **params.pop("q", {})}, headers=params) as r:
        body = "".join(r.iter_text())
    return [json.loads(b.split("data: ", 1)[1]) for b in body.split("\n\n") if b.startswith("id: ")]


def test_assign_rules_and_inbox(tdb):
    dyz = _client("dyz")
    assert dyz.post(f"/api/team/reco/{R2}/assign", json={"login": "dyz2"}).status_code == 403   # zadanie spoza obszaru
    r = dyz.post(f"/api/team/reco/{R1}/assign", json={"login": "krk"})
    assert r.status_code == 403 and "obszar" in r.json()["detail"]                              # wykonawca spoza obszaru
    assert dyz.post(f"/api/team/reco/{R1}/assign", json={"login": "ana"}).status_code == 403     # analityk nie podpisze
    r = dyz.post(f"/api/team/reco/{R1}/assign", json={"login": "dyz2", "note": "Ty prowadzisz"})
    assert r.status_code == 200 and r.json()["assignee"]["login"] == "dyz2"
    assert _client("ana").post(f"/api/team/reco/{R1}/assign", json={"login": "dyz"}).status_code == 403
    th = dyz.get(f"/api/team/reco/{R1}/thread").json()
    assert th["assignee"]["display_name"] == "mł. kpt. Ewa Lis"
    assert {x["login"] for x in th["assignable"]} == {"dyz", "dyz2"}                             # bez krk, ana, obs
    ib = _client("dyz2").get("/api/team/inbox").json()
    assert [m["reco_id"] for m in ib["mine"]] == [R1] and ib["unread"] >= 1
    assert any("przydziela Ci" in e["text"] for e in ib["events"])
    assert not any("przydziela Ci" in e["text"] for e in _client("dyz").get("/api/team/inbox").json()["events"])


def test_comments_mentions_and_roles(tdb):
    ana = _client("ana")
    r = ana.post(f"/api/team/reco/{R1}/comment", json={"body": "Radar pokazuje 35 mm/3 h, @dyz sprawdź KP Nysa. @nikt"})
    assert r.status_code == 200 and r.json()["mentions"] == ["dyz"] and len(r.json()["comments"]) == 1
    assert _client("obs").post(f"/api/team/reco/{R1}/comment", json={"body": "x"}).status_code == 403   # obserwator
    assert ana.post(f"/api/team/reco/{R2}/comment", json={"body": "x"}).status_code == 403             # poza obszarem
    dyz = _client("dyz")
    ib = dyz.get("/api/team/inbox").json()
    m = [e for e in ib["events"] if e["kind"] == "mention"]
    assert len(m) == 1 and "Ola Analityk wspomina Cię" in m[0]["text"]
    assert ib["unread"] == 2                                                                   # komentarz + wzmianka
    assert dyz.post("/api/team/seen", json={"upto": max(e["id"] for e in ib["events"])}).status_code == 200
    assert dyz.get("/api/team/inbox").json()["unread"] == 0
    assert not any(e["kind"] == "mention" for e in _client("dyz2").get("/api/team/inbox").json()["events"])


def test_sse_area_filter_and_catch_up(tdb):
    _client("dyz").post(f"/api/team/reco/{R1}/comment", json={"body": "Opole: pierwszy"})
    _client("krk").post(f"/api/team/reco/{R2}/comment", json={"body": "Kraków: drugi"})
    team.emit("issue", "Nowe wydanie", None)
    dyz2 = _client("dyz2")
    ev = _sse(dyz2, q={"after": 0})
    texts = [e["text"] for e in ev]
    assert any("Opole: pierwszy" in t for t in texts) and not any("Kraków" in t for t in texts)
    assert texts[-1] == "Nowe wydanie"                                                         # bez obszaru — dla wszystkich
    first = ev[0]["id"]
    again = _sse(dyz2, **{"Last-Event-ID": str(first)})                                        # dogonienie po zerwaniu
    assert [e["id"] for e in again] == [e["id"] for e in ev[1:]]
    assert len(_sse(_client("obs"), q={"after": 0})) == 3                                      # obszar „pl” widzi wszystko


def _scoped(monkeypatch):
    from pozoga.api import area
    monkeypatch.setattr(area, "scoped_recommendations",
                        lambda scope, scn, issued, limit=300: [{"id": R1, "title": "Podtopienia — Opole", "level": 3}])


def test_reco_status_and_handover_chain(tdb, monkeypatch):
    _scoped(monkeypatch)
    dyz, dyz2 = _client("dyz"), _client("dyz2")
    assert dyz.post(f"/api/delta/recommendations/{R1}/status", json={"status": "przyjęta"}).status_code == 200
    ev = dyz2.get("/api/team/events").json()["events"]
    assert any(e["kind"] == "reco_status" and "przyjęta — Podtopienia — Opole" in e["text"] for e in ev)
    dyz.post(f"/api/team/reco/{R1}/assign", json={"login": "dyz2"})
    assert _client("krk").post("/api/team/handover", json={"area_id": "woj:1"}).status_code == 403
    h = dyz.post("/api/team/handover", json={"area_id": "woj:1", "note": "Spokojnie, Nysa do obserwacji"})
    assert h.status_code == 200, h.text
    h = h.json()
    actions = [e["action"] for e in h["events"]]
    assert "reco_status" in actions and "reco_assign" in actions
    assert h["open"][0]["assignee"] == "mł. kpt. Ewa Lis" and h["open_unassigned"] == 0
    assert dyz.post(f"/api/team/handover/{h['id']}/ack", json={}).status_code == 409           # przekazujący nie potwierdza
    r = dyz2.post(f"/api/team/handover/{h['id']}/ack", json={"note": "Przejmuję"})
    assert r.status_code == 200 and r.json()["ack_name"] == "mł. kpt. Ewa Lis"
    assert dyz2.post(f"/api/team/handover/{h['id']}/ack", json={}).status_code == 409          # drugi raz — nie
    lst = dyz.get("/api/team/handover/woj:1").json()
    assert lst["handovers"][0]["ack_note"] == "Przejmuję" and lst["draft"]["events"] == []      # nowe okno od przekazania
    log = [r["action"] for r in auth.log_rows(limit=50)]
    assert {"handover", "handover_ack", "reco_assign", "reco_status"} <= set(log)
    assert auth.verify_chain()["ok"]


def test_board_columns(tdb, monkeypatch):
    _scoped(monkeypatch)
    dyz = _client("dyz")
    dyz.post(f"/api/team/reco/{R1}/assign", json={"login": "dyz"})
    dyz.post(f"/api/team/reco/{R1}/comment", json={"body": "jadę"})
    b = dyz.get("/api/team/board/woj:1").json()
    assert b["counts"] == {"nowa": 1}
    card = b["columns"]["nowa"][0]
    assert card["assignee"]["login"] == "dyz" and card["comments"] == 1
