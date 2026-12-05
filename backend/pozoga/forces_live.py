"""Siły w akcji: tablica „kto gdzie”, czas pracy i podmiana zastępów, pokrycie rejonu na żywo, przesunięcia sił.

* Tablica: zastępy w akcji (zdarzenia i trasy z kolejki zgłoszeń), etap, czas od zadysponowania i od dojazdu.
* Czas pracy: zastęp na miejscu dłużej niż `POZOGA_ROTATE_MIN` (domyślnie 240 min) → propozycja „podmiana” —
  najbliższy wolny zastęp; po jego dojeździe propozycja zwolnienia zmęczonego zastępu.
* Pokrycie: dla komórek siatki komendy najkrótszy dojazd wolnego zastępu KSRG (PSP z grafu drogowego `station_reach`,
  OSP z odległości) + czas wyjazdu; porównanie „bez akcji” vs „teraz” (zajęte zastępy, przesunięcia). Ludność poza
  progiem `POZOGA_COVER_MIN` (15 min), która przed akcją była w zasięgu = luka.
* Przesunięcie: przy luce ≥ `POZOGA_COVER_LOST` osób AI szuka wolnego zastępu (najchętniej z sąsiedniej komendy),
  którego przestawienie do pustej strażnicy domyka najwięcej luki przy najmniejszej stracie na miejscu wyjazdu —
  propozycja „przesuń”. Przyjęcie zapisuje przesunięcie (`op_move`); rejestr sił nie zmienia statusu (zastęp jest
  gotowy, tylko stoi gdzie indziej). Koniec przesunięcia — ręcznie.
Szacunki: graf drogowy bez korków; OSP — odległość × 1,4 przy 50 km/h; czas wyjazdu PSP 2 min, OSP 7 min.
"""
from __future__ import annotations

import logging
import math
import os

import numpy as np

from . import auth, db, live, team
from .delta.coverage import TURNOUT

log = logging.getLogger(__name__)
ROTATE_MIN = float(os.environ.get("POZOGA_ROTATE_MIN", "240"))
COVER_MIN = float(os.environ.get("POZOGA_COVER_MIN", "15"))
COVER_LOST = float(os.environ.get("POZOGA_COVER_LOST", "2000"))
SPEED_KMH = float(os.environ.get("POZOGA_MOVE_SPEED_KMH", "50"))   # założenie: średnia prędkość przejazdu bez trasy z grafu

DDL = """
CREATE TABLE IF NOT EXISTS op_move (id bigserial PRIMARY KEY, unit_id text NOT NULL, to_station_id bigint, to_name text,
  to_lat double precision NOT NULL, to_lon double precision NOT NULL, kppsp_id text, mode text NOT NULL DEFAULT 'real',
  note text, by_user int, at timestamptz NOT NULL DEFAULT now(), ended_at timestamptz, ended_by int);
CREATE INDEX IF NOT EXISTS op_move_open ON op_move (mode) WHERE ended_at IS NULL;
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        from .ai import store
        live.ensure()
        store.ensure()
        db.execute(DDL)
        _DONE = True


def _iso(r: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


def busy_units(mode: str) -> dict[str, dict]:
    """Zastępy zajęte w danym trybie: zadysponowane do zdarzeń i z trasą z kolejki zgłoszeń."""
    out = {r["unit_id"]: {"incident_id": r["incident_id"], "status": r["status"]} for r in db.query_rows(
        """SELECT d.unit_id, d.incident_id, d.status FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id
           WHERE d.status <> 'zakończony' AND i.mode = %s""", (mode,))}
    try:
        for r in db.query_rows("""SELECT DISTINCT unit_id FROM op_call WHERE mode = %s AND unit_id IS NOT NULL
                                  AND status IN ('przydzielone', 'w realizacji')""", (mode,)):
            out.setdefault(r["unit_id"], {"incident_id": None, "status": "trasa"})
    except Exception:  # noqa: BLE001 — kolejka jeszcze nie założona
        pass
    return out


def moves(mode: str | None = None, active: bool = True) -> list[dict]:
    ensure()
    where, p = ["true"], []
    if mode:
        where.append("m.mode = %s")
        p.append(mode)
    if active:
        where.append("m.ended_at IS NULL")
    rows = db.query_rows(f"""SELECT m.*, u.name unit_name, u.kind unit_kind, ST_Y(u.geom) from_lat, ST_X(u.geom) from_lon
                             FROM op_move m JOIN ops_unit u ON u.id = m.unit_id WHERE {' AND '.join(where)} ORDER BY m.id DESC""",
                         tuple(p))
    return [_iso(r) for r in rows]


# ------------------------------------------------------------------ tablica „kto gdzie”
def board(user: dict | None, ancestors, mode: str = "real") -> dict:
    ensure()
    rows = db.query_rows("""
        SELECT d.unit_id, d.status, d.incident_id, d.dispatched_at, d.onscene_at, d.minutes, u.name unit_name, u.kind unit_kind,
               i.title, i.kind inc_kind, i.area_id, i.kppsp_id, i.lat, i.lon,
               extract(epoch FROM now() - d.dispatched_at) / 60 since_dispatch,
               extract(epoch FROM now() - d.onscene_at) / 60 on_scene
        FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id JOIN ops_unit u ON u.id = d.unit_id
        WHERE d.status <> 'zakończony' AND i.mode = %s ORDER BY d.onscene_at NULLS LAST, d.dispatched_at""", (mode,))
    units = []
    for r in rows:
        if user is not None and not auth.in_area(user["area_id"], r["area_id"], ancestors):
            continue
        x = _iso(r)
        x["since_dispatch"] = round(float(r["since_dispatch"] or 0))
        x["on_scene"] = round(float(r["on_scene"])) if r["on_scene"] is not None else None
        x["rotate"] = x["on_scene"] is not None and x["on_scene"] >= ROTATE_MIN
        units.append(x)
    route = []
    try:
        for r in db.query_rows("""SELECT c.unit_id, u.name unit_name, u.kind unit_kind, count(*) n,
                                         count(*) FILTER (WHERE c.status = 'w realizacji') active, min(c.area_id) area_id
                                  FROM op_call c JOIN ops_unit u ON u.id = c.unit_id
                                  WHERE c.mode = %s AND c.status IN ('przydzielone', 'w realizacji') GROUP BY 1, 2, 3""", (mode,)):
            if user is None or auth.in_area(user["area_id"], r["area_id"], ancestors):
                route.append(_iso(r))
    except Exception:  # noqa: BLE001
        pass
    mv = [m for m in moves(mode) if user is None or not m["kppsp_id"] or auth.in_area(user["area_id"], m["kppsp_id"], ancestors)]
    kps: dict[str, int] = {}
    for u in units:
        kps[u["kppsp_id"] or "?"] = kps.get(u["kppsp_id"] or "?", 0) + 1
    return {"units": units, "routes": route, "moves": mv, "rotate_min": ROTATE_MIN, "by_kp": kps,
            "counts": {"in_action": len(units), "on_scene": sum(1 for u in units if u["status"] == "na miejscu"),
                       "rotate": sum(1 for u in units if u["rotate"]), "routes": len(route), "moves": len(mv)}}


# ------------------------------------------------------------------ pokrycie
def _cells(kppsp_ids: list[str]) -> list[dict]:
    return db.query_rows("""SELECT h3, coalesce(population, 0) pop, ST_Y(centroid) lat, ST_X(centroid) lon, kppsp_id
                            FROM grid_cell WHERE kppsp_id = ANY(%s)""", (kppsp_ids,))


def _units_near(cells: list[dict], pad_deg: float = 0.35) -> list[dict]:
    la = [c["lat"] for c in cells]
    lo = [c["lon"] for c in cells]
    return db.query_rows("""
        SELECT u.id, u.name, u.kind, u.status, u.station_id, ST_Y(u.geom) lat, ST_X(u.geom) lon,
               (SELECT g.kppsp_id FROM grid_cell g WHERE ST_Intersects(g.geom, u.geom) LIMIT 1) kppsp_id
        FROM ops_unit u WHERE u.geom IS NOT NULL AND (u.kind = 'PSP' OR u.ksrg)
          AND u.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)""",
                         (min(lo) - pad_deg * 1.6, min(la) - pad_deg, max(lo) + pad_deg * 1.6, max(la) + pad_deg))


def _reach(station_ids: list, cells: list[dict]) -> dict[tuple, float]:
    if not station_ids:
        return {}
    rows = db.query_rows("SELECT station_id, h3, minutes FROM station_reach WHERE station_id = ANY(%s) AND h3 = ANY(%s)",
                         ([int(s) for s in station_ids], [c["h3"] for c in cells]))
    return {(r["station_id"], r["h3"]): float(r["minutes"]) for r in rows}


def _row(kind: str, station_id, lat: float, lon: float, cells: list[dict], reach: dict, clat: np.ndarray,
         clon: np.ndarray) -> np.ndarray:
    """Czasy dojazdu [min] zastępu stojącego w (lat, lon) / strażnicy station_id do komórek, z czasem wyjazdu."""
    dy = (clat - lat) * 111.32
    dx = (clon - lon) * 111.32 * math.cos(math.radians(lat))
    est = np.hypot(dx, dy) * 1.4 / SPEED_KMH * 60
    if station_id is not None:
        r = np.array([reach.get((station_id, c["h3"]), np.nan) for c in cells])
        est = np.where(np.isnan(r), est, r)
    return est + TURNOUT.get(kind, 7.0)


class Cover:
    """Macierz dojazdów zastępów KSRG do komórek komend; pokrycie przed akcją i teraz."""

    def __init__(self, kppsp_ids: list[str], mode: str):
        self.mode = mode
        self.kps = set(kppsp_ids)
        self.cells = _cells(kppsp_ids)
        if not self.cells:
            raise LookupError("Brak komórek siatki dla komendy")
        self.units = _units_near(self.cells)
        self.clat = np.array([c["lat"] for c in self.cells])
        self.clon = np.array([c["lon"] for c in self.cells])
        self.pop = np.array([float(c["pop"]) for c in self.cells])
        self.busy = busy_units(mode)
        self.moved = {m["unit_id"]: m for m in moves(mode)}
        st = {u["station_id"] for u in self.units if u["kind"] == "PSP" and u["station_id"] is not None}
        st |= {m["to_station_id"] for m in self.moved.values() if m["to_station_id"] is not None}
        self.reach = _reach(list(st), self.cells)
        self.T = np.array([_row(u["kind"], u["station_id"] if u["kind"] == "PSP" else None, u["lat"], u["lon"], self.cells,
                                self.reach, self.clat, self.clon) for u in self.units]) if self.units else np.zeros((0, len(self.cells)))
        self.idx = {u["id"]: i for i, u in enumerate(self.units)}
        ready = np.array([(u["status"] == "gotowa") if mode == "real" else (u["status"] != "wyłączona") for u in self.units], bool)
        self.base_mask = ready | np.array([u["id"] in self.busy for u in self.units], bool)   # „bez akcji”
        self.now_mask = ready & ~np.array([u["id"] in self.busy for u in self.units], bool)
        self.now_T = self.T.copy()
        for uid, m in self.moved.items():
            if uid in self.idx:
                u = self.units[self.idx[uid]]
                self.now_T[self.idx[uid]] = _row(u["kind"], m["to_station_id"], m["to_lat"], m["to_lon"], self.cells, self.reach,
                                                 self.clat, self.clon)

    def best(self, T: np.ndarray, mask: np.ndarray) -> np.ndarray:
        if not mask.any():
            return np.full(len(self.cells), np.inf)
        return T[mask].min(axis=0)

    def summary(self) -> dict:
        base = self.best(self.T, self.base_mask)
        now = self.best(self.now_T, self.now_mask)
        ok_b, ok_n = base <= COVER_MIN, now <= COVER_MIN
        lost = ok_b & ~ok_n
        return {"cells": [{"h3": c["h3"], "pop": int(c["pop"]), "kppsp_id": c["kppsp_id"],
                           "base": round(float(base[i]), 1) if np.isfinite(base[i]) else None,
                           "now": round(float(now[i]), 1) if np.isfinite(now[i]) else None,
                           "state": "luka" if lost[i] else "ok" if ok_n[i] else "poza"} for i, c in enumerate(self.cells)],
                "pop": int(self.pop.sum()), "pop_base": int(self.pop[ok_b].sum()), "pop_now": int(self.pop[ok_n].sum()),
                "pop_lost": int(self.pop[lost].sum()), "threshold_min": COVER_MIN,
                "busy": len([u for u in self.units if u["id"] in self.busy and u["kppsp_id"] in self.kps])}

    def gain_if(self, uid: str, lat: float, lon: float, station_id) -> int:
        """Ludność w zasięgu „teraz” po przestawieniu zastępu uid do (lat, lon) — minus stan obecny."""
        i = self.idx[uid]
        u = self.units[i]
        now = self.best(self.now_T, self.now_mask)
        T2 = self.now_T.copy()
        reach = self.reach
        if station_id is not None and not any(k[0] == station_id for k in reach):
            reach = {**reach, **_reach([station_id], self.cells)}
            self.reach = reach
        T2[i] = _row(u["kind"], station_id, lat, lon, self.cells, reach, self.clat, self.clon)
        after = self.best(T2, self.now_mask)
        return int(self.pop[after <= COVER_MIN].sum() - self.pop[now <= COVER_MIN].sum())


def coverage(kppsp_id: str, mode: str = "real") -> dict:
    ensure()
    c = Cover([kppsp_id], mode)
    return {"kppsp_id": kppsp_id, "name": kp_name(kppsp_id), "mode": mode, **c.summary()}


def coverage_for(user: dict | None, ancestors, mode: str = "real", area_id: str | None = None) -> list[dict]:
    """Pokrycie komend z zajętymi zastępami (albo przesunięciami) w obszarze konta."""
    ensure()
    kps = set()
    busy = busy_units(mode)
    if busy:
        for r in db.query_rows("""SELECT DISTINCT g.kppsp_id FROM ops_unit u JOIN grid_cell g ON ST_Intersects(g.geom, u.geom)
                                  WHERE u.id = ANY(%s)""", (list(busy),)):
            kps.add(r["kppsp_id"])
    for m in moves(mode):
        if m["kppsp_id"]:
            kps.add(m["kppsp_id"])
    if area_id and area_id.startswith("kppsp:"):
        kps.add(area_id)
    out = []
    for kp in sorted(k for k in kps if k):
        if user is not None and not auth.in_area(user["area_id"], kp, ancestors):
            continue
        try:
            out.append(coverage(kp, mode))
        except LookupError:
            continue
    return out


# ------------------------------------------------------------------ propozycje: przesunięcie i podmiana
def _km(a_lat, a_lon, b_lat, b_lon) -> float:
    return math.hypot((a_lat - b_lat) * 111.32, (a_lon - b_lon) * 111.32 * math.cos(math.radians((a_lat + b_lat) / 2)))


def _n(x: float) -> str:
    return f"{int(round(x)):,}".replace(",", " ")


def kp_name(kppsp_id: str) -> str:
    from .api import area as area_api
    n = area_api.hierarchy()["units"].get(kppsp_id, {}).get("name", kppsp_id)
    return n.replace("Komenda Powiatowa Państwowej Straży Pożarnej", "KP PSP").replace(
        "Komenda Miejska Państwowej Straży Pożarnej", "KM PSP")


def propose_cover(kppsp_id: str, mode: str) -> dict | None:
    """Luka pokrycia w komendzie → najlepsze przesunięcie wolnego zastępu do pustej strażnicy (propozycja AI)."""
    from .ai import proposals
    ensure()
    try:
        cv = Cover([kppsp_id], mode)
    except LookupError:
        return None
    s = cv.summary()
    if s["pop_lost"] < COVER_LOST:
        return None
    # pusta strażnica: zajęty zastęp PSP z tej komendy (bez przesunięcia już tam stojącego)
    targets = [u for u in cv.units if u["id"] in cv.busy and u["kppsp_id"] == kppsp_id]
    targets.sort(key=lambda u: (u["kind"] != "PSP", u["name"]))
    taken = {(round(m["to_lat"], 4), round(m["to_lon"], 4)) for m in cv.moved.values()}
    targets = [t for t in targets if (round(t["lat"], 4), round(t["lon"], 4)) not in taken]
    if not targets:
        return None
    pend = {r["params"].get("unit_id") for r in db.query_rows(
        "SELECT params FROM ai_proposal WHERE status = 'oczekuje' AND kind IN ('przesuniecie', 'dysponowanie', 'przydzial', 'podmiana')")}
    best = None
    for t in targets[:2]:
        cands = [u for u in cv.units if cv.now_mask[cv.idx[u["id"]]] and u["id"] not in cv.moved and u["id"] not in pend
                 and u["id"] != t["id"]]
        # najpierw PSP i KSRG z sąsiednich komend, potem z własnej — do 12 najbliższych strażnicy
        cands.sort(key=lambda u: ((u["lat"] - t["lat"]) ** 2 + ((u["lon"] - t["lon"]) * 0.6) ** 2))
        near = cands[:10] + [u for u in cands[10:] if u["kind"] == "PSP"][:4]   # + strażnice PSP sąsiednich komend
        for u in near:
            gain = cv.gain_if(u["id"], t["lat"], t["lon"], t["station_id"] if t["kind"] == "PSP" else None)
            loss = 0
            if u["kppsp_id"] and u["kppsp_id"] != kppsp_id:
                try:
                    home = Cover([u["kppsp_id"]], mode)
                    before = home.summary()["pop_now"]
                    home.now_mask[home.idx[u["id"]]] = False
                    after = int(home.pop[home.best(home.now_T, home.now_mask) <= COVER_MIN].sum())
                    loss = before - after
                except (LookupError, KeyError):
                    loss = 0
            # własna komenda: zysk liczony na tej samej macierzy już uwzględnia utratę z miejsca wyjazdu
            drive = _km(u["lat"], u["lon"], t["lat"], t["lon"]) * 1.4 / SPEED_KMH * 60
            if drive > 60:
                continue
            score = gain - loss - 150 * drive + (300 if u["kind"] == "PSP" else 0)   # bliżej = szybciej domyka lukę
            if gain > 0 and (best is None or score > best[0]):
                best = (score, u, t, gain, loss)
    if best is None:
        return None
    _, u, t, gain, loss = best
    drive = _km(u["lat"], u["lon"], t["lat"], t["lon"]) * 1.4 / SPEED_KMH * 60
    why = (f"Luka pokrycia w {kp_name(kppsp_id)}: {_n(s['pop_lost'])} osób poza {COVER_MIN:.0f} min (przed akcją w zasięgu), "
           f"zajętych zastępów: {s['busy']}. Przestawienie {u['name']} do strażnicy {t['name']} obejmuje ponownie ok. "
           f"{_n(gain)} osób" + (f", kosztem ok. {_n(loss)} osób w rejonie macierzystym" if loss > 0 else "")
           + f". Przejazd ok. {drive:.0f} min.")
    return proposals.create("przesuniecie", {"unit_id": u["id"], "to_lat": round(t["lat"], 5), "to_lon": round(t["lon"], 5),
                                             "to_station_id": t["station_id"] if t["kind"] == "PSP" else None,
                                             "to_name": t["name"], "kppsp_id": kppsp_id, "mode": mode,
                                             "gain": gain, "loss": loss, "drive_min": round(drive),
                                             "cross_kp": bool(u["kppsp_id"] and u["kppsp_id"] != kppsp_id),
                                             "cross_woj": _woj(u["kppsp_id"]) not in (None, _woj(kppsp_id))},
                            why, area_id=kppsp_id, source="obserwator",
                            evidence={"pop_lost": s["pop_lost"], "pop_base": s["pop_base"], "pop_now": s["pop_now"]},
                            dedup=f"move:{mode}:{kppsp_id}:{t['id']}:{u['id']}", ttl_min=30)


def _woj(kppsp_id: str | None) -> str | None:
    """Województwo komendy (do zasad autonomii: przesunięcie spoza województwa zawsze czeka na człowieka)."""
    if not kppsp_id:
        return None
    try:
        from .api import area as area_api
        return next((a for a in area_api.ancestors(kppsp_id) if a.startswith("woj:")), None)
    except Exception:  # noqa: BLE001
        return None


def propose_rotation(mode: str) -> list[dict]:
    """Zastępy na miejscu ≥ ROTATE_MIN → podmiana najbliższym wolnym; zluzowany zastęp po dojeździe zmiany → powrót."""
    from .ai import proposals
    ensure()
    out = []
    rows = db.query_rows("""
        SELECT d.incident_id, d.unit_id, u.name, u.kind, extract(epoch FROM now() - d.onscene_at) / 60 m
        FROM op_dispatch d JOIN op_incident i ON i.id = d.incident_id JOIN ops_unit u ON u.id = d.unit_id
        WHERE d.status = 'na miejscu' AND i.mode = %s AND i.status <> 'zakończone'
          AND d.onscene_at < now() - %s * interval '1 minute'""", (mode, ROTATE_MIN))
    for r in rows:
        inc = live.get(r["incident_id"])
        busy = set(busy_units(mode))
        pend = {x["params"].get("unit_id") for x in db.query_rows(
            "SELECT params FROM ai_proposal WHERE status = 'oczekuje' AND kind IN ('dysponowanie', 'podmiana', 'przesuniecie')")}
        near = [n for n in live.nearest_units(inc["lat"], inc["lon"], limit=6, kind=r["kind"], exclude=busy | pend, mode=mode)]
        if not near:
            continue
        n = near[0]
        p = proposals.create("podmiana", {"unit_id": n["id"], "relieves": r["unit_id"], "incident_id": inc["id"],
                                          "minutes": n["minutes"]},
                             f"{r['name']} pracuje na miejscu od {r['m'] / 60:.1f} h (próg {ROTATE_MIN / 60:.0f} h). "
                             f"Najbliższy wolny zastęp {r['kind']}: {n['name']}" + (f", dojazd ok. {n['minutes']:.0f} min." if n["minutes"] else "."),
                             incident_id=inc["id"], source="obserwator", evidence={"on_scene_min": round(float(r["m"]))},
                             dedup=f"rot:{inc['id']}:{r['unit_id']}", ttl_min=60)
        if p:
            out.append(p)
    # zmiana dojechała → zwolnij zluzowany zastęp
    for r in db.query_rows("""SELECT p.incident_id, p.params FROM ai_proposal p JOIN op_incident i ON i.id = p.incident_id
                              WHERE p.kind = 'podmiana' AND p.status = 'przyjęta' AND i.mode = %s AND i.status <> 'zakończone'""", (mode,)):
        new, old = r["params"]["unit_id"], r["params"]["relieves"]
        st = {d["unit_id"]: d["status"] for d in live.dispatches(r["incident_id"])}
        if st.get(new) == "na miejscu" and st.get(old) == "na miejscu":
            name = db.query_rows("SELECT name FROM ops_unit WHERE id = %s", (new,))
            p = proposals.create("etap", {"unit_id": old, "stage": "powrót"},
                                 f"Zmiana na miejscu ({name[0]['name'] if name else new}) — zluzowany zastęp może wracać.",
                                 incident_id=r["incident_id"], source="obserwator",
                                 evidence={"relief": f"{new} na miejscu, {old} na miejscu (dziennik akcji #{r['incident_id']})"},
                                 dedup=f"rotback:{r['incident_id']}:{old}", ttl_min=60)
            if p:
                out.append(p)
    return out


def observe() -> dict:
    """Przebieg obserwatora: podmiany i przesunięcia w każdym trybie z zajętymi zastępami."""
    ensure()
    made = 0
    for mode in ("real", "exercise"):
        busy = busy_units(mode)
        if not busy:
            continue
        made += len(propose_rotation(mode))
        kps = {r["kppsp_id"] for r in db.query_rows("""SELECT DISTINCT g.kppsp_id FROM ops_unit u
                                                      JOIN grid_cell g ON ST_Intersects(g.geom, u.geom) WHERE u.id = ANY(%s)""",
                                                   (list(busy),)) if r["kppsp_id"]}
        for kp in sorted(kps):
            try:
                if propose_cover(kp, mode):
                    made += 1
            except Exception as e:  # noqa: BLE001
                log.exception("pokrycie %s: %s", kp, e)
    return {"created": made}


# ------------------------------------------------------------------ przesunięcia: wykonanie
def move(unit_id: str, to_lat: float, to_lon: float, user: dict | None, *, to_station_id=None, to_name: str | None = None,
         kppsp_id: str | None = None, mode: str = "real", note: str | None = None) -> dict:
    ensure()
    u = live._unit(unit_id)
    if unit_id in busy_units(mode):
        raise ValueError(f"{u['name']} jest w akcji")
    if mode == "real" and u["status"] != "gotowa":
        raise ValueError(f"{u['name']} ma status „{u['status']}”")
    if db.query_rows("SELECT 1 FROM op_move WHERE unit_id = %s AND mode = %s AND ended_at IS NULL", (unit_id, mode)):
        raise ValueError(f"{u['name']} jest już przesunięta")
    r = db.query_rows("""INSERT INTO op_move (unit_id, to_station_id, to_name, to_lat, to_lon, kppsp_id, mode, note, by_user)
                         VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                      (unit_id, to_station_id, to_name, to_lat, to_lon, kppsp_id, mode, note, (user or {}).get("id")))[0]
    tag = " [ĆWICZENIE]" if mode == "exercise" else ""
    team.emit("forces", f"Przesunięcie{tag}: {u['name']} → {to_name or f'{to_lat:.3f}, {to_lon:.3f}'}" + (f" ({note})" if note else ""),
              kppsp_id, "unit", unit_id, user)
    auth.audit("unit_move", "unit", unit_id, {"to": to_name, "to_lat": to_lat, "to_lon": to_lon, "mode": mode, "note": note,
                                              "move": r["id"]}, kppsp_id, user=user)
    return next(m for m in moves(mode) if m["id"] == r["id"])


def end_move(mid: int, user: dict | None) -> dict:
    ensure()
    r = db.query_rows("""UPDATE op_move SET ended_at = now(), ended_by = %s WHERE id = %s AND ended_at IS NULL
                         RETURNING unit_id, kppsp_id, mode""", ((user or {}).get("id"), mid))
    if not r:
        raise LookupError(f"Nie ma aktywnego przesunięcia #{mid}")
    u = live._unit(r[0]["unit_id"])
    team.emit("forces", f"Koniec przesunięcia: {u['name']} wraca do macierzystej strażnicy", r[0]["kppsp_id"], "unit", u["id"], user)
    auth.audit("unit_move_end", "unit", u["id"], {"move": mid}, r[0]["kppsp_id"], user=user)
    return {"id": mid, "ended": True}


# ------------------------------------------------------------------ rejestracja rodzajów propozycji
def _p_check_move(p: dict) -> str | None:
    mode = p.get("mode") or "real"
    u = db.query_rows("SELECT name, status FROM ops_unit WHERE id = %s", (p.get("unit_id"),))
    if not u:
        return "nieznana jednostka"
    if p["unit_id"] in busy_units(mode):
        return f"{u[0]['name']} już w akcji"
    if mode == "real" and u[0]["status"] != "gotowa":
        return f"{u[0]['name']}: status „{u[0]['status']}”"
    if db.query_rows("SELECT 1 FROM op_move WHERE unit_id = %s AND mode = %s AND ended_at IS NULL", (p["unit_id"], mode)):
        return f"{u[0]['name']} już przesunięta"
    return None


def _p_validate_move(p: dict) -> dict:
    if not p.get("unit_id") or p.get("to_lat") is None or p.get("to_lon") is None:
        raise ValueError("przesunięcie wymaga zastępu i miejsca")
    return p


def _p_title_move(p: dict) -> str:
    u = db.query_rows("SELECT name FROM ops_unit WHERE id = %s", (p["unit_id"],))
    return f"Przesuń {u[0]['name'] if u else p['unit_id']} → {p.get('to_name') or 'pusta strażnica'}" + (
        f" (+{_n(p['gain'])} os. w zasięgu)" if p.get("gain") else "")


def _p_check_rot(p: dict) -> str | None:
    try:
        inc = live.get(int(p["incident_id"]))
    except (LookupError, KeyError, TypeError):
        return "zdarzenie usunięte"
    if inc["status"] == "zakończone":
        return "zdarzenie zakończone"
    st = {d["unit_id"]: d["status"] for d in live.dispatches(inc["id"])}
    if st.get(p["relieves"]) != "na miejscu":
        return "zluzowany zastęp nie jest już na miejscu"
    if p["unit_id"] in busy_units(inc["mode"]):
        return "zastęp zmiany już w akcji"
    return None


def _p_validate_rot(p: dict) -> dict:
    if not p.get("unit_id") or not p.get("relieves") or not p.get("incident_id"):
        raise ValueError("podmiana wymaga zdarzenia i dwóch zastępów")
    return p


def _p_title_rot(p: dict) -> str:
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM ops_unit WHERE id = ANY(%s)",
                                                         ([p["unit_id"], p["relieves"]],))}
    return f"Podmiana: {names.get(p['unit_id'], p['unit_id'])} zluzuje {names.get(p['relieves'], p['relieves'])}"


def _register() -> None:
    from .ai import proposals

    def exec_move(p, user, tag):
        move(p["unit_id"], p["to_lat"], p["to_lon"], user, to_station_id=p.get("to_station_id"), to_name=p.get("to_name"),
             kppsp_id=p.get("kppsp_id"), mode=p.get("mode") or "real", note=tag)

    proposals.register("przesuniecie", "przesunięcie sił (pokrycie rejonu)", check=_p_check_move, title=_p_title_move,
                       validate=_p_validate_move, execute=exec_move, editable=("unit_id",))
    def exec_rot(p, user, tag):
        old = db.query_rows("SELECT name FROM ops_unit WHERE id = %s", (p["relieves"],))
        live.dispatch(int(p["incident_id"]), p["unit_id"], user,
                      note=f"podmiana za {old[0]['name'] if old else p['relieves']} ({tag})")

    proposals.register("podmiana", "podmiana zastępu (czas pracy)", check=_p_check_rot, title=_p_title_rot,
                       validate=_p_validate_rot, editable=("unit_id",), execute=exec_rot)


_register()
