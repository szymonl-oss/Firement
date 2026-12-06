"""Ćwiczenie na żywo w demo statycznym: nagranie przebiegu scenariusza przez prawdziwy backend.

`python -m pozoga.live_record [scenariusz …] [--out web/public/data]` — każdy scenariusz z `live_scenarios/*.json`
przechodzi przez dziennik akcji (X1), odczyt meldunków, obserwatora i asystenta (X2–X4) w trybie ćwiczenia, w osobnym
schemacie bazy (rejestr sił tylko do odczytu, nic nie zostaje w bazie). Dostawca AI: jak skonfigurowano
(bez klucza — `offline`). Wynik: `live/<id>.json` + `live/index.json` dla odtwarzacza w przeglądarce.

Format: zdarzenia z czasem scenariusza `t` (s). Zdarzenia zależne od decyzji człowieka mają `requires` (klucz
propozycji) i `dt` (odstęp od jej przyjęcia) — odtwarzacz puszcza je dopiero po przyjęciu propozycji przez
oglądającego; `unless` — tylko gdy propozycji nie przyjęto. Skutki przyjęcia (dysponowanie, etap, status, wpis)
odtwarzacz składa sam z parametrów propozycji, więc decyzje oglądającego naprawdę zmieniają przebieg.

Kroki scenariusza: `create`, `observe`, `decide`, `stage`, `log` (dziennik akcji, X5) oraz `calls` (zgłoszenia do
kolejki), `plan` (planer przydziału; `accept` — nagranie przyjmuje trasy, żeby zastępy były zajęte), `tactical`
(warunki z miejsca, rysunek), `forces` (obserwator sił: przesunięcia), a dla spektrum PSP (Z): `ewid` (rodzaj, parametry
wielkości), `hazmat` (substancja i strefy od KDR), `casualties` (karty START: `add`, `update` wg kolejności), `checklist`
(działania z pkt 16), `stage_all` (etap wszystkich zastępów z propozycji zestawu wg wytycznych), `report` (migawka IzZ)
`close_route` (zamknięcie drogi na trasie jadącego zastępu) i `terrain` (plan terenowy AI: trasy sił, ewakuacja, terminy, SD/PPS — wymaga grafu drogowego, bez niego pomijany).
Rój agentów (H): `swarm` (takt roju po wskazanych zdarzeniach, opcjonalnie tylko wybrani agenci; zapisuje stan
agentów i fakty), `forecast` (prognoza ćwiczeniowa dla Prognosty: zmiana wiatru, komórka burzowa — dane ćwiczeniowe),
`autonomy` (poziom agenta przy zdarzeniu), `undo` (cofnięcie czynności autopilota). Uwagi Krytyka i propozycje
zastąpione planem sił trafiają do nagrania jako osobne zdarzenia. Nagranie zawiera też obrazy taktyczne zdarzeń,
macierz dojazdów zastępów do komórek komend (`cover` — odtwarzacz liczy z niej pokrycie po decyzjach oglądającego)
i stałe kolejki (`settings`).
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

# propozycje planu terenowego, których skutki (obiekty mapy) odtwarzacz składa z decyzji oglądającego
TERRAIN_KINDS = {"miejsce_sd", "miejsce_pps", "plan_ewakuacji", "ewakuacja_termin", "trasa"}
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
    if db.query_rows("SELECT to_regclass('swarm_fact') r")[0]["r"]:      # fakty roju starzeją się z czasem scenariusza
        db.execute(f"""UPDATE swarm_fact SET at = at - interval '{iv}', valid_to = valid_to - interval '{iv}',
                       value = CASE WHEN value ? 'at' THEN jsonb_set(value, '{{at}}',
                                    to_jsonb(((value->>'at')::timestamptz - interval '{iv}')::text)) ELSE value END""")
    for tbl, cols in (("op_call", ("at", "updated_at", "done_at")), ("op_feature", ("at", "removed_at")),
                      ("op_move", ("at", "ended_at"))):
        if db.query_rows("SELECT to_regclass(%s) r", (tbl,))[0]["r"]:
            db.execute(f"UPDATE {tbl} SET " + ", ".join(f"{c} = {c} - interval '{iv}'" for c in cols))


def _unit_info(uid: str) -> dict:
    r = db.query_rows("""SELECT u.name, u.kind, coalesce((SELECT jsonb_object_agg(e.type, e.count) FROM ops_equipment e
                                                            WHERE e.unit_id = u.id), '{}') equipment
                         FROM ops_unit u WHERE u.id = %s""", (uid,))
    return {"unit_name": r[0]["name"], "unit_kind": r[0]["kind"], "equipment": r[0]["equipment"]} if r else {}


def _iso(r: dict) -> dict:
    return json.loads(json.dumps(r, default=str))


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
        self.hide_feats: set[int] = set()       # obiekty mapy z przyjętych w nagraniu propozycji terenowych
        self.seen_log: set[int] = set()
        self.disp: dict[tuple, str] = {}
        self.status: dict[int, str] = {}
        self.seen_prop: set[int] = set()
        self.t = 0.0
        self.chats: dict[str, list] = {}
        self.ids: dict[int, int] = {}           # numer zdarzenia w scenariuszu → id w bazie
        self.crit: dict[int, str] = {}          # uwagi Krytyka już zapisane (id propozycji → podpis)
        self.sup: set[int] = set()              # propozycje zastąpione (planem sił) już zapisane

    # ---------------------------------------------------------------- różnice stanu → zdarzenia
    def _auto(self) -> tuple[dict[int, int], set[int]]:
        """Czynności wykonane przez AI samodzielnie (autonomia „z oknem Cofnij”): wpis → numer czynności (odtwarzacz
        przekreśla je przy „Cofnij”) i obiekty mapy (składa je odtwarzacz z parametrów — nie do migawek)."""
        logs: dict[int, int] = {}
        feats: set[int] = set()
        for p in db.query_rows("SELECT id, effects FROM ai_proposal WHERE auto AND effects IS NOT NULL"):
            for lid in (p["effects"] or {}).get("logs") or []:
                logs[int(lid)] = p["id"]
            feats |= {int(f) for f in (p["effects"] or {}).get("features") or []}
        return logs, feats

    def _diff(self, t: float, extra: dict | None = None, collect_keys: dict | None = None, discard: bool = False) -> list[dict]:
        out = []
        auto_logs, _ = self._auto()
        # zdarzenia utworzone przez AI z pilnego zgłoszenia (nie: z przydziału kolejki — te odtwarzacz składa ze zgłoszeń)
        ai_inc = {r["incident_id"] for r in db.query_rows(
            """SELECT c.incident_id FROM ai_proposal p JOIN op_call c ON c.id = (p.params->>'call_id')::bigint
               WHERE p.kind = 'zdarzenie_ze_zgloszenia' AND p.status = 'przyjęta' AND c.incident_id IS NOT NULL""")} \
            if db.query_rows("SELECT to_regclass('op_call') r")[0]["r"] else set()
        for r in db.query_rows("SELECT id FROM op_incident ORDER BY id"):
            iid = r["id"]
            d = live.detail(iid)
            if iid in ai_inc and iid not in self.status and iid not in self.ids.values():
                base = {k: d.get(k) for k in ("id", "kind", "kind_label", "title", "lat", "lon", "h3", "address", "area_id",
                                              "kppsp_id", "woj_id", "priority", "priority_label", "status", "mode")}
                out.append({"type": "create", "incident": base,
                            "nearest": live.nearest_units(d["lat"], d["lon"], limit=10, mode="exercise")})
                self.ids[len(self.ids) + 1] = iid      # kolejne kroki scenariusza wskazują je numerem jak utworzone ręcznie
            if self.status.get(iid) != d["status"]:
                if iid in self.status:
                    out.append({"type": "status", "iid": iid, "status": d["status"]})
                self.status[iid] = d["status"]
            for l in d["log"]:
                if l["id"] not in self.seen_log:
                    self.seen_log.add(l["id"])
                    e = self._entry(l)
                    if l["id"] in auto_logs and not (e.get("data") or {}).get("proposal"):
                        e["data"] = {**(e.get("data") or {}), "proposal": auto_logs[l["id"]]}
                    out.append({"type": "log", "iid": iid, "entry": e})
            for x in d["dispatches"]:
                k = (iid, x["unit_id"])
                if self.disp.get(k) != x["status"]:
                    self.disp[k] = x["status"]
                    out.append({"type": "stage", "iid": iid, "unit_id": x["unit_id"], "stage": x["status"],
                                "dispatch": {k2: x.get(k2) for k2 in ("unit_id", "unit_name", "unit_kind", "minutes", "equipment", "note")}})
        seen_n: dict[str, int] = {}
        for p in db.query_rows("SELECT * FROM ai_proposal ORDER BY id"):
            if p["id"] in self.seen_prop:
                continue
            self.seen_prop.add(p["id"])
            pp = self.P._out(p)
            pp = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in pp.items()}
            if pp["params"].get("unit_id"):
                pp["params"] = {**pp["params"], **_unit_info(pp["params"]["unit_id"])}
            if pp["params"].get("unit_ids"):     # zestaw wg wytycznych: odtwarzacz dysponuje każdy zastęp
                mins = pp["params"].get("minutes") or {}
                pp["params"] = {**pp["params"], "units": [{"unit_id": u, "minutes": mins.get(u), **_unit_info(u)}
                                                         for u in pp["params"]["unit_ids"]]}
            nd = _norm_dedup(p["dedup"], p["incident_id"])
            pp["rule"] = (nd or "").split(":")[0] or None
            for pat0, key in (collect_keys or {}).items():
                pat, _, nth = pat0.partition("#")          # „pakiet:*#2” — druga pasująca propozycja (np. drugi zastęp)
                if nd == pat or (pat == "*" and key not in self.keys) or (pat.endswith("*") and len(pat) > 1
                                                                         and (nd or "").startswith(pat[:-1]) and key not in self.keys):
                    if nth:
                        seen_n[pat0] = seen_n.get(pat0, 0) + 1
                        if seen_n[pat0] != int(nth):
                            continue
                    self.keys[key] = p["id"]
                    if p["auto"] and p["status"] == "przyjęta":     # czynność wykonana przez AI = „przyjęta” w chwili t
                        self.decided.setdefault(key, round(t, 1))
            out.append({"type": "proposal", "p": pp})
        for p in db.query_rows("SELECT id, critique, superseded_by, decision_note FROM ai_proposal WHERE critique IS NOT NULL "
                               "OR superseded_by IS NOT NULL ORDER BY id"):
            sig = json.dumps(p["critique"], ensure_ascii=False, sort_keys=True) if p["critique"] else None
            if sig and self.crit.get(p["id"]) != sig:
                self.crit[p["id"]] = sig
                out.append({"type": "critique", "pid": p["id"], "critique": p["critique"]})
            if p["superseded_by"] and p["id"] not in self.sup:
                self.sup.add(p["id"])
                out.append({"type": "supersede", "pid": p["id"], "by": p["superseded_by"], "note": p["decision_note"]})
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

    @staticmethod
    def _wind_from(iid: int, v) -> float:
        """Kierunek wiatru w kroku `forecast`: liczba [°] albo „@sd”, „@pps+180” — azymut od zdarzenia do ostatniego
        obiektu danego rodzaju na mapie (+ przesunięcie). „@sd” = obiekt pod wiatr, „@sd+180” = wiatr niesie dym na obiekt.
        Dzięki temu ćwiczenie nie zależy od tego, który wariant miejsca wybrał plan terenowy w dniu nagrania."""
        if not isinstance(v, str):
            return float(v)
        from .swarm.agents.forecast import bearing
        kind, _, off = v.lstrip("@").partition("+")
        inc = live.get(iid)
        r = db.query_rows("SELECT geom FROM op_feature WHERE incident_id = %s AND kind = %s AND removed_at IS NULL "
                          "ORDER BY id DESC LIMIT 1", (iid, kind))
        if not r or (r[0]["geom"] or {}).get("type") != "Point":
            log.warning("forecast: brak obiektu %s przy zdarzeniu %s — wiatr z 270°", kind, iid)
            return 270.0
        x, y = r[0]["geom"]["coordinates"][:2]
        return round((bearing(inc["lat"], inc["lon"], y, x) + float(off or 0)) % 360, 1)

    def _dep(self, step: dict) -> dict:
        if step.get("requires"):
            k = step["requires"]
            if k not in self.decided:
                raise RuntimeError(f"krok t={step['t']} wymaga „{k}”, którego nagranie nie przyjęło")
            return {"requires": self.keys[k], "dt": round(step["t"] - self.decided[k], 1)}
        return {}

    # ---------------------------------------------------------------- przebieg
    def run(self) -> dict:
        from . import actions, calls, casualties, ewidencja, forces_live, hazmat, tactical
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
                self._tactical(t, inc["id"])
            elif "observe" in st:
                inc = live.get(self.ids[st["observe"]])
                observer.check_incident(inc)
                tactical.check(inc)
                if scn.get("psp_rules"):          # reguły Z tylko w scenariuszach, które je ćwiczą (starsze nagrania bez zmian)
                    self._observe_z(inc["id"])
                self._diff(t, collect_keys={"nodisp": st["key"]} if st.get("key") else None)
            elif "calls" in st:
                for c in st["calls"]:
                    row = calls.create(user, c["text"], c["lat"], c["lon"], c.get("address"), "exercise")
                    self.events.append({"t": t, "type": "call", "c": _iso(row)})
                n0 = set(self.ids.values())
                self._diff(t, collect_keys=st.get("keys"))
                for iid in set(self.ids.values()) - n0:     # zdarzenie utworzone przez AI z pilnego zgłoszenia — mapa taktyczna
                    self._tactical(t, iid)
            elif "plan" in st:
                made = calls.plan(None, "exercise")["proposals"]
                self._diff(t, collect_keys=st.get("keys"))
                if st.get("accept"):
                    # nagranie przyjmuje trasy (zastępy zajęte → luka pokrycia dalej); skutki składa odtwarzacz
                    for p in made:
                        if p["kind"] == "przydzial":
                            self.P.decide(p["id"], user, True)
                    self._diff(t, discard=True)
            elif "tactical" in st:
                tc = st["tactical"]
                iid = self.ids[tc["incident"]]
                if tc.get("conditions"):
                    tactical.set_conditions(iid, user, **tc["conditions"])
                for f in tc.get("features", []):
                    tactical.add_feature(iid, user, f["kind"], f["geom"], f.get("label"))
                tactical.check(live.get(iid))
                self._diff(t, collect_keys=st.get("keys"))
                self._tactical(t, iid)
            elif "terrain" in st:
                # plan terenowy (AI): trasy sił, zamknięcia, ewakuacja, terminy, SD/PPS → propozycje + obraz taktyczny z planem
                from .routing import plan as terrain
                iid = self.ids[st["terrain"]]
                try:
                    terrain.observe(live.get(iid), now=datetime.now(timezone.utc), force=True)
                except Exception as e:  # noqa: BLE001 — brak grafu drogowego nie zatrzymuje nagrania (plan pominięty)
                    log.warning("plan terenowy #%s: %s", iid, e)
                self._diff(t, collect_keys=st.get("keys"))
                self._tactical(t, iid)
            elif "close_route" in st:
                # zamknięcie drogi na trasie jadącego zastępu (np. drzewo z meldunku patrolu) — punkt w ułamku `frac` jego trasy
                # z ostatniego planu terenowego; kolejny krok `terrain` daje propozycję zmiany trasy
                from .routing import plan as terrain
                c = st["close_route"]
                iid = self.ids[c["incident"]]
                uid = self._unit(c["unit"]) if c.get("unit") else None
                d = terrain.latest(iid) or {}
                rs = [r for r in ((d.get("approach") or {}).get("routes") or []) if r.get("geometry")
                      and (uid is None or r["unit_id"] == uid)]
                if rs:
                    pts = rs[0]["geometry"]["coordinates"]
                    pt = pts[min(len(pts) - 1, max(0, int(len(pts) * float(c.get("frac", 0.5)))))]
                    tactical.add_feature(iid, user, "zamkniecie", {"type": "Point", "coordinates": [round(pt[0], 6), round(pt[1], 6)]},
                                         c.get("label") or "droga zamknięta")
                    self._diff(t, collect_keys=st.get("keys"))
                    self._tactical(t, iid)
                else:
                    log.warning("close_route: brak trasy zastępu %s w planie #%s", uid, iid)
            elif "forces" in st:
                forces_live.observe()
                self._diff(t, collect_keys=st.get("keys"))
            elif "ewid" in st:
                e = st["ewid"]
                iid = self.ids[e["incident"]]
                b = {k: e.get(k) for k in ("category", "subtype", "mz_types", "af_type", "flags", "params")}
                live.set_psp(iid, user, **b)
                self.events.append({"t": t, "type": "ewid", "iid": iid, "data": {k: v for k, v in b.items() if v is not None}})
                self._observe_z(iid)
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
            elif "hazmat" in st:
                h = st["hazmat"]
                iid = self.ids[h["incident"]]
                hazmat.set_hazmat(iid, user, **{k: v for k, v in h.items() if k != "incident"})
                self._observe_z(iid)
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
                self._tactical(t, iid)
            elif "casualties" in st:
                c = st["casualties"]
                iid = self.ids[c["incident"]]
                for b in c.get("add", []):
                    casualties.add(iid, user, b)
                rows = casualties.list_(iid)
                for u in c.get("update", []):
                    casualties.update(iid, rows[u["n"] - 1]["id"], user, {k: v for k, v in u.items() if k != "n"})
                self.events.append({"t": t, "type": "cas", "iid": iid, "data": {"items": _iso({"x": casualties.list_(iid)})["x"]}})
                self._observe_z(iid)
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
            elif "checklist" in st:
                c = st["checklist"]
                iid = self.ids[c["incident"]]
                for code in c["codes"]:
                    actions.toggle(iid, user, code, True)
                self.events.append({"t": t, "type": "act", "iid": iid, "data": _iso({"x": live.detail(iid)["actions"]})["x"]})
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
            elif "stage_all" in st:
                s = st["stage_all"]
                p = self.P.get(self.keys[s["key"]])
                for uid in p["params"].get("unit_ids") or [p["params"]["unit_id"]]:
                    live.dispatch_status(self.ids[s["incident"]], uid, s["stage"], user)
                self._diff(t, extra=self._dep(st))
            elif "report" in st:
                r = st["report"]
                iid = self.ids[r["incident"]]
                if r.get("fields"):
                    ewidencja.save(iid, user, r["fields"])
                self.events.append({"t": t, "type": "report", "iid": iid, "data": _iso(ewidencja.get(iid))})
                self._diff(t, extra=self._dep(st))
            elif "swarm" in st:
                # takt roju: wszyscy agenci (albo `only`) po wskazanych zdarzeniach; propozycje z podpisem agenta, czynności
                # autopilota (wpis + oznaczenie auto), uwagi Krytyka, plan sił — oraz migawka stanu roju i obraz taktyczny
                from .swarm import coordinator
                sw = st["swarm"]
                ids = [self.ids[n] for n in (sw.get("incidents") or list(self.ids))]
                coordinator.tick(ids, only=set(sw["only"]) if sw.get("only") else None)
                self._diff(t, extra=self._dep(st), collect_keys=st.get("keys"))
                for iid in ids:
                    self._swarm(t, iid)
                    self._tactical(t, iid)
            elif "forecast" in st:
                from .swarm.agents import forecast
                f = st["forecast"]
                iid = self.ids[f["incident"]]
                wind = [{**w, "from": self._wind_from(iid, w["from"])} for w in f.get("wind") or []] or None
                forecast.set_exercise(iid, wind, f.get("storm"),
                                      f.get("note") or "dane ćwiczeniowe")
            elif "autonomy" in st:
                from .swarm import blackboard
                a = st["autonomy"]
                if a.get("area"):                  # poziom dla całej komendy / województwa — dziedziczą nowe zdarzenia
                    blackboard.set_level(a.get("agent", "*"), a["level"], f"area:{a['area']}", user)
                    self.events.append({"t": t, "type": "level", "area": a["area"], "agent": a.get("agent", "*"), "level": a["level"]})
                else:
                    blackboard.set_level(a["agent"], a["level"], f"incident:{self.ids[a['incident']]}", user)
                    self._swarm(t, self.ids[a["incident"]])
            elif "confirm" in st:              # dyżurny potwierdza czynność AI (zdejmuje „AI — do potwierdzenia”)
                from .ai import autonomy
                pid = self.keys.get(st["confirm"])
                if pid is None:
                    log.warning("krok t=%s: potwierdzenie %s pominięte — brak czynności", t, st["confirm"])
                    continue
                try:
                    autonomy.confirm(pid, user)
                except ValueError as e:
                    log.warning("krok t=%s: potwierdzenie %s: %s", t, st["confirm"], e)
                    continue
                self.events.append({"t": t, "type": "confirm", "pid": pid})
                self._diff(t)
            elif "undo" in st:
                pid = self.keys.get(st["undo"])
                if pid is None:
                    log.warning("krok t=%s: cofnięcie %s pominięte — brak czynności", t, st["undo"])
                    continue
                self.P.undo(pid, user)
                self.events.append({"t": t, "type": "undo", "pid": pid})
                self._diff(t, discard=True)
            elif "decide" in st:
                pid = self.keys.get(st["decide"])
                if pid is None:     # propozycja nie powstała (np. inne dane w CI) — ćwiczenie nagrywamy dalej bez tej decyzji
                    log.warning("krok t=%s: decyzja %s pominięta — brak propozycji", t, st["decide"])
                    continue
                f0 = (db.query_rows("SELECT coalesce(max(id), 0) m FROM op_feature")[0]["m"]
                      if (self.P.get(pid) or {}).get("kind") in TERRAIN_KINDS else None)
                self.P.decide(pid, user, bool(st.get("accept", True)))
                if f0 is not None:   # obiekty z przyjętej propozycji terenowej składa odtwarzacz — nie do migawek mapy
                    self.hide_feats |= {r["id"] for r in db.query_rows("SELECT id FROM op_feature WHERE id > %s", (f0,))}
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
                "questions": scn.get("questions", []), "cover": self._cover(), "settings": self._settings(),
                "agents": self._agents()}

    def _agents(self) -> list[dict]:
        from .swarm.agent import LEVEL_LABEL, ordered
        return [{**a.card(), "level": "auto", "level_label": LEVEL_LABEL["auto"], "sees": [], "last_error": None,
                 "last_tick": None, "last_ms": None, "pending": 0, "total": 0, "auto": 0} for a in ordered()]

    def _observe_z(self, iid: int) -> None:
        """Reguły obserwatora spektrum PSP: zestaw wg wytycznych, poszkodowani „czerwoni”, ewakuacja ze strefy."""
        from . import casualties, dispatch_rules, hazmat
        inc = live.get(iid)
        for f in (dispatch_rules.observe, casualties.observe, hazmat.observe):
            try:
                f(inc)
            except Exception as e:  # noqa: BLE001 — jedna reguła nie zatrzymuje nagrania
                log.warning("obserwator %s #%s: %s", f.__module__, iid, e)

    def _swarm(self, t: float, iid: int) -> None:
        """Migawka roju dla odtwarzacza: karty agentów z poziomem i „co widzi”, fakty (bez dużych geometrii)."""
        from .swarm import coordinator
        try:
            s = coordinator.status(live.get(iid), limit=1)
        except Exception as e:  # noqa: BLE001
            log.warning("rój #%s: %s", iid, e)
            return
        facts = [{k: f[k] for k in ("agent", "key", "at")} | {"value": {k: v for k, v in (f["value"] or {}).items() if k != "geometry"}}
                 for f in s["facts"] if f["key"] != "prognoza_punkt"]
        agents = [{k: a[k] for k in ("id", "name", "role", "icon", "scope", "order", "level", "level_label", "sees", "last_error")}
                  for a in s["agents"]]
        self.events.append({"t": t, "type": "swarm", "iid": iid, "snap": json.loads(json.dumps(
            {"t": t, "agents": agents, "facts": facts}, default=str))})

    def _tactical(self, t: float, iid: int) -> None:
        from . import tactical
        try:
            snap = tactical.tactical(iid)
        except Exception as e:  # noqa: BLE001 — brak warstw nie zatrzymuje nagrania
            log.warning("mapa taktyczna #%s: %s", iid, e)
            return
        hide = self.hide_feats | self._auto()[1]
        snap["features"] = [f for f in snap.get("features", []) if f.get("id") not in hide]
        self.events.append({"t": t, "type": "tactical", "iid": iid, "snap": json.loads(json.dumps(snap, default=str))})
        try:    # plan działań zdarzenia zmienia się razem z akcją — migawka przy każdej zmianie obrazu taktycznego
            from . import incident_plan
            p = incident_plan.build(iid, tac=snap)
            self.events.append({"t": t, "type": "plan", "iid": iid, "plan": json.loads(json.dumps(p, default=str))})
        except Exception as e:  # noqa: BLE001 — plan to dodatek, nie wstrzymuje nagrania
            log.warning("plan działań #%s: %s", iid, e)

    def _settings(self) -> dict:
        from . import calls, forces_live
        return {"work_min": calls.WORK_MIN, "incident_kind": calls.INCIDENT_KIND, "rotate_min": forces_live.ROTATE_MIN,
                "cover_min": forces_live.COVER_MIN, "cover_lost": forces_live.COVER_LOST}

    def _cover(self) -> list[dict]:
        """Macierz dojazdów zastępów KSRG do komórek komendy (obszar ćwiczenia i komendy z propozycji przesunięcia):
        odtwarzacz liczy z niej pokrycie „teraz” po decyzjach oglądającego, tak jak serwer."""
        import numpy as np
        from . import forces_live as F
        props = [e["p"] for e in self.events if e["type"] == "proposal" and e["p"]["kind"] == "przesuniecie"]
        kps = sorted({k for k in [self.scn.get("area_id")] + [p["params"].get("kppsp_id") for p in props]
                      if k and k.startswith("kppsp:")})
        out = []
        for kp in kps:
            try:
                cv = F.Cover([kp], "exercise")
            except LookupError:
                continue
            ready = [u["status"] != "wyłączona" for u in cv.units]
            rows = {}
            for p in props:
                q = p["params"]
                if q.get("kppsp_id") != kp or q["unit_id"] not in cv.idx:
                    continue
                u = cv.units[cv.idx[q["unit_id"]]]
                st = q.get("to_station_id")
                reach = cv.reach if st is None or any(k[0] == st for k in cv.reach) else {**cv.reach, **F._reach([st], cv.cells)}
                rows[str(p["id"])] = [round(float(x), 1) for x in F._row(u["kind"], st, q["to_lat"], q["to_lon"], cv.cells, reach,
                                                                          cv.clat, cv.clon)]
            out.append({"kppsp_id": kp, "name": F.kp_name(kp),
                        "cells": [{"h3": c["h3"], "pop": int(c["pop"])} for c in cv.cells],
                        "units": [{"id": u["id"], "name": u["name"], "kind": u["kind"], "kppsp_id": u["kppsp_id"],
                                   "lat": round(u["lat"], 5), "lon": round(u["lon"], 5), "ready": r}
                                  for u, r in zip(cv.units, ready)],
                        "T": [[round(float(x), 1) for x in row] for row in np.asarray(cv.T)], "moves": rows})
        return out

    def _unit(self, ref: str) -> str:
        if ref.startswith("@"):
            k, _, i = ref[1:].partition("#")
            p = self.P.get(self.keys[k])
            return p["params"]["unit_ids"][int(i)] if i else p["params"]["unit_id"]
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
    from . import actions, calls, casualties, ewidencja, forces_live, objects, tactical
    from .ai import store
    from .config import DATABASE_URL
    from .routing import plan as terrain
    scn = json.loads(path.read_text(encoding="utf-8"))
    with db.conn() as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE; CREATE SCHEMA {SCHEMA}")
    old = db._pool
    pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=4, open=True, kwargs={"options": f"-c search_path={SCHEMA},public"})
    db._pool = pool
    flags = [(auth, "_DDL_DONE"), (team, "_DONE"), (live, "_DONE"), (store, "_DONE"), (calls, "_DONE"), (tactical, "_DONE"),
             (forces_live, "_DONE"), (casualties, "_DONE"), (actions, "_DONE"), (ewidencja, "_DONE"), (objects, "_DONE"),
             (terrain, "_DONE")]
    for m, f in flags:
        setattr(m, f, False)
    # poziom autonomii nagrania: „autonomy” w scenariuszu (domyślnie „auto” — pakiet startowy przy każdym zdarzeniu);
    # starsze ćwiczenia pokazują pracę na propozycjach („auto_low”, bez pakietu przy tworzeniu)
    import os
    env_old = {k: os.environ.get(k) for k in ("POZOGA_AUTONOMY_DEFAULT", "POZOGA_AUTONOMY_ON_CREATE")}
    lvl = scn.get("autonomy", "auto")
    os.environ["POZOGA_AUTONOMY_DEFAULT"] = lvl
    os.environ["POZOGA_AUTONOMY_ON_CREATE"] = "1" if lvl == "auto" else "0"
    try:
        rec = Recorder(scn).run()
        rec["autonomy"] = lvl
        try:      # zestawienie dobowe ćwiczenia (Służba → Zestawienie dobowe w demo): liczone w schemacie nagrania
            from . import daily
            # doby wyznaczone ze zdarzeń nagrania, nie z zegara: nagranie tuż przed północą (czas PL) inaczej
            # trafiałoby na pustą następną dobę
            span = db.query_rows("SELECT min(created_at) AS a, max(created_at) AS b FROM op_incident WHERE mode = 'exercise'")
            a, b = (span[0]["a"], span[0]["b"]) if span and span[0]["a"] else (None, None)
            kw = {"day": b.astimezone(daily.TZ).date(), "days": (b.astimezone(daily.TZ).date() - a.astimezone(daily.TZ).date()).days + 1} if a else {}
            rec["daily"] = json.loads(json.dumps(daily.summary(scn.get("area_id") or "pl", mode="exercise", **kw), default=str))
        except Exception as e:  # noqa: BLE001
            log.warning("zestawienie dobowe %s: %s", scn["id"], e)
        return rec
    finally:
        for k, v in env_old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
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
        try:
            rec = record(p)
        except Exception as e:  # noqa: BLE001 — jeden scenariusz nie wstrzymuje pozostałych (potok demo)
            log.exception("nagranie %s nie powiodło się: %s", p.stem, e)
            if only:
                raise
            continue
        dly = rec.pop("daily", None)
        if dly:
            dly["exercise"] = {"id": rec["id"], "title": rec["title"]}
            (out / "daily" / "exercise").mkdir(parents=True, exist_ok=True)
            (out / "daily" / "exercise" / f"{rec['id']}.json").write_text(json.dumps(dly, ensure_ascii=False), encoding="utf-8")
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
