"""Konta, role, obszary, CSRF, limit logowań, podpis decyzji i łańcuch dziennika zmian.

Testy działają na prawdziwym PostgreSQL, ale w osobnym schemacie (usuwanym po teście); bez bazy — pomijane."""
from __future__ import annotations

import pytest

from pozoga import auth, db

SCHEMA = "pozoga_test_auth"
PW = "tajne-haslo-123"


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
    monkeypatch.setenv("POZOGA_AUTH", "1")
    db.execute(f"""CREATE TABLE {SCHEMA}.delta_reco (id text PRIMARY KEY, issued date, scenario text NOT NULL DEFAULT '',
                   area_id text, payload jsonb, rank int)""")
    db.execute(f"""INSERT INTO {SCHEMA}.delta_reco VALUES ('2026-12-03:r1', '2026-12-03', '', 'kppsp:A', '{{}}', 1),
                                                        ('2026-12-03:r2', '2026-12-03', '', 'kppsp:B', '{{}}', 2)""")
    from pozoga.api import area
    parents = {"kppsp:A": ["woj:1"], "kppsp:B": ["woj:2"], "woj:1": [], "woj:2": []}
    monkeypatch.setattr(area, "ancestors", lambda aid: parents.get(aid, []))
    auth.ensure()
    auth.create_user("dyz", PW, "dyzurny", "kpt. Jan Nowak", "SK KW PSP Opole", "woj:1")
    auth.create_user("obs", PW, "obserwator", "Anna Obserwator", None, "pl")
    yield
    pool.close()
    monkeypatch.undo()
    with db.conn() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def _client():
    from fastapi.testclient import TestClient
    from pozoga.api.main import app
    return TestClient(app)


def _login(c, login, pw=PW):
    r = c.post("/api/auth/login", json={"login": login, "password": pw})
    return r, {"X-Pozoga-CSRF": c.cookies.get(auth.CSRF_COOKIE) or ""}


def test_password_hash_roundtrip():
    h = auth.hash_pw(PW)
    assert h.startswith("$argon2id$") and auth.verify_pw(h, PW) and not auth.verify_pw(h, PW + "x")
    with pytest.raises(ValueError):
        auth.hash_pw("krotkie")


def test_in_area_rule():
    anc = {"kppsp:A": ["woj:1"]}.get
    assert auth.in_area("pl", "kppsp:A", lambda a: anc(a) or [])
    assert auth.in_area("woj:1", "kppsp:A", lambda a: anc(a) or [])
    assert auth.in_area("kppsp:A", "kppsp:A", lambda a: anc(a) or [])
    assert not auth.in_area("kppsp:A", "woj:1", lambda a: anc(a) or [])        # niższy szczebel nie podpisze wyższego
    assert not auth.in_area("woj:2", "kppsp:A", lambda a: anc(a) or [])


def test_login_me_and_read_requires_session(tdb):
    c = _client()
    assert c.get("/api/delta/quality").status_code == 401
    assert c.get("/api/auth/me").json()["user"] is None
    r, _ = _login(c, "dyz", "zle-haslo-xyz")
    assert r.status_code == 401
    r, _ = _login(c, "dyz")
    assert r.status_code == 200 and r.json()["user"]["role"] == "dyzurny"
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
    me = c.get("/api/auth/me").json()["user"]
    assert me["login"] == "dyz" and "reco" in me["perms"] and "users" not in me["perms"]
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").json()["user"] is None


def test_reco_status_signed_by_account_and_scoped(tdb):
    c = _client()
    _, h = _login(c, "dyz")
    assert c.post("/api/delta/recommendations/2026-12-03:r1/status", json={"status": "przyjęta"}).status_code == 403  # brak CSRF
    r = c.post("/api/delta/recommendations/2026-12-03:r1/status", json={"status": "przyjęta", "author": "ktoś inny"}, headers=h)
    assert r.status_code == 200, r.text
    row = db.query_rows("SELECT author, user_id FROM delta_reco_log WHERE reco_id = '2026-12-03:r1'")[0]
    assert row["author"] == "kpt. Jan Nowak, SK KW PSP Opole" and row["user_id"] is not None     # podpis z konta, nie z formularza
    r = c.post("/api/delta/recommendations/2026-12-03:r2/status", json={"status": "przyjęta"}, headers=h)
    assert r.status_code == 403 and "obszaru" in r.json()["detail"]                              # poza obszarem konta
    c2 = _client()
    _, h2 = _login(c2, "obs")
    assert c2.post("/api/delta/recommendations/2026-12-03:r1/status", json={"status": "odrzucona"}, headers=h2).status_code == 403


def test_login_rate_limit(tdb):
    c = _client()
    for _ in range(auth.FAIL_MAX):
        assert _login(c, "dyz", "zle-haslo-xyz")[0].status_code == 401
    r, _ = _login(c, "dyz")                                       # poprawne hasło, ale limit prób wyczerpany
    assert r.status_code == 401 and "Zbyt wiele" in r.json()["detail"]


def test_audit_chain_detects_tampering(tdb):
    c = _client()
    _, h = _login(c, "dyz")
    c.post("/api/delta/recommendations/2026-12-03:r1/status", json={"status": "zrealizowana", "comment": "zastęp w drodze"}, headers=h).raise_for_status()
    log = c.get("/api/auth/audit").json()
    assert log["chain"]["ok"] and log["chain"]["entries"] >= 2
    acts = [r["action"] for r in log["rows"]]
    assert "reco_status" in acts and "login" in acts
    db.execute("UPDATE audit_log SET payload = '{\"status\": \"odrzucona\"}' WHERE action = 'reco_status'")
    v = auth.verify_chain()
    assert not v["ok"] and v["reason"] == "treść wpisu zmieniona"
    db.execute("DELETE FROM audit_log WHERE id = (SELECT min(id) FROM audit_log)")
    assert not auth.verify_chain()["ok"]


def test_auth_off_keeps_dev_mode(tdb, monkeypatch):
    monkeypatch.setenv("POZOGA_AUTH", "0")
    c = _client()
    assert c.get("/api/auth/me").json() == {"auth": False, "user": None}
    r = c.post("/api/delta/recommendations/2026-12-03:r2/status", json={"status": "przyjęta", "author": "dyżurny SK"})
    assert r.status_code == 200
    assert db.query_rows("SELECT author FROM delta_reco_log WHERE reco_id = '2026-12-03:r2'")[0]["author"] == "dyżurny SK"
