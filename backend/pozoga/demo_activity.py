"""Przykładowa aktywność kont demo w bieżącym wydaniu Delty — do wersji demonstracyjnej (lokalnie i w codziennym
potoku demo). Przechodzi przez prawdziwe API (TestClient, sesje kont demo), więc decyzje, przydziały, komentarze,
przekazanie dyżuru i statusy sił trafiają do dziennika zmian (łańcuch sha256) i strumienia zdarzeń jak w instalacji.

Konta demo bez znanych haseł: brakujące konto jest zakładane z losowym hasłem, którego nikt nie zna (nie jest
wypisywane ani zapisywane) — do logowania służy jednorazowa sesja utworzona tu bezpośrednio w bazie.

    python -m pozoga.demo_activity [--reset]     # --reset: czyści dziennik zmian i dane zespołu przed odtworzeniem
"""
from __future__ import annotations

import argparse
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from . import auth, db, team

log = logging.getLogger(__name__)
AREA = "woj:22"                         # pomorskie — dyżur SK KW PSP Gdańsk
UNIT = "psp-13421604346"                # JRG 2 Gdańsk (rejestr przykładowy)
ACCOUNTS = [  # login, rola, nazwa, jednostka, obszar
    ("admin.demo", "admin", "Administrator (konto demo)", "KG PSP — CKR", "pl"),
    ("dyz.gdansk", "dyzurny", "mł. kpt. Anna Wiśniewska (konto demo)", "SK KW PSP Gdańsk", AREA),
    ("dyz2.gdansk", "dyzurny", "mł. kpt. Ewa Lis (konto demo)", "SK KW PSP Gdańsk", AREA),
    ("analityk.demo", "analityk", "Piotr Zieliński (konto demo)", "Wydział analiz KW PSP", "pl"),
    ("obserwator.demo", "obserwator", "Obserwator (konto demo)", "Urząd Wojewódzki — CZK", "pl"),
]


def ensure_accounts() -> None:
    auth.ensure()
    have = {u["login"] for u in auth.list_users()}
    for login, role, name, unit, area in ACCOUNTS:
        if login not in have:
            auth.create_user(login, secrets.token_urlsafe(24), role, name, unit, area)
        else:
            db.execute("UPDATE app_user SET display_name = %s, unit = %s, role = %s, area_id = %s WHERE login = %s",
                       (name, unit, role, area, login))


_TOKENS: list[str] = []


def _client(login: str):
    """TestClient z jednorazową sesją konta (bez hasła) i tokenem CSRF."""
    from fastapi.testclient import TestClient
    from .api.main import app
    uid = db.query_rows("SELECT id FROM app_user WHERE login = %s", (login,))[0]["id"]
    tok = secrets.token_urlsafe(32)
    _TOKENS.append(auth._th(tok))
    db.execute("INSERT INTO app_session (token_hash, user_id, expires) VALUES (%s, %s, %s)",
               (auth._th(tok), uid, datetime.now(timezone.utc) + timedelta(minutes=30)))
    c = TestClient(app, base_url="https://demo.local")
    csrf = secrets.token_urlsafe(16)
    c.cookies.set(auth.COOKIE, tok)
    c.cookies.set(auth.CSRF_COOKIE, csrf)
    c.headers[auth.CSRF_HEADER] = csrf
    return c


def _ok(r):
    if r.status_code >= 400:
        log.warning("%s %s → %s %s", r.request.method, r.request.url.path, r.status_code, r.text[:200])
    return r


def reset() -> None:
    """Czyści dziennik zmian i dane zespołu (tylko instancja demonstracyjna!)."""
    team.ensure()
    db.execute("TRUNCATE audit_log, reco_assign, reco_comment, team_event, shift_handover RESTART IDENTITY")
    db.execute("UPDATE app_user SET events_seen_id = 0")
    db.execute("""DELETE FROM delta_reco_log WHERE scenario = '' AND issued = (SELECT max(issued) FROM delta_reco WHERE scenario = '')""")


def run(do_reset: bool = False) -> dict:
    os.environ["POZOGA_AUTH"] = "1"
    ensure_accounts()
    team.ensure()
    if do_reset:
        reset()
    d, e, an, adm = (_client(x) for x in ("dyz.gdansk", "dyz2.gdansk", "analityk.demo", "admin.demo"))
    recs = [r for r in d.get("/api/delta/recommendations", params={"scope": AREA}).json() if r.get("area_id")]
    log.info("Aktywność demo: %d rekomendacji w %s", len(recs), AREA)
    rid = lambda i: recs[i]["id"] if len(recs) > i else None          # noqa: E731
    st = lambda c, i, s, m: rid(i) and _ok(c.post(f"/api/delta/recommendations/{rid(i)}/status",   # noqa: E731
                                                     json={"status": s, "comment": m}))
    tm = lambda c, i, what, body: rid(i) and _ok(c.post(f"/api/team/reco/{rid(i)}/{what}", json=body))   # noqa: E731

    # zmiana dzienna (Anna Wiśniewska)
    st(d, 0, "zrealizowana", "zastęp JRG 2 Gdańsk w gotowości, sprzęt do wypompowywania wody sprawdzony")
    st(d, 1, "odrzucona", "obszar poza zlewnią, IMGW nie potwierdza opadu")
    _ok(d.post(f"/api/delta/units/{UNIT}/status", json={"status": "w akcji", "note": "wypompowywanie wody, ul. Kartuska"}))
    tm(d, 2, "assign", {"login": "dyz2.gdansk", "note": "prowadzisz do końca doby"})
    tm(an, 2, "comment", {"body": "Opad obserwowany w rejonie: 12 mm / 3 h (radar + posterunki), bez wzrostu na wodowskazach. "
                                  "@dyz.gdansk do obserwacji, bez eskalacji."})
    st(e, 2, "przyjęta", "OSP w gotowości")
    tm(e, 2, "comment", {"body": "@dyz.gdansk OSP potwierdziła gotowość, sprzęt do wypompowywania na miejscu."})
    tm(d, 3, "assign", {"login": "dyz.gdansk"})
    tm(d, 3, "comment", {"body": "Biorę, kontakt z PCZK po 20:00."})
    time.sleep(0.5)
    _ok(d.post(f"/api/delta/units/{UNIT}/status", json={"status": "gotowa", "note": "powrót do JRG"}))
    # przekazanie dyżuru i przejęcie
    h = _ok(d.post("/api/team/handover", json={"area_id": AREA, "note": "Podtopienia do obserwacji; zadanie przydzielone Ewie "
                                                                       "w toku, JRG 2 wróciła do gotowości. Kontakt z PCZK po 20:00 — otwarte."}))
    if h.status_code == 200:
        _ok(e.post(f"/api/team/handover/{h.json()['id']}/ack", json={"note": "Przejmuję, bez uwag."}))
    # zmiana nocna
    tm(e, 4, "assign", {"login": "dyz2.gdansk"})
    # administrator: zmiana konta (dziennik)
    _ok(adm.patch("/api/auth/users/obserwator.demo", json={"active": False}))
    _ok(adm.patch("/api/auth/users/obserwator.demo", json={"active": True}))
    db.execute("DELETE FROM app_session WHERE token_hash = ANY(%s)", (_TOKENS,))
    out = {"recs": len(recs), "events": team.last_event_id(), "audit": auth.verify_chain()}
    log.info("Aktywność demo: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m pozoga.demo_activity")
    ap.add_argument("--reset", action="store_true")
    print(run(ap.parse_args().reset))
