"""Ćwiczenie na żywo w demo statycznym: nagranie przebiegu scenariusza przez prawdziwy backend.

`python -m pozoga.live_record [scenariusz …] [--out web/public/data]` — każdy scenariusz z `live_scenarios/*.json`
przechodzi przez dziennik akcji (X1), odczyt meldunków, obserwatora i asystenta (X2–X4) w trybie ćwiczenia, w osobnym
schemacie bazy (rejestr sił tylko do odczytu, nic nie zostaje w bazie). Dostawca AI: jak skonfigurowano
(bez klucza — `offline`). Wynik: `live/<id>.json` + `live/index.json` dla odtwarzacza w przeglądarce.

Format: zdarzenia z czasem scenariusza `t` (s). Zdarzenia zależne od decyzji człowieka mają `requires` (klucz
propozycji) i `dt` (odstęp od jej przyjęcia) — odtwarzacz puszcza je dopiero po przyjęciu propozycji przez
oglądającego; `unless` — tylko gdy propozycji nie przyjęto. Skutki przyjęcia (dysponowanie, etap, status, wpis)
odtwarzacz składa sam z parametrów propozycji, więc decyzje oglądającego naprawdę zmieniają przebieg.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import auth, db, live, team

log = logging.getLogger("pozoga.live_record")
SCN_DIR = Path(__file__).parent / "live_scenarios"
SCHEMA = "pozoga_live_rec"
OUT_DEFAULT = Path(__file__).resolve().parents[2] / "web" / "public" / "data"


def scenarios() -> list[Path]:
    return sorted(SCN_DIR.glob("*.json"))


def _shift(sec: float) -> None:
    """Upływ czasu scenariusza: przesuwa znaczniki czasu wstecz (reguły obserwatora liczą od now())."""
    if sec <= 0:
        return
    iv = f"{sec} seconds"
    db.execute(f"UPDATE op_incident SET created_at = created_at - interval '{iv}', updated_at = updated_at - interval '{iv}', "
               f"closed_at = closed_at - interval '{iv}'")
    db.execute(f"UPDATE op_log SET at = at - interval '{iv}'")
    db.execute(f"UPDATE op_dispatch SET dispatched_at = dispatched_at - interval '{iv}', enroute_at = enroute_at - interval '{iv}', "
               f"onscene_at = onscene_at - interval '{iv}', returning_at = returning_at - interval '{iv}', "
               f"done_at = done_at - interval '{iv}'")
    db.execute(f"UPDATE ai_proposal SET at = at - interval '{iv}', expires_at = expires_at - interval '{iv}'")


def _unit_info(uid: str) -> dict:
    r = db.query_rows("""SELECT u.name, u.kind, coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e
                                                            WHERE e.unit_id = u.id), '{}') equipment
                         FROM ops_unit u WHERE u.id = %s""", (uid,))
    return {"unit_name": r[0]["name"], "unit_kind": r[0]["kind"], "equipment": r[0]["equipment"]} if r else {}


def _norm_dedup(d: str | None, iid) -> str | None:
    if not d:
        return None
    return re.sub(rf":{iid}(?=:|$)", "", d) if iid else d


class Recorder:
    def __init__(self, scn: dict):
        from .ai import proposals
        self.scn = scn
        self.P = proposals
        self.events: list[dict] = []
        self.keys: dict[str, int] = {}          # klucz scenariusza → id propozycji
        self.decided: dict[str, float] = {}     # klucz → czas przyjęcia w nagraniu
        self.seen_log: set[int] = set()
        self.disp: dict[tuple, str] = {}
        self.status: dict[int, str] = {}
        self.seen_prop: set[int] = set()
        self.t = 0.0
        self.chats: dict[str, list] = {}
        self.ids: dict[int, int] = {}           # numer zdarzenia w scenariuszu → id w bazie

    # ---------------------------------------------------------------- różnice stanu → zdarzenia
    def _diff(self, t: float, extra: dict | None = None, collect_keys: dict | None = None, discard: bool = False) -> list[dict]:
        out = []
        for r in db.query_rows("SELECT id FROM op_incident ORDER BY id"):
            iid = r["id"]
            d = live.detail(iid)
            if self.status.get(iid) != d["status"]:
                if iid in self.status:
                    out.append({"type": "status", "iid": iid, "status": d["status"]})
                self.status[iid] = d["status"]
            for l in d["log"]:
                if l["id"] not in self.seen_log:
                    self.seen_log.add(l["id"])
                    out.append({"type": "log", "iid": iid, "entry": self._entry(l)})
            for x in d["dispatches"]:
                k = (iid, x["unit_id"])
                if self.disp.get(k) != x["status"]:
                    self.disp[k] = x["status"]
                    out.append({"type": "stage", "iid": iid, "unit_id": x["unit_id"], "stage": x["status"],
                                "dispatch": {k2: x.get(k2) for k2 in ("unit_id", "unit_name", "unit_kind", "minutes", "equipment", "note")}})
        for p in db.query_rows("SELECT * FROM ai_proposal ORDER BY id"):
            if p["id"] in self.seen_prop:
                continue
            self.seen_prop.add(p["id"])
            pp = self.P._out(p)
            pp = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in pp.items()}
            if pp["params"].get("unit_id"):
                pp["params"] = {**pp["params"], **_unit_info(pp["params"]["unit_id"])}
            nd = _norm_dedup(p["dedup"], p["incident_id"])
            pp["rule"] = (nd or "").split(":")[0] or None
            for pat, key in (collect_keys or {}).items():
                if nd == pat or (pat == "*" and key not in self.keys):
                    self.keys[key] = p["id"]
            out.append({"type": "proposal", "p": pp})
        if discard:
            return []
        for e in out:
            e["t"] = round(t, 1)
            if extra:
                e.update(extra)
        self.events += out
        return out

    def _entry(self, l: dict) -> dict:
        return {"id": l["id"], "kind": l["kind"], "kind_label": l["kind_label"], "author_kind": l["author_kind"],
                "author_name": l["author_name"], "text": l["text"], "data": l.get("data")}

    def _dep(self, step: dict) -> dict:
        if step.get("requires"):
            k = step["requires"]
            if k not in self.decided:
                raise RuntimeError(f"krok t={step['t']} wymaga „{k}”, którego nagranie nie przyjęło")
            return {"requires": self.keys[k], "dt": round(step["t"] - self.decided[k], 1)}
        return {}

    # ---------------------------------------------------------------- przebieg
    def run(self) -> dict:
        from .ai import observer, reports, store
        scn = self.scn
        ua = scn["users"]["A"]
        auth.ensure()
        store.ensure()            # wszystkie tabele w schemacie nagrania — inaczej odczyt trafiłby do schematu publicznego
        user = auth.create_user(ua["login"], "nagranie-" + scn["id"], "dyzurny", ua["name"], None, ua.get("area", "pl"))
        asks = sorted(scn.get("asks", []))
        steps = sorted(scn["steps"], key=lambda s: s["t"])
        for st in steps:
            while asks and asks[0] <= st["t"]:
                self._ask(asks.pop(0), user)
            _shift(st["t"] - self.t)
            self.t = st["t"]
            t = st["t"]
            if "create" in st:
                c = st["create"]
                inc = live.create(user, c["kind"], c["lat"], c["lon"], c.get("title"), c.get("address"), c.get("note"),
                                  c.get("priority", 2), "exercise")
                n = len(self.ids) + 1
                self.ids[n] = inc["id"]
                base = {k: inc[k] for k in ("id", "kind", "kind_label", "title", "lat", "lon", "h3", "address", "area_id", "kppsp_id",
                                            "woj_id", "priority", "priority_label", "status", "mode")}
                near = live.nearest_units(c["lat"], c["lon"], limit=10, mode="exercise")
                self.status[inc["id"]] = inc["status"]
                self.events.append({"t": t, "type": "create", "incident": base, "nearest": near})
                for l in inc["log"]:
                    reports.on_log(inc["id"], l["id"])
                self._diff(t, collect_keys=st.get("keys"))
            elif "observe" in st:
                observer.check_incident(live.get(self.ids[st["observe"]]))
                self._diff(t, collect_keys={"nodisp": st["key"]} if st.get("key") else None)
            elif "decide" in st:
                pid = self.keys[st["decide"]]
                self.P.decide(pid, user, bool(st.get("accept", True)))
                if st.get("accept", True):
                    self.decided[st["decide"]] = t
                self._diff(t, discard=True)          # skutki przyjęcia składa odtwarzacz z parametrów propozycji
            elif "stage" in st:
                s = st["stage"]
                uid = self._unit(s["unit"])
                live.dispatch_status(self.ids[s["incident"]], uid, s["stage"], user)
                self._diff(t, extra=self._dep(st))
            elif "log" in st:
                lg = st["log"]
                iid = self.ids[lg["incident"]]
                if st.get("unless"):
                    self.events.append({"t": t, "type": "log", "iid": iid, "unless": self.keys.get(st["unless"]),
                                        "entry": {"id": -int(t * 10), "kind": lg["kind"], "kind_label": live.LOG_KINDS[lg["kind"]],
                                                  "author_kind": "human", "author_name": ua["name"], "text": lg["text"]}})
                    continue
                r = live.add_log(iid, user, lg["text"], lg.get("kind", "meldunek"))
                reports.on_log(iid, r["id"])
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
            for k in (st.get("keys") or {}).values():
                if k not in self.keys:
                    log.warning("krok t=%s: brak propozycji dla klucza %s", t, k)
        for a in asks:
            self._ask(a, user)
        drafts = {str(n): reports.draft_report(iid)["text"] for n, iid in self.ids.items()}
        missing = [k for k in {s.get("requires") for s in steps if s.get("requires")} if k not in self.keys]
        if missing:
            raise RuntimeError(f"brak propozycji dla kluczy: {missing}")
        from .ai import providers
        return {"id": scn["id"], "title": scn["title"], "description": scn["description"], "area_id": scn.get("area_id"),
                "duration_s": scn["duration_s"], "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "provider": providers.provider_name() if providers.model_available() else "offline",
                "user_name": ua["name"], "keys": self.keys, "events": self.events, "chats": self.chats, "drafts": drafts,
                "questions": scn.get("questions", [])}

    def _unit(self, ref: str) -> str:
        if ref.startswith("@"):
            p = self.P.get(self.keys[ref[1:]])
            return p["params"]["unit_id"]
        return ref

    def _ask(self, t: float, user: dict) -> None:
        from .ai import providers, tools
        for q in self.scn.get("questions", []):
            iid = self.ids.get(q["incident"]) if q.get("incident") else None
            if q.get("incident") and iid is None:
                continue
            ctx = tools.Ctx(user=user, area_id=user["area_id"], incident_id=iid)
            evs = [e for e in providers.chat(ctx, q["q"]) if e["type"] != "proposal"]
            self.chats.setdefault(q["q"], []).append({"t": t, "events": evs})


def record(path: Path) -> dict:
    from psycopg_pool import ConnectionPool
    from .ai import store
    from .config import DATABASE_URL
    scn = json.loads(path.read_text(encoding="utf-8"))
    with db.conn() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA}")
    old = db._pool
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=4, open=True, kwargs={"options": f"-c search_path={SCHEMA},public"})
    db._pool = pool
    flags = [(auth, "_DDL_DONE"), (team, "_DONE"), (live, "_DONE"), (store, "_DONE")]
    for m, f in flags:
        setattr(m, f, False)
    try:
        return Recorder(scn).run()
    finally:
        db._pool = old
        pool.close()
        for m, f in flags:
            setattr(m, f, False)
        with db.conn() as c:
            c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def run(out: Path = OUT_DEFAULT, only: list[str] | None = None) -> list[dict]:
    idx = []
    for p in scenarios():
        if only and p.stem not in only and json.loads(p.read_text())["id"] not in only:
            continue
        rec = record(p)
        f = out / "live" / f"{rec['id']}.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(rec, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
        idx.append({k: rec[k] for k in ("id", "title", "description", "duration_s", "recorded_at", "provider", "area_id")})
        log.info("nagranie %s: %d zdarzeń, %d propozycji, %d pytań → %s", rec["id"], len(rec["events"]),
                 sum(e["type"] == "proposal" for e in rec["events"]), len(rec["chats"]), f)
    (out / "live").mkdir(parents=True, exist_ok=True)
    (out / "live" / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    return idx


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    a = sys.argv[1:]
    out = OUT_DEFAULT
    if "--out" in a:
        i = a.index("--out")
        out = Path(a[i + 1])
        a = a[:i] + a[i + 2:]
    run(out, a or None)
