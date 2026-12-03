"""Pętla decyzji: status rekomendacji Delta i dziennik decyzji.

Każda zmiana statusu to nowy wpis w `delta_reco_log` (dziennik tylko do dopisywania — pełna historia,
kto, kiedy, z jakim komentarzem). Bieżący status = ostatni wpis. Dziennik nie jest czyszczony przy przeliczeniu
silnika: identyfikator rekomendacji jest stały w obrębie dnia wydania (`{dzień}:{komenda}:{zagrożenie}:{rodzaj}`).
Podpowiedź „poprzednio” łączy rekomendacje o tym samym kluczu bez daty z wcześniejszych wydań.

Autor to tekst wolny, dopóki system nie ma logowania (etap D: role i uwierzytelnianie).
"""
from __future__ import annotations

import re

from .. import db

STATUSES = ("nowa", "przyjęta", "odrzucona", "zrealizowana")

DDL = """
CREATE TABLE IF NOT EXISTS delta_reco_log (
  id bigserial PRIMARY KEY, reco_id text NOT NULL, key text NOT NULL, issued date, scenario text NOT NULL DEFAULT '',
  status text NOT NULL, comment text, author text, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS delta_reco_log_reco ON delta_reco_log (reco_id, at);
CREATE INDEX IF NOT EXISTS delta_reco_log_key ON delta_reco_log (key, at);
"""
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}:")


def key(reco_id: str) -> str:
    """Klucz ciągłości między wydaniami: id bez daty wydania (prefiks scenariusza zostaje)."""
    return _DATE.sub("", reco_id, count=1)


def set_status(reco_id: str, status: str, comment: str | None = None, author: str | None = None,
               user_id: int | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError(f"status: {', '.join(STATUSES)}")
    db.execute(DDL)
    r = db.query_rows("SELECT issued, scenario FROM delta_reco WHERE id = %s", (reco_id,))
    if not r:
        raise LookupError("nieznana rekomendacja")
    if user_id is not None:
        db.execute("ALTER TABLE delta_reco_log ADD COLUMN IF NOT EXISTS user_id int")
        db.execute("""INSERT INTO delta_reco_log (reco_id, key, issued, scenario, status, comment, author, user_id)
                      VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                   (reco_id, key(reco_id), r[0]["issued"], r[0]["scenario"], status,
                    (comment or "").strip()[:500] or None, (author or "").strip()[:120] or None, user_id))
    else:
        db.execute("""INSERT INTO delta_reco_log (reco_id, key, issued, scenario, status, comment, author)
                      VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                   (reco_id, key(reco_id), r[0]["issued"], r[0]["scenario"], status,
                    (comment or "").strip()[:500] or None, (author or "").strip()[:80] or None))
    return current([reco_id]).get(reco_id, {})


def current(ids: list[str]) -> dict[str, dict]:
    """Bieżący status (ostatni wpis) i liczba wpisów dla listy rekomendacji."""
    if not ids:
        return {}
    db.execute(DDL)
    rows = db.query_rows("""SELECT DISTINCT ON (reco_id) reco_id, status, comment, author, at,
                                   count(*) OVER (PARTITION BY reco_id) n
                            FROM delta_reco_log WHERE reco_id = ANY(%s) ORDER BY reco_id, at DESC, id DESC""", (ids,))
    return {r["reco_id"]: {"status": r["status"], "comment": r["comment"], "author": r["author"],
                           "at": r["at"].isoformat(), "entries": r["n"]} for r in rows}


def previous(ids: list[str]) -> dict[str, dict]:
    """Ostatnia decyzja dla tego samego klucza w WCZEŚNIEJSZYM wydaniu (np. „wczoraj: przyjęta”)."""
    if not ids:
        return {}
    db.execute(DDL)
    keys = {i: key(i) for i in ids}
    rows = db.query_rows("""SELECT DISTINCT ON (key) key, reco_id, issued, status, at FROM delta_reco_log
                            WHERE key = ANY(%s) ORDER BY key, at DESC, id DESC""", (list(set(keys.values())),))
    by = {r["key"]: r for r in rows}
    out = {}
    for i, k in keys.items():
        r = by.get(k)
        if r and r["reco_id"] != i:
            out[i] = {"status": r["status"], "issued": r["issued"].isoformat() if r["issued"] else None}
    return out


def history(reco_id: str) -> list[dict]:
    db.execute(DDL)
    rows = db.query_rows("""SELECT status, comment, author, at FROM delta_reco_log WHERE reco_id = %s
                            ORDER BY at DESC, id DESC""", (reco_id,))
    for r in rows:
        r["at"] = r["at"].isoformat()
    return rows


def journal(scenario: str = "", limit: int = 100) -> list[dict]:
    """Dziennik decyzji (najnowsze najpierw) z tytułem rekomendacji."""
    db.execute(DDL)
    rows = db.query_rows("""SELECT l.reco_id, l.issued, l.status, l.comment, l.author, l.at,
                                   r.payload->>'title' title, r.payload->>'area_name' area_name
                            FROM delta_reco_log l LEFT JOIN delta_reco r ON r.id = l.reco_id
                            WHERE l.scenario = %s ORDER BY l.at DESC, l.id DESC LIMIT %s""", (scenario, limit))
    for r in rows:
        r["at"] = r["at"].isoformat()
        r["issued"] = r["issued"].isoformat() if r["issued"] else None
    return rows
