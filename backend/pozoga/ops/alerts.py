"""Subskrypcje alertów: nowy incydent w wybranej jednostce → webhook (JSON) lub e-mail (SMTP).

Kanały:
  webhook — POST application/json na adres https (Slack/Teams/n8n/własny system). Adresy w sieciach
            prywatnych i localhost są odrzucane (ochrona przed SSRF), chyba że POZOGA_ALLOW_PRIVATE_WEBHOOKS=1.
  email   — wymaga SMTP_HOST (+ opcjonalnie SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM, SMTP_STARTTLS).
            Bez konfiguracji zgłoszenie jest zapisywane ze statusem 'skipped_no_smtp'.

Tematy: `incident` (nowy pożar z satelity) oraz `delta` (rekomendacja wyprzedzająca Delta o poziomie
≥ min_level dla komórek w obszarze subskrypcji; tylko stan rzeczywisty, nigdy ćwiczenia ani odtworzenia).
Rekomendacja Delta jest zgłaszana raz na klucz (komenda × zagrożenie × rodzaj) i poziom; ponownie dopiero przy
eskalacji poziomu albo po DELTA_REPEAT_DAYS dniach od ostatniego zgłoszenia.

Stabilny klucz incydentu (incident_key) to id najwcześniejszego wykrycia, bo id incydentów bieżącego
roku zmieniają się przy przebudowie — dzięki temu ten sam pożar nie jest zgłaszany dwa razy.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
import smtplib
import socket
from email.message import EmailMessage
from urllib.parse import urlparse

import httpx

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)
SEVERITY_RANK = {"niski": 0, "średni": 1, "wysoki": 2, "bardzo wysoki": 3}
LEVEL_COLUMN = {"woj": "i.woj_id", "gmi": "i.gmi_id", "nadl": "i.nadl_id", "kppsp": "i.kppsp_id", "pow": "g.pow_id",
                "rdlp": "('rdlp:' || split_part(split_part(i.nadl_id, ':', 2), '-', 1))"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LOOKBACK_HOURS = 48
PUBLIC_URL = os.environ.get("POZOGA_PUBLIC_URL", "http://localhost:5173")
TOPICS = ("incident", "delta")
DELTA_LEVEL_COLUMN = {"woj": "woj_id", "pow": "pow_id", "gmi": "gmi_id", "kppsp": "kppsp_id"}
DELTA_REPEAT_DAYS = 3
DDL = """
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS topic text NOT NULL DEFAULT 'incident';
ALTER TABLE subscription ADD COLUMN IF NOT EXISTS min_level int NOT NULL DEFAULT 3;
"""


def _check_webhook(url: str) -> None:
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("webhook musi być adresem https://")
    if os.environ.get("POZOGA_ALLOW_PRIVATE_WEBHOOKS") == "1":
        return
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or 443)
    except socket.gaierror as e:
        raise ValueError(f"nie można rozwiązać nazwy {u.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("webhook nie może wskazywać na adres prywatny ani lokalny")


def create(area_id: str, channel: str, target: str, min_severity: str = "średni", near_buildings: bool = False,
           name: str | None = None, topic: str = "incident", min_level: int = 3) -> dict:
    db.execute(DDL)
    unit = db.query_rows("SELECT id, name, level FROM admin_unit WHERE id = %s", (area_id,))
    if not unit:
        raise LookupError("nieznana jednostka")
    if topic not in TOPICS:
        raise ValueError("temat: incident lub delta")
    if topic == "delta" and unit[0]["level"] not in DELTA_LEVEL_COLUMN:
        raise ValueError("alerty Delta obsługują województwa, powiaty, gminy i komendy PSP")
    if not 2 <= min_level <= 4:
        raise ValueError("min_level: 2–4")
    if unit[0]["level"] not in LEVEL_COLUMN:
        raise ValueError("subskrypcje obsługują województwa, powiaty, gminy, RDLP, nadleśnictwa i komendy PSP")
    if min_severity not in SEVERITY_RANK:
        raise ValueError("nieznany poziom ważności")
    if channel == "webhook":
        _check_webhook(target)
    elif channel == "email":
        if not EMAIL_RE.match(target):
            raise ValueError("niepoprawny adres e-mail")
    else:
        raise ValueError("kanał: webhook lub email")
    label = "Delta" if topic == "delta" else "Alerty"
    row = db.query_rows("""INSERT INTO subscription (name, area_id, min_severity, near_buildings, channel, target, topic, min_level)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at""",
                        (name or f"{label}: {unit[0]['name']}", area_id, min_severity, near_buildings, channel, target,
                         topic, min_level))[0]
    out = {"id": str(row["id"]), "area": unit[0]["name"], "channel": channel, "target": _mask(channel, target), "topic": topic}
    if topic == "delta":
        return out          # bieżące rekomendacje zostaną zgłoszone przy najbliższym przeliczeniu
    # nie wysyłamy wstecznie incydentów sprzed utworzenia subskrypcji
    for inc in _matching(dict(id=row["id"], area_id=area_id, min_severity=min_severity, near_buildings=near_buildings,
                              level=unit[0]["level"])):
        db.execute("""INSERT INTO alert_sent (subscription_id, incident_key, incident_id, status)
                      VALUES (%s,%s,%s,'baseline') ON CONFLICT DO NOTHING""", (row["id"], inc["incident_key"], inc["id"]))
    return out


def _mask(channel: str, target: str) -> str:
    if channel == "email":
        user, _, dom = target.partition("@")
        return f"{user[:2]}…@{dom}"
    u = urlparse(target)
    return f"{u.scheme}://{u.hostname}/…"


def list_for(area_id: str | None = None) -> list[dict]:
    db.execute(DDL)
    rows = db.query_rows(f"""SELECT s.id, s.name, s.area_id, a.name area_name, s.min_severity, s.near_buildings, s.channel,
                                    s.topic, s.min_level,
                                    s.target, s.created_at, s.active,
                                    (SELECT count(*) FROM alert_sent x WHERE x.subscription_id = s.id AND x.status <> 'baseline') sent
                             FROM subscription s JOIN admin_unit a ON a.id = s.area_id
                             {'WHERE s.area_id = %s' if area_id else ''} ORDER BY s.created_at DESC""",
                         (area_id,) if area_id else None)
    for r in rows:
        r["id"] = str(r["id"])
        r["target"] = _mask(r["channel"], r["target"])
        r["created_at"] = r["created_at"].isoformat()
    return rows


def delete(sid: str) -> None:
    db.execute("DELETE FROM subscription WHERE id = %s", (sid,))


def _matching(sub: dict) -> list[dict]:
    level = sub.get("level") or db.query_rows("SELECT level FROM admin_unit WHERE id = %s", (sub["area_id"],))[0]["level"]
    col = LEVEL_COLUMN[level]
    rows = db.query_rows(f"""
        SELECT i.id, i.start_ts, i.end_ts, i.landcover, i.severity, round(i.area_ha::numeric) area_ha, i.n_hotspots,
               i.buildings_2km, round(i.station_km::numeric, 1) station_km, i.risk_at_start, i.analyst_label,
               ST_Y(i.centroid) lat, ST_X(i.centroid) lon, gm.name gmina, n.name nadl,
               (SELECT min(h.id) FROM hotspot h WHERE h.incident_id = i.id)::text incident_key
        FROM incident i LEFT JOIN grid_cell g ON g.h3 = i.h3_r6
        LEFT JOIN admin_unit gm ON gm.id = i.gmi_id LEFT JOIN admin_unit n ON n.id = i.nadl_id
        WHERE {col} = %s AND i.end_ts >= now() - make_interval(hours => %s)
          AND COALESCE(i.analyst_label, '') NOT IN ('not_fire', 'industrial')""", (sub["area_id"], LOOKBACK_HOURS))
    out = []
    for r in rows:
        if SEVERITY_RANK.get(r["severity"], 0) < SEVERITY_RANK[sub["min_severity"]]:
            continue
        if sub["near_buildings"] and (r["buildings_2km"] or 0) < 200:
            continue
        out.append(r)
    return out


def _payload(sub: dict, inc: dict) -> dict:
    return {
        "type": "pozoga.incident", "subscription": sub["name"],
        "incident": {
            "id": inc["id"], "key": inc["incident_key"], "start": inc["start_ts"].isoformat(), "last_seen": inc["end_ts"].isoformat(),
            "landcover": inc["landcover"], "severity": inc["severity"], "area_ha": float(inc["area_ha"] or 0),
            "detections": inc["n_hotspots"], "buildings_2km": inc["buildings_2km"], "station_km": float(inc["station_km"] or 0),
            "gmina": inc["gmina"], "nadlesnictwo": inc["nadl"], "lat": round(inc["lat"], 5), "lon": round(inc["lon"], 5),
            "url": f"{PUBLIC_URL}/#/incident/{inc['id']}",
        },
        "text": (f"🔥 Pożoga: {inc['severity']} · {inc['landcover']} · gm. {inc['gmina'] or '?'} · "
                 f"{float(inc['area_ha'] or 0):.0f} ha · {inc['n_hotspots']} wykryć · start {inc['start_ts']:%d.%m %H:%M} UTC"),
    }


def _send_webhook(url: str, payload: dict) -> tuple[str, str]:
    _check_webhook(url)
    r = httpx.post(url, json=payload, headers=HTTP_HEADERS, timeout=15, follow_redirects=False)
    return ("ok" if r.status_code < 300 else "error", f"HTTP {r.status_code}")


def _send_email(to: str, payload: dict) -> tuple[str, str]:
    host = os.environ.get("SMTP_HOST")
    if not host:
        return "skipped_no_smtp", "brak SMTP_HOST"
    msg = EmailMessage()
    msg["Subject"] = payload["text"][:140]
    msg["From"] = os.environ.get("SMTP_FROM", "pozoga@localhost")
    msg["To"] = to
    if "recommendation" in payload:
        r = payload["recommendation"]
        msg.set_content("\n".join([payload["text"], "", f"Obszar subskrypcji: {payload['subscription']}",
                                   f"Zagrożenie: {r['hazard_name']} — {r['level_name']} (od {r['date']})", "", "Działania:",
                                   *[f"• {x}" for x in r.get("actions") or []], "", "Uzasadnienie:",
                                   *[f"• {x}" for x in r.get("reasons") or []], "", f"Szczegóły: {r['url']}", "",
                                   "Rekomendacja silnika Delta (Pożoga) — wspiera decyzję, nie zastępuje jej. Wiadomość automatyczna."]))
    else:
        i = payload["incident"]
        msg.set_content("\n".join([payload["text"], "", f"Obszar: {payload['subscription']}",
                                   f"Położenie: {i['lat']}, {i['lon']}", f"Budynki w 2 km: {i['buildings_2km']}",
                                   f"Najbliższa remiza: {i['station_km']} km", f"Szczegóły: {i['url']}", "",
                                   "Wykrycia satelitarne (NASA FIRMS) przetworzone przez Pożoga. Wiadomość automatyczna."]))
    with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587)), timeout=20) as s:
        if os.environ.get("SMTP_STARTTLS", "1") == "1":
            s.starttls()
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg)
    return "ok", "wysłano"


def deliver(sub: dict, payload: dict) -> tuple[str, str]:
    try:
        if sub["channel"] == "webhook":
            return _send_webhook(sub["target"], payload)
        return _send_email(sub["target"], payload)
    except Exception as e:  # noqa: BLE001
        return "error", str(e)[:300]


def run() -> int:
    """Wywoływane po każdym odświeżeniu incydentów (scheduler)."""
    db.execute(DDL)
    subs = db.query_rows("""SELECT s.*, a.level FROM subscription s JOIN admin_unit a ON a.id = s.area_id
                            WHERE s.active AND s.topic = 'incident'""")
    sent = 0
    for sub in subs:
        done = {r["incident_key"] for r in db.query_rows("SELECT incident_key FROM alert_sent WHERE subscription_id = %s",
                                                         (sub["id"],))}
        for inc in _matching(sub):
            if inc["incident_key"] in done:
                continue
            status, detail = deliver(sub, _payload(sub, inc))
            db.execute("""INSERT INTO alert_sent (subscription_id, incident_key, incident_id, status, detail)
                          VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                       (sub["id"], inc["incident_key"], inc["id"], status, detail))
            sent += status == "ok"
    if subs:
        db.log_job("alerts", sent)
    return sent


def test(sid: str) -> dict:
    sub = db.query_rows("SELECT s.*, a.name area_name FROM subscription s JOIN admin_unit a ON a.id = s.area_id WHERE s.id = %s",
                        (sid,))
    if not sub:
        raise LookupError("brak subskrypcji")
    s = sub[0]
    if s.get("topic") == "delta":
        rec = db.query_rows("SELECT payload FROM delta_reco WHERE scenario = '' ORDER BY issued DESC, rank LIMIT 1")
        if not rec:
            raise LookupError("brak rekomendacji Delta do testu")
        p = delta_payload(s, rec[0]["payload"])
        p["type"], p["text"] = "pozoga.test", "[TEST] " + p["text"]
        status, detail = deliver(s, p)
        return {"status": status, "detail": detail}
    inc = db.query_rows("""SELECT i.*, ST_Y(i.centroid) lat, ST_X(i.centroid) lon, round(i.area_ha::numeric) area_ha,
                                  round(i.station_km::numeric,1) station_km, gm.name gmina, n.name nadl, 'test' incident_key
                           FROM incident i LEFT JOIN admin_unit gm ON gm.id = i.gmi_id LEFT JOIN admin_unit n ON n.id = i.nadl_id
                           ORDER BY i.end_ts DESC LIMIT 1""")[0]
    p = _payload(s, inc)
    p["type"] = "pozoga.test"
    p["text"] = "[TEST] " + p["text"]
    status, detail = deliver(s, p)
    return {"status": status, "detail": detail}


# ------------------------------------------------------------------ alerty Delta (rekomendacje wyprzedzające)
def delta_matching(sub: dict, recs: list[dict], cell_area: dict[str, dict]) -> list[dict]:
    """Rekomendacje (stan rzeczywisty) o poziomie ≥ min_level, których komórki leżą w obszarze subskrypcji."""
    col = DELTA_LEVEL_COLUMN.get(sub["level"])
    if not col:
        return []
    out = []
    for r in recs:
        if r.get("level", 0) < sub["min_level"]:
            continue
        if sub["area_id"] in (r.get("area_id"), *r.get("sub_areas", [])) or \
                any(cell_area.get(c, {}).get(col) == sub["area_id"] for c in r.get("cells", [])):
            out.append(r)
    return out


def delta_alert_key(r: dict) -> tuple[str, str]:
    """(prefiks klucza bez daty, pełny klucz zgłoszenia) — prefiks służy do wykrycia powtórek."""
    from ..delta.actions import key
    prefix = f"delta:{key(r['id'])}:{r['level']}:"
    return prefix, prefix + r["id"].split(":")[0].rsplit("/", 1)[-1]


def delta_payload(sub: dict, r: dict) -> dict:
    act = (r.get("actions") or [""])[0]
    return {
        "type": "pozoga.delta", "subscription": sub["name"],
        "recommendation": {k: r.get(k) for k in ("id", "kind", "hazard", "hazard_name", "level", "level_name", "date",
                                                  "area_id", "area_name", "title", "actions", "reasons", "evidence")}
        | {"url": f"{PUBLIC_URL}/#/delta?rec={r['id']}"},
        "text": f"⚠️ Delta: {r['title']} — {r['area_name']}" + (f" → {act}" if act else ""),
    }


def run_delta() -> int:
    """Wywoływane po przeliczeniu silnika Delta (scheduler). Tylko stan rzeczywisty."""
    db.execute(DDL)
    subs = db.query_rows("""SELECT s.*, a.level FROM subscription s JOIN admin_unit a ON a.id = s.area_id
                            WHERE s.active AND s.topic = 'delta'""")
    if not subs:
        return 0
    recs = [r["payload"] for r in db.query_rows(
        """SELECT payload FROM delta_reco WHERE scenario = '' AND issued = (SELECT max(issued) FROM delta_reco WHERE scenario = '')
           ORDER BY rank""")]
    cells = {c for r in recs for c in r.get("cells", [])}
    cell_area = {r["h3"]: r for r in db.query_rows(
        "SELECT h3, woj_id, pow_id, gmi_id, kppsp_id FROM grid_cell WHERE h3 = ANY(%s)", (list(cells),))}
    sent = 0
    for sub in subs:
        recent = {r["incident_key"] for r in db.query_rows(
            """SELECT incident_key FROM alert_sent WHERE subscription_id = %s AND incident_key LIKE 'delta:%%'
               AND sent_at >= now() - make_interval(days => %s)""", (sub["id"], DELTA_REPEAT_DAYS))}
        for r in delta_matching(sub, recs, cell_area):
            prefix, full = delta_alert_key(r)
            if any(k.startswith(prefix) for k in recent):
                continue
            status, detail = deliver(sub, delta_payload(sub, r))
            db.execute("""INSERT INTO alert_sent (subscription_id, incident_key, status, detail)
                          VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (sub["id"], full, status, detail))
            recent.add(full)
            sent += status == "ok"
    db.log_job("alerts_delta", sent)
    return sent
