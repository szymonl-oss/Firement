"""Konta, role, obszary i dziennik zmian (łańcuch sha256).

- Hasła: argon2id (argon2-cffi). Kont nie da się założyć przez API bez roli `admin`; pierwsze konto — CLI.
- Sesja: losowy token w ciasteczku HttpOnly `pozoga_session` (SameSite=Strict), w bazie tylko jego sha256; ważność
  12 h, przesuwana przy użyciu. Ochrona CSRF: drugie ciasteczko `pozoga_csrf` (czytelne dla strony) musi zgadzać się
  z nagłówkiem `X-Pozoga-CSRF` przy każdym zapisie (double-submit).
- Role: admin (konta, cały kraj) · dyzurny (dyżurny SK KM/KW PSP: podpis decyzji w swoim obszarze, siły i środki,
  przeliczenie) · analityk (uwagi do obiektów, subskrypcje) · obserwator (odczyt).
- Obszar konta: identyfikator z /api/area (`pl`, `woj:…`, `kppsp:…`, `pow:…`). Decyzję o rekomendacji może podpisać
  dyżurny, którego obszar to obszar rekomendacji albo obszar nadrzędny.
- Dziennik zmian `audit_log`: każdy zapis, logowanie i wylogowanie; każdy wiersz zawiera sha256 poprzedniego —
  edycja lub usunięcie wiersza wstecz rozrywa łańcuch (`verify_chain`).
- POZOGA_AUTH=0 — tryb deweloperski i eksport demo: bez logowania, zapisy jak dawniej (autor z formularza).

CLI: python -m pozoga.auth add-user LOGIN --role dyzurny --name "kpt. Jan Nowak" --unit "SK KW PSP Opole" --area woj:16
     python -m pozoga.auth passwd LOGIN | disable LOGIN | list | verify-audit
"""
from __future__ import annotations

import argparse
import contextvars
import getpass
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timedelta, timezone

from . import db

ROLES = {"admin": "administrator", "dyzurny": "dyżurny SK", "analityk": "analityk", "obserwator": "obserwator",
         "prewencja": "prewencja (czynności kontrolno-rozpoznawcze)",
         "asystent": "Asystent AI"}         # asystent: tylko propozycje i komentarze — niczego nie zatwierdza
PERMS = {                      # uprawnienie → role
    "reco": {"admin", "dyzurny"},
    "units": {"admin", "dyzurny"},
    "run": {"admin", "dyzurny"},
    "feedback": {"admin", "dyzurny", "analityk"},
    "subscriptions": {"admin", "dyzurny", "analityk"},
    "users": {"admin"},
    "audit": {"admin", "dyzurny"},
    "live": {"admin", "dyzurny"},                     # zgłoszenia, meldunki, dysponowanie, decyzje o propozycjach AI
    "propose": {"asystent"},                          # propozycje AI (wykonuje je dopiero człowiek z uprawnieniem)
    "ai": {"admin", "dyzurny", "analityk", "obserwator", "prewencja"},   # rozmowa z asystentem
    "objects": {"admin", "prewencja"},                # karty obiektów i czynności kontrolno-rozpoznawcze (dyżurny czyta)
}
SESSION_H = 12
FAIL_MAX, FAIL_MIN = 5, 15
COOKIE, CSRF_COOKIE, CSRF_HEADER = "pozoga_session", "pozoga_csrf", "x-pozoga-csrf"
GENESIS = "0" * 64
DDL = """
CREATE TABLE IF NOT EXISTS app_user (id serial PRIMARY KEY, login text UNIQUE NOT NULL, pwd_hash text NOT NULL,
  display_name text NOT NULL, unit text, role text NOT NULL, area_id text NOT NULL DEFAULT 'pl',
  active boolean NOT NULL DEFAULT true, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS app_session (token_hash text PRIMARY KEY, user_id int NOT NULL REFERENCES app_user(id),
  expires timestamptz NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS audit_log (id bigserial PRIMARY KEY, ts timestamptz NOT NULL, user_id int, login text,
  action text NOT NULL, object_type text, object_id text, area_id text, payload jsonb, ip text,
  prev_hash text NOT NULL, hash text NOT NULL);
CREATE INDEX IF NOT EXISTS audit_log_obj ON audit_log (object_type, object_id);
CREATE INDEX IF NOT EXISTS audit_log_action ON audit_log (action, ts);
ALTER TABLE delta_reco_log ADD COLUMN IF NOT EXISTS user_id int;
"""
_DDL_DONE = False
_user: contextvars.ContextVar[dict | None] = contextvars.ContextVar("pozoga_user", default=None)
_ip: contextvars.ContextVar[str | None] = contextvars.ContextVar("pozoga_ip", default=None)


def enabled() -> bool:
    return os.environ.get("POZOGA_AUTH", "1") != "0"


def ensure() -> None:
    global _DDL_DONE
    if not _DDL_DONE:
        from .delta import actions
        db.execute(actions.DDL)
        db.execute(DDL)
        _DDL_DONE = True


# ------------------------------------------------------------------ hasła
def _ph():
    from argon2 import PasswordHasher
    return PasswordHasher()          # argon2id, parametry domyślne biblioteki (RFC 9106, profil niskopamięciowy)


def hash_pw(pw: str) -> str:
    if len(pw) < 10:
        raise ValueError("hasło: co najmniej 10 znaków")
    return _ph().hash(pw)


def verify_pw(h: str, pw: str) -> bool:
    from argon2.exceptions import InvalidHashError, VerificationError
    try:
        return _ph().verify(h, pw)
    except (VerificationError, InvalidHashError):
        return False


_DUMMY = None


def _dummy_hash() -> str:
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = _ph().hash(secrets.token_hex(16))
    return _DUMMY


# ------------------------------------------------------------------ konta
def public(u: dict | None) -> dict | None:
    if not u:
        return None
    return {"id": u["id"], "login": u["login"], "name": u["display_name"], "unit": u.get("unit"), "role": u["role"],
            "role_label": ROLES.get(u["role"], u["role"]), "area_id": u["area_id"],
            "perms": sorted(p for p, r in PERMS.items() if u["role"] in r)}


def create_user(login: str, password: str, role: str, name: str, unit: str | None = None, area_id: str = "pl") -> dict:
    ensure()
    login = login.strip().lower()
    if role not in ROLES:
        raise ValueError(f"rola: {', '.join(ROLES)}")
    if not login or not login.replace(".", "").replace("_", "").replace("-", "").isalnum():
        raise ValueError("login: litery, cyfry, . _ -")
    r = db.query_rows("""INSERT INTO app_user (login, pwd_hash, display_name, unit, role, area_id)
                         VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
                      (login, hash_pw(password), name.strip(), (unit or "").strip() or None, role, area_id))
    return r[0]


def set_password(login: str, password: str) -> None:
    ensure()
    db.execute("UPDATE app_user SET pwd_hash = %s WHERE login = %s", (hash_pw(password), login.lower()))
    db.execute("DELETE FROM app_session WHERE user_id = (SELECT id FROM app_user WHERE login = %s)", (login.lower(),))


def set_active(login: str, active: bool) -> None:
    ensure()
    db.execute("UPDATE app_user SET active = %s WHERE login = %s", (active, login.lower()))
    if not active:
        db.execute("DELETE FROM app_session WHERE user_id = (SELECT id FROM app_user WHERE login = %s)", (login.lower(),))


def list_users() -> list[dict]:
    ensure()
    rows = db.query_rows("SELECT * FROM app_user ORDER BY role, login")
    return [{**public(r), "active": r["active"], "created_at": r["created_at"].isoformat()} for r in rows]


# ------------------------------------------------------------------ sesje
def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def failures(login: str, ip: str | None) -> int:
    r = db.query_rows("""SELECT count(*) n FROM audit_log WHERE action = 'login_failed' AND ts > now() - %s::interval
                         AND (login = %s OR ip = %s)""", (f"{FAIL_MIN} minutes", login.lower(), ip or "-"))
    return int(r[0]["n"]) if r else 0


def login(login_: str, password: str, ip: str | None = None) -> tuple[str, dict]:
    """→ (token, użytkownik). PermissionError przy błędzie lub zbyt wielu próbach (bez rozróżniania przyczyny)."""
    ensure()
    lg = (login_ or "").strip().lower()
    if failures(lg, ip) >= FAIL_MAX:
        audit("login_blocked", "user", lg, {}, user={"id": None, "login": lg}, ip=ip)
        raise PermissionError(f"Zbyt wiele nieudanych prób — spróbuj za {FAIL_MIN} min")
    r = db.query_rows("SELECT * FROM app_user WHERE login = %s", (lg,))
    u = r[0] if r else None
    ok = verify_pw(u["pwd_hash"] if u else _dummy_hash(), password or "")      # stały czas także dla nieznanego loginu
    if not (u and ok and u["active"]):
        audit("login_failed", "user", lg, {}, user={"id": None, "login": lg}, ip=ip)
        raise PermissionError("Nieprawidłowy login lub hasło")
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM app_session WHERE expires < now()")
    db.execute("INSERT INTO app_session (token_hash, user_id, expires) VALUES (%s, %s, %s)",
               (_th(token), u["id"], datetime.now(timezone.utc) + timedelta(hours=SESSION_H)))
    audit("login", "user", lg, {}, user=u, ip=ip)
    return token, u


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    ensure()
    r = db.query_rows("""UPDATE app_session s SET expires = greatest(s.expires, now() + %s::interval)
                         FROM app_user u WHERE s.token_hash = %s AND s.expires > now() AND u.id = s.user_id AND u.active
                         RETURNING u.*""", (f"{SESSION_H} hours", _th(token)))
    return r[0] if r else None


def logout(token: str | None) -> None:
    if token:
        u = session_user(token)
        db.execute("DELETE FROM app_session WHERE token_hash = %s", (_th(token),))
        if u:
            audit("logout", "user", u["login"], {}, user=u)


# ------------------------------------------------------------------ kontekst żądania i uprawnienia
def set_context(user: dict | None, ip: str | None):
    return _user.set(user), _ip.set(ip)


def reset_context(tokens) -> None:
    _user.reset(tokens[0])
    _ip.reset(tokens[1])


def current() -> dict | None:
    return _user.get()


def can(user: dict | None, perm: str) -> bool:
    return bool(user) and user["role"] in PERMS.get(perm, set())


def in_area(user_area: str, target: str | None, ancestors) -> bool:
    """Czy obszar `target` leży w obszarze konta (ten sam lub podrzędny). `ancestors(aid)` → lista nadrzędnych."""
    if user_area == "pl":
        return True
    if not target:
        return False
    return target == user_area or user_area in ancestors(target)


def signature(user: dict | None) -> str | None:
    if not user:
        return None
    return ", ".join(x for x in (user.get("display_name") or user.get("name"), user.get("unit")) if x)


# ------------------------------------------------------------------ dziennik zmian (łańcuch sha256)
def _digest(prev: str, ts: datetime, user_id, login_, action, otype, oid, area, payload, ip) -> str:
    body = json.dumps([prev, ts.astimezone(timezone.utc).isoformat(), user_id, login_, action, otype, oid, area,
                       payload, ip], ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def audit(action: str, object_type: str | None = None, object_id: str | None = None, payload: dict | None = None,
          area_id: str | None = None, user: dict | None = None, ip: str | None = None) -> None:
    """Wpis do dziennika zmian. Wpisy są szeregowane blokadą doradczą, więc łańcuch jest liniowy."""
    ensure()
    u = user if user is not None else current()
    uid, lg = (u or {}).get("id"), (u or {}).get("login")
    ip = ip if ip is not None else _ip.get()
    payload = json.loads(json.dumps(payload or {}, default=str))
    with db.conn() as c:
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(724517)")
            row = c.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
            prev = row[0] if row else GENESIS
            ts = datetime.now(timezone.utc)
            h = _digest(prev, ts, uid, lg, action, object_type, object_id, area_id, payload, ip)
            c.execute("""INSERT INTO audit_log (ts, user_id, login, action, object_type, object_id, area_id, payload, ip,
                                                prev_hash, hash) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)""",
                      (ts, uid, lg, action, object_type, object_id, area_id, json.dumps(payload, ensure_ascii=False),
                       ip, prev, h))


def verify_chain() -> dict:
    """Przelicza łańcuch od początku. → ok, liczba wpisów, pierwszy naruszony wpis (id) i przyczyna."""
    ensure()
    rows = db.query_rows("SELECT * FROM audit_log ORDER BY id")
    prev = GENESIS
    for r in rows:
        if r["prev_hash"] != prev:
            return {"ok": False, "entries": len(rows), "broken_at": r["id"], "reason": "brak lub zmiana wpisu poprzedniego"}
        h = _digest(prev, r["ts"], r["user_id"], r["login"], r["action"], r["object_type"], r["object_id"], r["area_id"],
                    r["payload"], r["ip"])
        if h != r["hash"]:
            return {"ok": False, "entries": len(rows), "broken_at": r["id"], "reason": "treść wpisu zmieniona"}
        prev = r["hash"]
    return {"ok": True, "entries": len(rows), "broken_at": None, "reason": None, "head": prev}


ACTIONS = {"login": "logowanie", "logout": "wylogowanie", "login_failed": "nieudane logowanie",
           "login_blocked": "logowanie zablokowane", "reco_status": "decyzja o rekomendacji", "feedback": "uwaga do obiektu",
           "feedback_revoke": "wycofanie uwagi", "subscription": "subskrypcja", "subscription_delete": "usunięcie subskrypcji",
           "subscription_test": "test subskrypcji", "unit": "jednostka (siły i środki)", "unit_status": "status jednostki",
           "unit_delete": "usunięcie jednostki", "units_import": "import jednostek", "run": "przeliczenie Delty",
           "user_create": "nowe konto", "user_update": "zmiana konta", "reco_assign": "przydział zadania",
           "reco_comment": "komentarz do zadania", "handover": "przekazanie dyżuru", "handover_ack": "przejęcie dyżuru"}


def log_rows(object_type: str | None = None, object_id: str | None = None, login_: str | None = None,
             since: str | None = None, area: str | None = None, ancestors=None, limit: int = 300,
             viewer: str | None = None) -> list[dict]:
    """Wpisy dziennika (najnowsze pierwsze). Z `area` — tylko obiekty w obszarze konta i własne wpisy `viewer`."""
    ensure()
    where, p = [], []
    for col, v in (("object_type", object_type), ("object_id", object_id), ("login", login_)):
        if v:
            where.append(f"{col} = %s")
            p.append(v)
    if since:
        where.append("ts >= %s")
        p.append(since)
    rows = db.query_rows(f"""SELECT a.id, a.ts, a.login, u.display_name, u.unit, u.role, a.action, a.object_type, a.object_id,
                                    a.area_id, a.payload, a.hash FROM audit_log a LEFT JOIN app_user u ON u.id = a.user_id
                             {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY a.id DESC LIMIT %s""", p + [limit * 3])
    out = []
    for r in rows:
        if (area and area != "pl" and ancestors is not None and not in_area(area, r["area_id"], ancestors)
                and r["login"] != viewer):
            continue
        out.append({**r, "ts": r["ts"].isoformat(), "action_label": ACTIONS.get(r["action"], r["action"]),
                    "hash": r["hash"][:12]})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ CLI
def _cli(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m pozoga.auth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add-user")
    a.add_argument("login")
    a.add_argument("--role", required=True, choices=list(ROLES))
    a.add_argument("--name", required=True)
    a.add_argument("--unit")
    a.add_argument("--area", default="pl")
    a.add_argument("--password-stdin", action="store_true", help="hasło z wejścia (bez echa w historii powłoki)")
    p = sub.add_parser("passwd")
    p.add_argument("login")
    p.add_argument("--password-stdin", action="store_true")
    for n in ("disable", "enable"):
        sub.add_parser(n).add_argument("login")
    sub.add_parser("list")
    sub.add_parser("verify-audit")
    args = ap.parse_args(argv)

    def ask() -> tuple[str, bool]:
        if args.password_stdin:
            return sys.stdin.readline().rstrip("\n"), False
        if sys.stdin.isatty():
            pw = getpass.getpass("Hasło (puste = wygeneruj): ")
            if pw:
                if pw != getpass.getpass("Powtórz: "):
                    sys.exit("Hasła różne")
                return pw, False
        return secrets.token_urlsafe(12), True

    if args.cmd == "add-user":
        pw, gen = ask()
        u = create_user(args.login, pw, args.role, args.name, args.unit, args.area)
        audit("user_create", "user", u["login"], {"role": u["role"], "area_id": u["area_id"]}, user={"id": None, "login": "cli"})
        print(f"Konto {u['login']} ({ROLES[u['role']]}, obszar {u['area_id']})" + (f" — hasło: {pw}" if gen else ""))
    elif args.cmd == "passwd":
        pw, gen = ask()
        set_password(args.login, pw)
        audit("user_update", "user", args.login.lower(), {"password": "zmienione"}, user={"id": None, "login": "cli"})
        print("Hasło zmienione" + (f": {pw}" if gen else ""))
    elif args.cmd in ("disable", "enable"):
        set_active(args.login, args.cmd == "enable")
        audit("user_update", "user", args.login.lower(), {"active": args.cmd == "enable"}, user={"id": None, "login": "cli"})
        print("OK")
    elif args.cmd == "list":
        for u in list_users():
            print(f"{u['login']:20} {u['role_label']:12} {u['area_id']:16} {'aktywne' if u['active'] else 'wyłączone':10} {u['name']}, {u['unit'] or ''}")
    elif args.cmd == "verify-audit":
        print(verify_chain())


if __name__ == "__main__":
    _cli()
