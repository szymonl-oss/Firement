"""Archiwum wydań Delty: każde wydanie (stan rzeczywisty) zapisane na stałe, niezależnie od `hazard_cell`, która
trzyma tylko najnowszą prognozę na dany dzień.

Wydanie = migawka po przeliczeniu silnika:
* `cells` — siatka zagrożeń ≥ umiarkowane na cały horyzont (h3, dzień, zagrożenie, poziom), JSON skompresowany gzip
  (~50–300 kB na wydanie);
* `levels` — maks. poziom 72 h per obszar (kraj, województwa, komendy, gminy) × zagrożenie (tylko ≥ 2);
* `recs` — zadania (id, obszar, zagrożenie, poziom, rodzaj, tytuł), `hydro` — wodowskazy ≥ ostrzegawczy, `stats`.
Identyczne kolejne wydania (ten sam skrót treści) nie są dublowane — przesuwa się tylko `last_seen`.

Z archiwum korzystają: „Co się zmieniło” liczone od poprzedniego wydania (dla wszystkich, nie per przeglądarka),
historia zagrożeń na osi czasu (dzień przeszły → wydanie z tego dnia), lista wydań i miesięczna ocena trafności.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from .. import db

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS delta_issue (
  id text PRIMARY KEY, issued_at timestamptz NOT NULL, last_seen timestamptz NOT NULL, d0 date NOT NULL,
  digest text NOT NULL, cells bytea, levels jsonb, recs jsonb, hydro jsonb, stats jsonb);
CREATE INDEX IF NOT EXISTS delta_issue_d0 ON delta_issue (d0);
ALTER TABLE delta_issue ADD COLUMN IF NOT EXISTS probs bytea;
"""
LV = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"]


def _levels(hz: pd.DataFrame, cells: pd.DataFrame) -> dict[str, dict[str, int]]:
    top = hz[hz.level >= 2].groupby(["h3", "hazard"])["level"].max().reset_index()
    top = top.join(cells.set_index("h3")[["woj_id", "kppsp_id", "gmi_id"]], on="h3")
    out: dict[str, dict[str, int]] = {}
    for col in ("woj_id", "kppsp_id", "gmi_id"):
        for (a, hzd), lv in top.groupby([col, "hazard"])["level"].max().items():
            if a:
                out.setdefault(a, {})[hzd] = int(lv)
    for hzd, lv in top.groupby("hazard")["level"].max().items():
        out.setdefault("pl", {})[hzd] = int(lv)
    return out


def save(d0: date, cells: pd.DataFrame, hz: pd.DataFrame, recs: list[dict], hydro: pd.DataFrame | None = None,
         now: datetime | None = None) -> str:
    """Zapisuje wydanie stanu rzeczywistego; zwraca id (istniejące, gdy treść się nie zmieniła)."""
    db.execute(DDL)
    now = now or datetime.now(timezone.utc)
    g = hz[hz.level >= 2][["h3", "day", "hazard", "level"]].sort_values(["day", "hazard", "h3"])
    payload = json.dumps(g.values.tolist(), separators=(",", ":"))
    # P(≥ umiarkowane) z prognozy zespołowej / modelu skutków — do oceny rzetelności (Brier); poza skrótem treści,
    # żeby odświeżenie ENS nie tworzyło nowego wydania przy tych samych poziomach
    pr = hz[hz["prob"].notna()][["h3", "day", "hazard", "prob"]] if "prob" in hz else pd.DataFrame()
    probs = gzip.compress(json.dumps([[a, int(b), c, round(float(d), 2)] for a, b, c, d in pr.values.tolist()],
                                     separators=(",", ":")).encode()) if len(pr) else None
    rl = [{"id": r["id"], "area_id": r["area_id"], "woj_id": r.get("woj_id"), "hazard": r["hazard"], "level": r["level"],
           "kind": r["kind"], "title": r["title"], "priority": r["priority"], "people": r.get("people")} for r in recs]
    hy = {}
    if hydro is not None and len(hydro):
        for r in hydro[hydro.level >= 3].itertuples():
            hy[str(r.station_id)] = [r.name, int(r.level), r.h3]
    stats = {h: {"max": int(x["level"].max()), "c2": int(x.h3.nunique()), "c3": int(x[x.level >= 3].h3.nunique())}
             for h, x in hz[hz.level >= 2].groupby("hazard")}
    levels = _levels(hz, cells)
    digest = hashlib.sha1((payload + json.dumps([r["id"] for r in rl]) + json.dumps(hy, sort_keys=True)).encode()).hexdigest()
    last = db.query_rows("SELECT id, digest FROM delta_issue ORDER BY issued_at DESC LIMIT 1")
    if last and last[0]["digest"] == digest:
        db.execute("UPDATE delta_issue SET last_seen = %s, probs = coalesce(%s, probs) WHERE id = %s", (now, probs, last[0]["id"]))
        return last[0]["id"]
    iid = now.astimezone(ZoneInfo("Europe/Warsaw")).strftime("%Y-%m-%dT%H:%M")
    db.execute("""INSERT INTO delta_issue (id, issued_at, last_seen, d0, digest, cells, levels, recs, hydro, stats, probs)
                  VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                  ON CONFLICT (id) DO UPDATE SET last_seen = EXCLUDED.last_seen, digest = EXCLUDED.digest,
                    cells = EXCLUDED.cells, levels = EXCLUDED.levels, recs = EXCLUDED.recs, hydro = EXCLUDED.hydro,
                    stats = EXCLUDED.stats, probs = EXCLUDED.probs""",
               (iid, now, now, d0, digest, gzip.compress(payload.encode()), json.dumps(levels), json.dumps(rl, ensure_ascii=False),
                json.dumps(hy, ensure_ascii=False), json.dumps(stats), probs))
    log.info("Archiwum: wydanie %s (%d komórko-zagrożeń, %d zadań)", iid, len(g), len(rl))
    return iid


def issues(limit: int = 60) -> list[dict]:
    try:
        rows = db.query_rows("""SELECT id, issued_at, last_seen, d0, stats, jsonb_array_length(recs) n_recs
                                FROM delta_issue ORDER BY issued_at DESC LIMIT %s""", (limit,))
    except Exception:  # noqa: BLE001 — archiwum jeszcze nie istnieje
        return []
    return [{**r, "issued_at": r["issued_at"].isoformat(), "last_seen": r["last_seen"].isoformat(), "d0": r["d0"].isoformat()}
            for r in rows]


def get(iid: str) -> dict | None:
    rows = db.query_rows("SELECT * FROM delta_issue WHERE id = %s", (iid,))
    if not rows:
        return None
    r = rows[0]
    r["cells"] = json.loads(gzip.decompress(r["cells"])) if r["cells"] else []
    r.pop("probs", None)
    return r


def hazards_on(day: date) -> tuple[dict | None, list[dict]]:
    """Siatka zagrożeń na dzień `day` z ostatniego wydania wydanego tego dnia (prognoza „na dziś” z tamtego dnia)."""
    try:
        rows = db.query_rows("""SELECT id FROM delta_issue WHERE d0 = %s ORDER BY issued_at DESC LIMIT 1""", (day,))
    except Exception:  # noqa: BLE001
        return None, []
    if not rows:
        return None, []
    r = get(rows[0]["id"])
    by: dict[str, dict] = {}
    for h, k, hzd, lv in r["cells"]:
        if k != 0:
            continue
        x = by.setdefault(h, {"h3": h, "lv": {}, "mx": 0, "top": hzd})
        x["lv"][hzd] = lv
        if lv > x["mx"]:
            x["mx"], x["top"] = lv, hzd
    return {"id": r["id"], "issued_at": r["issued_at"].isoformat()}, list(by.values())


def _in_area(rec: dict, aid: str, parent_kp: str | None) -> bool:
    if aid == "pl":
        return True
    if aid.startswith("woj:"):
        return rec.get("woj_id") == aid or rec["area_id"] == aid
    return rec["area_id"] in (aid, parent_kp)


def _nowe(n: int) -> str:
    if n == 1:
        return "1 nowe zadanie"
    few = n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14)
    return f"{n} nowe zadania" if few else f"{n} nowych zadań"


def changes(aid: str, cells: list[str] | None, kids: dict[str, str], parent_kp: str | None = None,
            names: dict[str, str] | None = None) -> dict | None:
    """Różnice między dwoma ostatnimi (różnymi) wydaniami dla obszaru — te same rodzaje zmian co w przeglądarce."""
    from .engine import HAZARDS
    try:
        rows = db.query_rows("""SELECT id, issued_at, levels, recs, hydro FROM delta_issue ORDER BY issued_at DESC LIMIT 2""")
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return None
    cur = rows[0]
    out = {"issue": {"id": cur["id"], "at": cur["issued_at"].isoformat()}, "prev": None, "changes": []}
    if len(rows) < 2:
        return out
    prev = rows[1]
    out["prev"] = {"id": prev["id"], "at": prev["issued_at"].isoformat()}
    ch = out["changes"]
    a, b = prev["levels"].get(aid, {}), cur["levels"].get(aid, {})
    for hzd, name in HAZARDS.items():
        x, y = a.get(hzd, 1), b.get(hzd, 1)
        if x != y:
            ch.append({"text": f"{name.lower()}: {LV[x]} → {LV[y]}", "dir": "up" if y > x else "down", "go": {"panel": "warn"}})
    pr = {r["id"] for r in prev["recs"] if _in_area(r, aid, parent_kp)}
    cr = [r for r in cur["recs"] if _in_area(r, aid, parent_kp)]
    added = [r for r in cr if r["id"] not in pr]
    gone = len(pr - {r["id"] for r in cr})
    if added:
        ch.append({"text": _nowe(len(added)), "dir": "new",
                   "go": {"rec": added[0]["id"]}})
    if gone:
        ch.append({"text": "1 zadanie nieaktualne" if gone == 1 else f"{gone} zadań nieaktualnych", "dir": "down"})
    cs = set(cells) if cells is not None else None
    hp = {k: v for k, v in prev["hydro"].items() if cs is None or v[2] in cs}
    hc = {k: v for k, v in cur["hydro"].items() if cs is None or v[2] in cs}
    for lvl, what in ((4, "alarmowego"), (3, "ostrzegawczego")):
        up = [v[0] for k, v in hc.items() if v[1] == lvl and hp.get(k, [None, 0])[1] < lvl]
        if up:
            ch.append({"text": (f"wodowskaz {up[0]} powyżej stanu {what}" if len(up) == 1 else
                                f"{len(up)} wodowskazy powyżej stanu {what} ({', '.join(up[:3])}{'…' if len(up) > 3 else ''})"),
                       "dir": "up", "go": {"panel": "warn"}})
    for k, v in hp.items():
        if k not in hc:
            ch.append({"text": f"wodowskaz {v[0]} poniżej ostrzegawczego", "dir": "down"})
    for kid, short in kids.items():
        x = max(prev["levels"].get(kid, {}).values(), default=1)
        y = max(cur["levels"].get(kid, {}).values(), default=1)
        if x != y and max(x, y) >= 2:
            ch.append({"text": f"{short}: {LV[x]} → {LV[y]}", "dir": "up" if y > x else "down", "go": {"area": kid}})
    rank = {"up": 0, "new": 1, "down": 3}
    ch.sort(key=lambda c: rank[c["dir"]])
    return out


def recs_to_verify(month: str) -> pd.DataFrame:
    """Prognozy z archiwum dla miesiąca (YYYY-MM): ostatnie wydanie każdego dnia, wszystkie dni horyzontu."""
    rows = db.query_rows("""SELECT DISTINCT ON (d0) id FROM delta_issue WHERE to_char(d0, 'YYYY-MM') = %s
                            ORDER BY d0, issued_at DESC""", (month,))
    out = []
    for r in rows:
        x = get(r["id"])
        df = pd.DataFrame(x["cells"], columns=["h3", "day", "hazard", "level"])
        out.append(df.assign(d0=x["d0"], date=[x["d0"] + timedelta(days=int(k)) for k in df.day]))
    return pd.concat(out) if out else pd.DataFrame(columns=["h3", "day", "hazard", "level", "d0", "date"])


def probs_to_verify(month: str) -> pd.DataFrame:
    """P(≥ umiarkowane) z archiwum dla miesiąca: ostatnie wydanie każdego dnia (h3, day, hazard, prob, d0, date)."""
    rows = db.query_rows("""SELECT DISTINCT ON (d0) d0, probs FROM delta_issue WHERE to_char(d0, 'YYYY-MM') = %s
                            AND probs IS NOT NULL ORDER BY d0, issued_at DESC""", (month,))
    out = []
    for r in rows:
        df = pd.DataFrame(json.loads(gzip.decompress(r["probs"])), columns=["h3", "day", "hazard", "prob"])
        out.append(df.assign(d0=r["d0"], date=[r["d0"] + timedelta(days=int(k)) for k in df.day]))
    return pd.concat(out) if out else pd.DataFrame(columns=["h3", "day", "hazard", "prob", "d0", "date"])
