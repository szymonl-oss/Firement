"""Eksport statycznego zrzutu API do plików JSON (wersja demonstracyjna bez bazy, np. na Vercel).

Frontend zbudowany z VITE_STATIC=1 zamienia wywołania /api/... na /data/... według tej samej reguły
co `static_path` poniżej (patrz web/src/api.ts). Zakres: wybrane dni i okna czasowe, pełna analityka,
obiekty ontologii osiągalne z tych dni.

    python -m pozoga.export_static [katalog_wyjściowy]
"""
from __future__ import annotations

import json
import logging
import os
import sys
import warnings
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import h3
from shapely.geometry import mapping, shape

warnings.filterwarnings("ignore")
os.environ.setdefault("POZOGA_AUTH", "0")    # zrzut w procesie: bez kont (demo jest tylko do odczytu)
from fastapi.testclient import TestClient  # noqa: E402

from . import db  # noqa: E402
from .api.main import app  # noqa: E402

log = logging.getLogger("export_static")
OUT_DEFAULT = Path(__file__).resolve().parents[2] / "web" / "public" / "data"

PRESET_DAYS = ["2020-04-21", "2020-04-23", "2022-07-28", "2025-04-10"]
WINDOWS = [1, 7, 14, 30]
CELL_SHARD_RES = 3
SIMPLIFY = {"woj": 0.004, "pow": 0.004, "nadl": 0.003, "kppsp": 0.004, "gmi": 0.003, "rdlp": 0.004}


def static_path(url: str) -> str:
    """Musi odpowiadać staticPath() w web/src/api.ts."""
    path, _, q = url.removeprefix("/api/").partition("?")
    if path.startswith("incidents/"):
        path, q = "ontology/incident/" + path.split("/", 1)[1], ""
    if path.startswith("weather/"):
        q = ""
    path = path.replace(":", "_")
    q = q.replace("&", "_").replace("=", "-").replace(":", "_")
    return f"{path}{'__' + q if q else ''}.json"


def _round(o, nd=4):
    if isinstance(o, float):
        return round(o, nd)
    if isinstance(o, list):
        return [_round(x, nd) for x in o]
    if isinstance(o, dict):
        return {k: _round(v, nd) for k, v in o.items()}
    return o


class Exporter:
    def __init__(self, out: Path):
        self.out = out
        self.c = TestClient(app)
        self.n = 0
        self.bytes = 0

    def fetch(self, url: str):
        r = self.c.get(url)
        if r.status_code != 200:
            log.warning("%s -> %s", url, r.status_code)
            return None
        return r.json()

    def write(self, rel: str, data) -> None:
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        s = json.dumps(_round(data), ensure_ascii=False, separators=(",", ":"))
        p.write_text(s, encoding="utf-8")
        self.n += 1
        self.bytes += len(s.encode())

    def save(self, url: str, transform=None):
        d = self.fetch(url)
        if d is not None:
            if transform:
                d = transform(d)
            self.write(static_path(url), d)
        return d


MAX_ADMIN_INCIDENT_LINKS = 40
STATIC_REPORT_LEVELS = ("woj", "rdlp", "nadl", "kppsp", "pow")  # musi odpowiadać REPORT_LEVELS w ObjectPanel.tsx


def _simplify_admin(d):
    inc = [l for l in d.get("links", []) if l["type"] == "incident"]
    if len(inc) > MAX_ADMIN_INCIDENT_LINKS:
        keep = sorted(inc, key=lambda l: l.get("label") or "", reverse=True)[:MAX_ADMIN_INCIDENT_LINKS]
        d["links"] = [l for l in d["links"] if l["type"] != "incident"] + keep
    o = d.get("object") or {}
    if o.get("geom"):
        tol = SIMPLIFY.get(o.get("level"), 0.003)
        o["geom"] = mapping(shape(o["geom"]).simplify(tol, preserve_topology=True))
        o["geom"] = json.loads(json.dumps(o["geom"]))  # krotki -> listy
    return d


DELTA_CELL_CAP = 2500  # szczegóły komórek Delta na scenariusz (poziom ≥ 3 i komórki rekomendacji)


def export_delta(ex: "Exporter") -> None:
    """Delta: obraz sytuacji, rekomendacje, ostrzeżenia, siły — stan rzeczywisty i każdy scenariusz ćwiczebny.
    Szczegóły komórek w shardach H3 r3 (delta/cell/{rodzic}[__scenario-x].json), jak ontologia komórek."""
    meta = ex.save("/api/delta/meta")
    if meta is None:
        log.warning("Delta: brak danych — pomijam")
        return
    for u in ("/api/delta/units", "/api/delta/points", "/api/delta/floodzones"):
        ex.save(u)
    for scn in [""] + [x["id"] for x in meta["scenarios"]]:
        def url(path: str, extra: str = "") -> str:
            parts = [p for p in (extra, f"scenario={scn}" if scn else "") if p]
            return path + ("?" + "&".join(parts) if parts else "")
        for path in ("/api/delta/summary", "/api/delta/warnings", "/api/delta/hydro", "/api/delta/briefing"):
            ex.save(url(path))
        recs = ex.save(url("/api/delta/recommendations")) or []
        for k in range(len(meta["days"])):
            ex.save(url("/api/delta/hazards", f"k={k}"))
        hot = [r["h3"] for r in db.query_rows("""SELECT h3 FROM hazard_cell WHERE scenario = %s AND date >= %s
                                                 GROUP BY h3 HAVING max(level) >= 3 ORDER BY max(score) DESC""",
                                              (scn, meta["issued"]))]
        cells = list(dict.fromkeys([c for r in recs[:80] for c in r.get("cells", [])[:60]] + hot))[:DELTA_CELL_CAP]
        shards: dict[str, dict] = {}
        for c in cells:
            d = ex.fetch(url(f"/api/delta/cell/{c}"))
            if d is not None:
                shards.setdefault(h3.cell_to_parent(c, CELL_SHARD_RES), {})[c] = d
        for parent, v in shards.items():
            ex.write(f"delta/cell/{parent}{'__scenario-' + scn if scn else ''}.json", v)
        log.info("Delta %s: %d rekomendacji, %d komórek; razem %d plików, %.1f MB",
                 scn or "stan rzeczywisty", len(recs), len(cells), ex.n, ex.bytes / 1e6)
    export_replays(ex, meta)
    try:
        export_reach(ex)
    except Exception as e:  # noqa: BLE001 — brak dojazdu z modelu nie wstrzymuje wydania
        log.warning("eksport dojazdu z modelu: %s", e)
    nm = ex.save("/api/delta/nowcast/meta")
    for k in range(len((nm or {}).get("hours", []))):
        ex.save(f"/api/delta/nowcast?h={k}")
    # jakość (kalibracja, rzetelność, ocena miesięczna), archiwum wydań i historia zagrożeń z archiwum, radar
    ex.save("/api/delta/quality")
    ex.save("/api/delta/impact")
    ex.save("/api/delta/observed")
    ex.save("/api/delta/radar")
    for hrs in (1, 3, 6, 24):                           # opad obserwowany — migawka stanu z chwili eksportu
        ex.save(f"/api/delta/radar/accum?hours={hrs}")
    ex.save("/api/auth/audit")                          # dziennik zmian: przykładowe wpisy kont demo (bez adresów IP)
    export_team(ex)
    issues = ex.save("/api/delta/issues") or []
    for d0 in sorted({i["d0"] for i in issues}):
        ex.save(f"/api/delta/archive/hazards?date={d0}")
        ex.save(f"/api/delta/observed?date={d0}")      # zalew z satelity na dzień historyczny osi czasu


def export_reach(ex: "Exporter") -> None:
    """Dojazd z modelu dla każdej komórki H3 r6 w Polsce (karta wyjazdowa w demo, poza komórkami z delta/cell):
    czas najbliższej JRG PSP i OSP, liczba JRG w 20 min, hydranty z OSM, 2 najbliższe JRG z minutami.
    Shardy H3 r3: delta/reach/{rodzic}.json = {"u": [[nazwa, lat, lon, rodzaj], …], "c": {h3: [t_psp, t_osp, n_psp_20, hydranty,
    [[u, min], …]]}}. Do tego delta/sor.json: szpitale z SOR wg OSM (emergency=yes) dla karty wyjazdowej."""
    cells = db.query_rows("SELECT h3, t_psp, t_osp, n_psp_20, hydrants FROM grid_cell")
    if not cells:
        log.warning("dojazd z modelu: brak komórek — pomijam")
        return
    near: dict[str, list] = {}
    for r in db.query_rows("""SELECT h3, name, minutes, lat, lon, kind FROM (
                                SELECT r.h3, s.name, r.minutes, s.kind, ST_Y(s.geom) lat, ST_X(s.geom) lon,
                                       row_number() OVER (PARTITION BY r.h3 ORDER BY r.minutes) k
                                FROM station_reach r JOIN fire_station s ON s.id = r.station_id) x
                              WHERE k <= 2 ORDER BY h3, minutes"""):
        near.setdefault(r["h3"], []).append(((r["name"], r.get("lat"), r.get("lon"), r.get("kind")), r["minutes"]))
    shards: dict[str, dict] = {}
    for c in cells:
        sh = shards.setdefault(h3.cell_to_parent(c["h3"], CELL_SHARD_RES), {"u": [], "c": {}})
        ui = []
        for (name, la, lo, kind), mins in near.get(c["h3"], []):
            u = [name, None if la is None else round(float(la), 5), None if lo is None else round(float(lo), 5), kind]
            if u not in sh["u"]:
                sh["u"].append(u)
            ui.append([sh["u"].index(u), round(float(mins), 1)])
        f = lambda v: None if v is None else round(float(v), 1)  # noqa: E731
        sh["c"][c["h3"]] = [f(c["t_psp"]), f(c["t_osp"]), c["n_psp_20"], c["hydrants"], ui]
    for parent, v in shards.items():
        ex.write(f"delta/reach/{parent}.json", v)
    log.info("dojazd z modelu: %d komórek w %d shardach", len(cells), len(shards))
    ex.save("/api/delta/sor")


def export_team(ex: "Exporter") -> None:
    """Praca zespołowa w demo: przykładowe zdarzenia, wątki zadań, tablice i przekazania dyżuru kont demo — kraj
    i województwa (bez obecności i strumienia na żywo)."""
    ex.save("/api/team/events")
    ex.save("/api/team/threads")
    for aid in ["pl"] + [r["id"] for r in db.query_rows("SELECT id FROM admin_unit WHERE level = 'woj' ORDER BY id")]:
        ex.save(f"/api/team/board/{aid}")
        ex.save(f"/api/team/events?area={aid}&limit=60")
        ex.save(f"/api/team/handover/{aid}")


REPLAY_KS = 3          # odtworzenia: dni horyzontu w demo (rozmiar)
REPLAY_CELL_CAP = 150


def export_replays(ex: "Exporter", meta: dict) -> None:
    """Odtworzenia: każde wydanie (dzień) jako osobny scenariusz „id@dzień” + ocena."""
    for rp in meta.get("replays", []):
        ex.save(f"/api/delta/eval?scenario={rp['id']}")
        for d in rp["days"]:
            ex.save(f"/api/delta/observed?date={d}")
            scn = f"{rp['id']}@{d}"
            for path in ("/api/delta/summary", "/api/delta/hydro", "/api/delta/briefing", "/api/delta/warnings"):
                ex.save(f"{path}?scenario={scn}")
            recs = ex.save(f"/api/delta/recommendations?scenario={scn}") or []
            for k in range(REPLAY_KS):
                ex.save(f"/api/delta/hazards?k={k}&scenario={scn}")
            hot = [r["h3"] for r in db.query_rows("""SELECT h3 FROM hazard_cell WHERE scenario = %s AND hazard = 'flood'
                                                     GROUP BY h3 HAVING max(level) >= 3 ORDER BY max(score) DESC""", (scn,))]
            cells = list(dict.fromkeys([c for r in recs[:15] for c in r.get("cells", [])[:10]] + hot))[:REPLAY_CELL_CAP]
            shards: dict[str, dict] = {}
            for c in cells:
                v = ex.fetch(f"/api/delta/cell/{c}?scenario={scn}")
                if v is not None:
                    shards.setdefault(h3.cell_to_parent(c, CELL_SHARD_RES), {})[c] = v
            for parent, v in shards.items():
                ex.write(f"delta/cell/{parent}__scenario-{scn}.json", v)
        log.info("Odtworzenie %s: %d wydań; razem %d plików, %.1f MB", rp["id"], len(rp["days"]), ex.n, ex.bytes / 1e6)


CHILD_KEYS = ("id", "short", "type", "level_max", "hazard", "when", "open_recs", "infra_hot", "fires", "approx")


def _slim_area(d: dict, live: bool) -> dict:
    """Pulpit w demo: obrys z ontology/admin_unit (już w demo), rekomendacje „do zrobienia” jako identyfikatory
    (przeglądarka bierze je z pliku rekomendacji scenariusza), komórki tylko w stanie rzeczywistym (zawężanie list)."""
    d = dict(d)
    d.pop("outline", None)
    rec = dict(d["recommendations"])
    rec["top_ids"] = [r["id"] for r in rec.pop("top")]
    d["recommendations"] = rec
    if not live:
        d.pop("cells", None)
    return d


def export_areas(ex: "Exporter", meta: dict) -> None:
    """Pulpity obszarów (patrz api/area.py): kraj, województwa i komendy PSP — stan rzeczywisty i ćwiczenia;
    gminy — stan rzeczywisty; odtworzenia — kraj i województwa w każdym wydaniu. Do tego briefingi w zakresie
    województw i komend, wyszukiwarka obszarów, mapa komórka → gmina/komenda i pełne listy zagrożonej infrastruktury."""
    from .api import area as A
    H = A.hierarchy()
    upper = ["pl"] + sorted(u for u, x in H["units"].items() if x["level"] == "woj")
    kp = sorted(u for u, x in H["units"].items() if x["level"] == "kppsp" and u in H["parent"])
    gm = sorted(u for u, x in H["units"].items() if x["level"] == "gmi" and u in H["parent"])
    scen = [""] + [x["id"] for x in meta["scenarios"]]
    replay_scen = [f"{rp['id']}@{d}" for rp in meta.get("replays", []) for d in rp["days"]]

    def one(aid: str, scn: str, children: bool = True) -> None:
        sq = f"?scenario={scn}" if scn else ""
        d = ex.fetch(f"/api/area/{aid}{sq}")
        if d is None:
            return
        ex.write(static_path(f"/api/area/{aid}{sq}"), _slim_area(d, live=not scn))
        if children and d.get("child_level"):
            ch = ex.fetch(f"/api/area/{aid}/children{sq}") or []
            ex.write(static_path(f"/api/area/{aid}/children{sq}"), [{k: c.get(k) for k in CHILD_KEYS} for c in ch])

    for scn in scen:
        for aid in upper + kp:
            one(aid, scn)
            if aid != "pl":
                ex.save(f"/api/delta/briefing?scenario={scn}&scope={aid}" if scn else f"/api/delta/briefing?scope={aid}")
        log.info("Pulpity %s: razem %d plików, %.1f MB", scn or "stan rzeczywisty", ex.n, ex.bytes / 1e6)
    for aid in gm:
        one(aid, "", children=False)
    log.info("Pulpity gmin: razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)
    for scn in replay_scen:
        for aid in upper:
            one(aid, scn)
    log.info("Pulpity odtworzeń: razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)

    # wyszukiwarka obszarów i komórka → jednostki (shardy H3 r3, jak komórki ontologii)
    ex.write("area/index.json", A.search_areas(limit=100000))
    shards: dict[str, dict] = {}
    for c in H["by_cell"]:
        shards.setdefault(h3.cell_to_parent(c, CELL_SHARD_RES), {})[c] = A.at_cell(c)
    for parent, v in shards.items():
        ex.write(f"area/at/{parent}.json", v)
    # zagrożona infrastruktura: pełna lista na scenariusz, zawężana w przeglądarce po komórkach obszaru
    for scn in scen + replay_scen:
        rows = ex.fetch(f"/api/infra/exposure?limit=100000{'&scenario=' + scn if scn else ''}") or []
        ex.write(f"infra/exposure_all{'__scenario-' + scn.replace(':', '_') if scn else ''}.json", rows)
    log.info("Pulpity: GOTOWE, razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)


def export_forecast(ex: "Exporter") -> None:
    """Warstwy pożarowe dla osi czasu mapy sytuacyjnej: dzień wydania Delty + 1…3 (ryzyko, FWI, zagrożenie IBL)."""
    issued = (ex.fetch("/api/delta/meta") or {}).get("issued")
    if not issued:
        return
    d0 = date.fromisoformat(issued)
    for k in range(0, 4):
        d = (d0 + timedelta(days=k)).isoformat()
        for u in (f"/api/risk?day={d}", f"/api/forest_danger?day={d}", f"/api/weather_points?day={d}"):
            ex.save(u)
    if not (ex.out / static_path(f"/api/alerts?day={issued}")).exists():
        ex.save(f"/api/alerts?day={issued}")
    # dzień wydania jako dzień pożarowy demo: okna incydentów i wykryć (oś czasu bez 404), szczegóły nowych incydentów
    ids: set[int] = set()
    for w in WINDOWS:
        start = (d0 - timedelta(days=w - 1)).isoformat()
        fc = ex.save(f"/api/incidents?start={start}&end={issued}") or {"features": []}
        ids |= {int(f["properties"]["id"]) for f in fc["features"]}
        for inc_static in ("true", "false"):
            ex.save(f"/api/hotspots?start={start}&end={issued}&include_static={inc_static}")
    ex.save(f"/api/summary?day={issued}")
    for iid in sorted(ids):
        if not (ex.out / static_path(f"/api/ontology/incident/{iid}")).exists():
            ex.save(f"/api/ontology/incident/{iid}")
            ex.save(f"/api/scenario/{iid}")
    mp = ex.out / "meta.json"
    if mp.exists():
        m = json.loads(mp.read_text())
        if issued not in m.get("static_days", []):
            m["static_days"] = m.get("static_days", []) + [issued]
        mp.write_text(json.dumps(m, ensure_ascii=False))
    log.info("prognoza osi czasu %s…+3: razem %d plików, %.1f MB", issued, ex.n, ex.bytes / 1e6)


SLUZBA_DEMO_AREA = "kppsp:1331913"    # karty obiektów w demo: kandydaci z OSM i Seveso w tej komendzie


def export_sluzba(ex: "Exporter") -> None:
    """Widok „Służba” w demo: gotowość (kraj, województwa, komendy — pojazdy przykładowe), karty obiektów (kandydaci
    z OSM i Seveso „do weryfikacji” w komendzie demo, z listami dla kraju i województwa). Zestawienie dobowe w demo
    liczy nagranie ćwiczeń (live_record → daily/exercise/<id>.json) — demo nie ma zdarzeń rzeczywistych."""
    from . import objects
    from .api import area as A
    H = A.hierarchy()
    upper = ["pl"] + sorted(u for u, x in H["units"].items() if x["level"] == "woj")
    kp = sorted(u for u, x in H["units"].items() if x["level"] == "kppsp" and u in H["parent"])
    for aid in upper + kp:
        ex.save(f"/api/readiness/summary?area={aid}")
        if aid != "pl":
            ex.save(f"/api/readiness/units?area={aid}")
    log.info("Służba — gotowość: razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)
    try:
        objects.candidates(None, SLUZBA_DEMO_AREA)
    except Exception as e:  # noqa: BLE001 — brak warstwy infrastruktury: bez kart
        log.warning("kandydaci kart obiektów: %s", e)
    woj = next((p for p in A.ancestors(SLUZBA_DEMO_AREA) if p.startswith("woj:")), None)
    for aid in [a for a in ("pl", woj, SLUZBA_DEMO_AREA) if a]:
        rows = ex.save(f"/api/objects?area={aid}") or []
        ex.save(f"/api/objects/deadlines?area={aid}")
    for r in rows:
        ex.save(f"/api/objects/{r['id']}")
    ex.write("sluzba/meta.json", {"objects_area": SLUZBA_DEMO_AREA, "objects_areas": [a for a in ("pl", woj, SLUZBA_DEMO_AREA) if a]})
    log.info("Służba: GOTOWE, razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)


def run_sluzba(out: Path = OUT_DEFAULT) -> None:
    """Tylko widok Służba: python -m pozoga.export_static sluzba"""
    export_sluzba(Exporter(out))


def run_forecast(out: Path = OUT_DEFAULT) -> None:
    """Tylko dni prognozy osi czasu: python -m pozoga.export_static forecast"""
    export_forecast(Exporter(out))


def run_areas(out: Path = OUT_DEFAULT) -> None:
    """Tylko pulpity obszarów: python -m pozoga.export_static areas"""
    _clear(out / "area")
    for f in (out / "infra").glob("exposure_all*.json"):
        f.unlink()
    for f in (out / "delta").glob("briefing__*scope-*.json"):
        f.unlink()
    ex = Exporter(out)
    meta = ex.fetch("/api/delta/meta")
    export_areas(ex, meta)


PLAN_MIN_LEVEL = 3     # demo: pełne plany dla zagrożeń ≥ wysokie (niższe — tylko na liście, z informacją)
PLAN_CAP = 40          # demo: najwyżej tyle planów na wydanie (najgroźniejsze najpierw) — rozmiar wdrożenia


def export_plans(ex: "Exporter") -> None:
    """Gotowe plany reagowania (Delta): lista planów i pełne plany dla stanu rzeczywistego i każdego ćwiczenia.
    Lista ma pole `static` — czy plan jest w demo (UI pokazuje uczciwą informację dla pozostałych)."""
    meta = ex.fetch("/api/delta/meta")
    if meta is None:
        return
    for scn in [""] + [x["id"] for x in meta["scenarios"]]:
        q = f"scenario={scn}" if scn else ""
        idx = ex.fetch("/api/plans" + ("?" + q if q else ""))
        if not idx:
            continue
        n = 0
        for it in idx["items"]:
            it["static"] = False
            if (not scn or it["level"] >= PLAN_MIN_LEVEL) and n < PLAN_CAP:
                url = f"/api/plans/delta/{it['area_id']}/{it['hazard']}" + ("?" + q if q else "")
                if ex.save(url) is not None:
                    it["static"] = True
                    n += 1
        ex.write(static_path("/api/plans" + ("?" + q if q else "")), idx)
        log.info("Plany %s: %d na liście, %d pełnych; razem %d plików, %.1f MB",
                 scn or "stan rzeczywisty", len(idx["items"]), n, ex.n, ex.bytes / 1e6)


def run_plans(out: Path = OUT_DEFAULT) -> None:
    """Tylko plany reagowania: python -m pozoga.export_static plans"""
    _clear(out / "plans")
    export_plans(Exporter(out))


INFRA_BUCKETS = 16     # szczegóły obiektów: infra/object/{rodzaj}__{hash % 16}.json


def infra_bucket(oid: str) -> int:
    """Musi odpowiadać infraBucket() w web/src/api.ts (ASCII id)."""
    h = 0
    for ch in oid:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h % INFRA_BUCKETS


def export_infra(ex: "Exporter") -> None:
    """Infrastruktura: meta, ekspozycja, warstwy (punkty i linie scalone) każdego rodzaju oraz szczegóły obiektów
    o krytyczności 3 (bez mostów drogowych) i wskazanych w rekomendacjach Delta / na liście zagrożonych."""
    meta = ex.save("/api/infra/meta")
    if meta is None:
        log.warning("Infrastruktura: brak danych — pomijam")
        return
    hot = ex.save("/api/infra/exposure") or []
    for k in meta["kinds"]:
        if k["count"]:
            ex.save(f"/api/infra/{'lines' if k['geom'] == 'line' else 'points'}?kind={k['id']}")
    line_kinds = [k["id"] for k in meta["kinds"] if k["geom"] == "line"]
    ids = [r["id"] for r in db.query_rows("""SELECT id FROM infra WHERE crit >= 3 AND kind <> ALL(%s)
                                             AND kind <> 'most_drogowy' ORDER BY id""", (line_kinds,))]
    ids += [r["id"] for r in db.query_rows("""SELECT DISTINCT x->>'id' id FROM delta_reco,
                                              jsonb_array_elements(payload->'infra') x WHERE kind = 'infrastruktura'""")]
    ids += [h["id"] for h in hot]
    shards: dict[str, dict] = {}
    for oid in dict.fromkeys(ids):
        d = ex.fetch(f"/api/infra/object/{oid}")
        if d is not None:
            shards.setdefault(f"{oid.split(':')[1]}__{infra_bucket(oid)}", {})[oid] = d
    for key, v in shards.items():
        ex.write(f"infra/object/{key}.json", v)
    log.info("Infrastruktura: %d obiektów ze szczegółami; razem %d plików, %.1f MB",
             sum(map(len, shards.values())), ex.n, ex.bytes / 1e6)


def infra_search_rows() -> list[dict]:
    from .api.infra import SEARCH_KINDS
    from .ingest.infra import KINDS
    try:
        rows = db.query_rows("""SELECT 'infra' AS type, id, name AS label, kind AS sub, round(lat::numeric, 5) lat,
                                       round(lon::numeric, 5) lon FROM infra
                                WHERE name IS NOT NULL AND crit >= 3 AND kind = ANY(%s) ORDER BY id""", (list(SEARCH_KINDS),))
    except Exception:  # noqa: BLE001
        return []
    for r in rows:
        r["sub"] = KINDS[r["sub"]][0].lower()
        r["lat"], r["lon"] = float(r["lat"]), float(r["lon"])
    return rows


def _clear(d: Path) -> None:
    if d.exists():
        for f in sorted(d.rglob("*"), reverse=True):
            f.unlink() if f.is_file() else f.rmdir()


def run_infra(out: Path = OUT_DEFAULT) -> None:
    """Tylko infrastruktura: python -m pozoga.export_static infra"""
    _clear(out / "infra")
    ex = Exporter(out)
    export_infra(ex)
    p = out / "search_index.json"
    if p.exists():  # dopisz obiekty infrastruktury do istniejącego indeksu wyszukiwarki
        idx = [r for r in json.loads(p.read_text(encoding="utf-8")) if r.get("type") != "infra"]
        ex.write("search_index.json", idx + infra_search_rows())
    log.info("GOTOWE (infrastruktura): %d plików, %.1f MB", ex.n, ex.bytes / 1e6)


def export_objects_pl(ex: "Exporter") -> dict:
    """Obiekty PSP dla całej Polski (psp_object): objects/pl/woj/<woj>__cat-<kategoria>.json (zwarte wiersze z danymi
    karty), density.json (H3 r5 — widok kraju), coverage/<teryt|pl>.json (kompletność powiatu) i meta.json."""
    from . import db
    from .objects_psp import catalog
    cats = [c["id"] for c in catalog()["kategorie"]]
    wojs = [r["woj"] for r in db.query_rows("SELECT DISTINCT woj FROM psp_object WHERE woj IS NOT NULL ORDER BY 1")]
    files = {}
    for w in wojs:
        for c in cats:
            d = ex.save(f"/api/objects/pl/woj/{w}?cat={c}")
            files[f"{w}:{c}"] = len(d["rows"]) if d else 0
            for tier in ("big", "small"):
                ex.save(f"/api/objects/pl/shapes/{w}?cat={c}&tier={tier}")
    ex.save("/api/objects/pl/density")
    ex.save("/api/objects/pl/meta")
    ex.save("/api/objects/pl/coverage/pl")
    for r in db.query_rows("SELECT DISTINCT pow FROM psp_object WHERE pow IS NOT NULL ORDER BY 1"):
        ex.save(f"/api/objects/pl/coverage/{r['pow']}")
    meta = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "woj": wojs, "kategorie": cats,
            "obiekty": sum(files.values()), "pliki": files,
            "zrodla": [dict(r) for r in db.query_rows("""SELECT u.s zrodlo, count(*) n FROM psp_object, unnest(sources) u(s)
                                                       GROUP BY 1 ORDER BY 2 DESC""")]}
    ex.write("objects/pl/files.json", meta)
    return meta


def run_objects_pl(out: Path = OUT_DEFAULT) -> dict:
    """Tylko obiekty PSP całej Polski: python -m pozoga.export_static objects_pl [katalog]"""
    _clear(out / "objects" / "pl")
    ex = Exporter(out)
    meta = export_objects_pl(ex)
    log.info("GOTOWE (obiekty PSP, cała Polska): %d obiektów, %d plików, %.1f MB", meta["obiekty"], ex.n, ex.bytes / 1e6)
    return meta


def export_teraz(ex: "Exporter") -> None:
    """Porządek informacji (etap Q): obrysy dużych obiektów (`/api/infra/areas`) i punkty z progiem obrysu `z`
    dla rodzajów z obrysami; lista „Teraz” dla kraju, województw i komend PSP; stan źródeł."""
    meta = ex.save("/api/infra/meta")      # rodzaj „kopalnia” i liczby obrysów
    if meta:
        for k in meta["kinds"]:
            if k.get("shapes") and k["geom"] != "line":
                ex.save(f"/api/infra/areas?kind={k['id']}")
                ex.save(f"/api/infra/points?kind={k['id']}")      # nadpisuje punkty: dochodzi `z`
    ex.save("/api/sources/status")
    from .api import area as A
    H = A.hierarchy()
    ids = ["pl"] + sorted(u for u, x in H["units"].items() if x["level"] == "woj") \
        + sorted(u for u, x in H["units"].items() if x["level"] == "kppsp" and u in H["parent"])
    for aid in ids:
        try:
            ex.save(f"/api/attention?area={aid}")
        except Exception as e:  # noqa: BLE001
            log.warning("Teraz %s: %s", aid, e)
    log.info("Teraz i obrysy: %d plików, %.1f MB", ex.n, ex.bytes / 1e6)


def run_routing(out: Path = OUT_DEFAULT) -> list[dict]:
    """Narzędzie „Trasa A→B” w demo: wycinek grafu drogowego obszaru ćwiczeń (routing/<region>.bin + index.json) —
    przeglądarka liczy trasy sama (web/src/map/route.ts). Zasięg: punkty scenariuszy ćwiczeń + margines."""
    from . import live_record
    from .routing import browser, route
    pts = []
    for p in live_record.scenarios():
        def walk(o):
            if isinstance(o, dict):
                if isinstance(o.get("lat"), (int, float)) and isinstance(o.get("lon"), (int, float)):
                    pts.append((o["lon"], o["lat"]))
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads(p.read_text(encoding="utf-8")).get("steps", []))
    d = out / "routing"
    _clear(d)
    d.mkdir(parents=True, exist_ok=True)
    idx = []
    if not pts:
        return idx
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    want = (min(xs) - 0.25, min(ys) - 0.14, max(xs) + 0.25, max(ys) + 0.14)
    log.info("trasowanie w przeglądarce: zasięg %s z %d punktów", [round(x, 3) for x in want], len(pts))
    for rp in route._region_paths():
        bb = json.loads(rp.with_suffix(".bbox.json").read_text()) if rp.with_suffix(".bbox.json").exists() else None
        if not bb or not all(bb[0] <= x <= bb[2] and bb[1] <= y <= bb[3] for x, y in pts):
            continue
        cut = (max(want[0], bb[0]), max(want[1], bb[1]), min(want[2], bb[2]), min(want[3], bb[3]))
        info = browser.export(rp.stem, cut, d / f"{rp.stem}.bin")
        idx.append({"name": "obszar ćwiczeń (powiat kościerski i okolice)", "file": info["file"], "bbox": info["bbox"],
                    "nodes": info["nodes"], "edges": info["edges"]})
        log.info("trasowanie w przeglądarce: %s (%.1f MB)", info["file"], info["bytes"] / 1e6)
        break
    (d / "index.json").write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
    return idx


DROP_ROUTE_CLASSES = ("track", "service")     # drogi leśne / polne i wewnętrzne: 52% odcinków grafu; karta liczy dojazd wozu ciężkiego
ROUTE_BUFFER_KM = 15                          # bufor województwa (założenie): JRG z sąsiedniego województwa blisko granicy


def export_routing_pl(out: Path = OUT_DEFAULT) -> list[dict]:
    """Graf drogowy całej Polski dla przeglądarki, po województwach (wielokąt + 15 km), bez dróg leśnych i wewnętrznych:
    ref/trasy/{woj}.bin.gz + ref/trasy/index.json. Do karty wyjazdowej (trasa JRG → miejsce) i trybu offline.
    Wymaga pełnego grafu (data/derived/roads/graph.npz) — budowane lokalnie, do demo trafia paczką `ref-pl`."""
    import gzip

    import numpy as np
    import shapely
    from shapely import wkb
    from .routing import browser
    from .routing import graph as G
    d = out / "ref" / "trasy"
    d.mkdir(parents=True, exist_ok=True)
    g = G.load()
    rows = db.query_rows("""SELECT id, name, ST_AsBinary(ST_Transform(ST_Buffer(ST_Transform(geom, 2180), %s), 4326)) b
                            FROM admin_unit WHERE level = 'woj' ORDER BY id""", (ROUTE_BUFFER_KM * 1000,))
    idx = []
    for r in rows:
        w = r["id"].split(":")[1]
        poly = wkb.loads(bytes(r["b"]))
        x0, y0, x1, y1 = poly.bounds
        pre = (g["node_lon"] >= x0) & (g["node_lon"] <= x1) & (g["node_lat"] >= y0) & (g["node_lat"] <= y1)
        mask = np.zeros(len(pre), bool)
        ii = np.flatnonzero(pre)
        mask[ii] = shapely.contains_xy(poly, g["node_lon"][ii], g["node_lat"][ii])
        sub = G.subgraph(g, None, node_mask=mask, drop_classes=DROP_ROUTE_CLASSES)
        tmp = d / f"{w}.bin"
        info = browser.export(f"woj-{w}", None, tmp, g=sub)
        raw = tmp.read_bytes()
        (d / f"{w}.bin.gz").write_bytes(gzip.compress(raw, 6))
        tmp.unlink()
        idx.append({"woj": w, "name": r["name"], "file": f"{w}.bin.gz", "bbox": info["bbox"], "nodes": info["nodes"],
                    "edges": info["edges"], "bytes": (d / f"{w}.bin.gz").stat().st_size, "raw": len(raw)})
        log.info("trasy %s %s: %d węzłów, %d odcinków, %.1f MB (gz %.1f MB)", w, r["name"], info["nodes"], info["edges"],
                 len(raw) / 1e6, idx[-1]["bytes"] / 1e6)
    meta = {"woj": idx, "bufor_km": ROUTE_BUFFER_KM, "pominiete_klasy": list(DROP_ROUTE_CLASSES),
            "zrodlo": "OpenStreetMap (ODbL) — graf dróg Pożoga", "data": date.today().isoformat()}
    (d / "index.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return idx


def export_ksrg_gminy(out: Path = OUT_DEFAULT) -> int:
    """Historia interwencji KSRG per gmina (ksrg_hist.by_woj) → ref/ksrg/{woj}.json. Tabeli psp_daily nie ma w zrzucie demo,
    więc pliki buduje się lokalnie i dostarcza paczką `ref-pl`."""
    from . import ksrg_hist
    d = out / "ref" / "ksrg"
    d.mkdir(parents=True, exist_ok=True)
    n = 0
    for w, v in ksrg_hist.by_woj().items():
        (d / f"{w}.json").write_text(json.dumps(v, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        n += len(v["g"])
    log.info("historia KSRG: %d gmin", n)
    return n


def run_osint(out: Path = OUT_DEFAULT) -> dict:
    """Otwarte źródła dodatkowe dla demo: python -m pozoga.export_static osint (GIOŚ, śnieg ECMWF; każde źródło osobno — błąd jednego
    nie zatrzymuje pozostałych)."""
    ex = Exporter(out)
    res = {}
    try:
        res["airq"] = len((ex.save("/api/osint/airq") or {}).get("s", []))
    except Exception as e:  # noqa: BLE001
        log.warning("osint airq: %s", e)
        res["airq"] = f"błąd: {e}"
    try:        # obciążenie śniegiem: świeża prognoza ECMWF przy eksporcie (ten sam plik co /api/osint/snow)
        from .ingest import snow_load
        snow_load.update()
        res["snow"] = (ex.save("/api/osint/snow") or {}).get("bieg")
    except Exception as e:  # noqa: BLE001
        log.warning("osint snow: %s", e)
        res["snow"] = f"błąd: {e}"
    log.info("osint: %s", res)
    return res


def write_ref_meta(out: Path, gminy: int, trasy: list[dict]) -> dict:
    """ref/meta.json — opis paczki ref-pl (wymagany przez fetch-demo-data.mjs)."""
    meta = {"data": date.today().isoformat(), "ksrg_gminy": gminy, "trasy_woj": len(trasy),
            "trasy_bajty": sum(t["bytes"] for t in trasy)}
    (out / "ref").mkdir(parents=True, exist_ok=True)
    (out / "ref" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta


def run_teraz(out: Path = OUT_DEFAULT) -> None:
    """Tylko porządek informacji i obrysy: python -m pozoga.export_static teraz"""
    for f in list((out / "infra").glob("areas__*.json")) + list(out.glob("attention__*.json")):
        f.unlink()
    export_teraz(Exporter(out))


def run_wx(out: Path = OUT_DEFAULT) -> None:
    """Zmierzony błąd prognozy ICON na stacjach (stan potoku wx-hourly): python -m pozoga.export_static wx"""
    from .weather import verify_point as V
    rows = V.summary(days=30)
    try:
        d = db.query_rows("""SELECT count(DISTINCT day) n, min(day)::text d0, max(day)::text d1,
                                    count(DISTINCT source || ':' || station) st FROM wx_skill WHERE day >= current_date - 30""")[0]
        src = db.query_rows("""SELECT k.source, count(DISTINCT k.station) n FROM wx_skill k WHERE k.day >= current_date - 30
                               GROUP BY 1 ORDER BY 2 DESC""")
    except Exception:  # noqa: BLE001 — brak tabel: stan potoku niedostępny
        d, src = {"n": 0, "d0": None, "d1": None, "st": 0}, []
    from .weather import obs as OBS
    out_d = {"generated": datetime.now(timezone.utc).isoformat(timespec="minutes"), "days": int(d["n"] or 0),
             "from": d["d0"], "to": d["d1"], "stations": int(d["st"] or 0),
             "sources": [{"source": OBS.SOURCE_LABEL.get(r["source"], r["source"]), "stations": int(r["n"])} for r in src],
             "preliminary": int(d["n"] or 0) < 30,
             "rows": [{"model": r["model"], "field": r["field"], "b0": int(r["b0"]), "b1": int(r["b1"]), "n": int(r["n"]),
                       "mae": round(float(r["mae"]), 2), "bias": round(float(r["bias"]), 2), "stations": int(r["stations"])}
                      for r in rows if r["n"]],
             "units": {"gust": "m/s", "wind": "m/s", "wdir": "°", "temp": "°C", "rh": "%", "precip": "mm/h"},
             "method": "ICON z DWD w komórce najbliższej stacji vs pomiar stacji (IMGW, DWD, ČHMÚ); MAE = średni błąd "
                       "bezwzględny, obciążenie = prognoza − pomiar; poryw i opad tylko z godzin z ≥ 5 pomiarami 10-min"}
    Exporter(out).write("wx/skill.json", out_d)
    log.info("wx/skill.json: %d dób, %d stacji, %d wierszy", out_d["days"], out_d["stations"], len(out_d["rows"]))


def run_delta(out: Path = OUT_DEFAULT) -> None:
    """Tylko część Delta (bez pełnego eksportu): python -m pozoga.export_static delta"""
    for d in (out / "delta", out / "team"):
        if d.exists():
            for f in sorted(d.rglob("*"), reverse=True):
                f.unlink() if f.is_file() else f.rmdir()
    ex = Exporter(out)
    export_delta(ex)
    log.info("GOTOWE (Delta): %d plików, %.1f MB", ex.n, ex.bytes / 1e6)


def run(out: Path = OUT_DEFAULT) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if out.exists():
        for f in sorted(out.rglob("*"), reverse=True):
            f.unlink() if f.is_file() else f.rmdir()
    ex = Exporter(out)

    meta = ex.fetch("/api/meta")
    days = PRESET_DAYS + [meta["default_day"]]
    meta.update(static=True, static_days=days, static_windows=WINDOWS, static_report_levels=list(STATIC_REPORT_LEVELS),
                snapshot_at=date.today().isoformat(), jobs=[])
    ex.write("meta.json", meta)

    # analityka i warstwy stałe
    for u in ["/api/stats/yearly", "/api/stats/seasonality", "/api/stats/weekday", "/api/stats/regions?level=woj",
              "/api/stats/regions?level=nadl&order=forest", "/api/report/model", "/api/static_sources", "/api/stations",
              "/api/stats/validation", "/api/stats/burned", "/api/feedback/options"]:
        ex.save(u)
    for lvl in ("woj", "nadl", "kppsp"):
        ex.save(f"/api/admin?level={lvl}")

    # dni
    incident_ids: set[int] = set()
    for d in days:
        for u in (f"/api/summary?day={d}", f"/api/forest_danger?day={d}", f"/api/risk?day={d}", f"/api/weather_points?day={d}"):
            ex.save(u)
        alerts = ex.save(f"/api/alerts?day={d}") or []
        incident_ids |= {int(a["id"]) for a in alerts}
        dd = date.fromisoformat(d)
        for w in WINDOWS:
            start = (dd - timedelta(days=w - 1)).isoformat()
            fc = ex.save(f"/api/incidents?start={start}&end={d}") or {"features": []}
            incident_ids |= {int(f["properties"]["id"]) for f in fc["features"]}
            for inc_static in ("true", "false"):
                ex.save(f"/api/hotspots?start={start}&end={d}&include_static={inc_static}")
        log.info("dzień %s: %d plików, %.1f MB", d, ex.n, ex.bytes / 1e6)

    # incydenty + scenariusze, obiekty z nimi powiązane
    linked: dict[str, set[str]] = {"admin_unit": set(), "fire_station": set(), "weather_point": set()}
    # największe spalenizny z Sentinel-2 też trafiają do demo
    incident_ids |= {r["incident_id"] for r in db.query_rows(
        "SELECT incident_id FROM burned_area WHERE status = 'ok' ORDER BY burned_ha_low DESC LIMIT 40")}
    burned = {r["incident_id"] for r in db.query_rows("SELECT incident_id FROM burned_area")}
    for iid in sorted(incident_ids):
        d = ex.save(f"/api/ontology/incident/{iid}")
        ex.save(f"/api/scenario/{iid}")
        if iid in burned:
            ex.save(f"/api/burned/{iid}")
        for l in (d or {}).get("links", []):
            if l["type"] in linked:
                linked[l["type"]].add(l["id"])
    log.info("incydenty: %d, razem %d plików, %.1f MB", len(incident_ids), ex.n, ex.bytes / 1e6)

    # jednostki administracyjne: wszystkie (uproszczone obrysy)
    for uid in [r["id"] for r in db.query_rows("SELECT id FROM admin_unit ORDER BY id")]:
        ex.save(f"/api/ontology/admin_unit/{uid}", _simplify_admin)
    log.info("jednostki: razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)

    # raporty jednostek (bez gmin — ~2,5 tys. raportów to za dużo na demo)
    for uid in [r["id"] for r in db.query_rows("SELECT id FROM admin_unit WHERE level = ANY(%s) ORDER BY id",
                                               (list(STATIC_REPORT_LEVELS),))]:
        ex.save(f"/api/report/unit/{uid}")
    log.info("raporty: razem %d plików, %.1f MB", ex.n, ex.bytes / 1e6)

    for sid in sorted(linked["fire_station"]):
        ex.save(f"/api/ontology/fire_station/{sid}")
    wp = [r["id"] for r in db.query_rows("SELECT id FROM weather_point")]
    end = date.fromisoformat(meta["default_day"])
    for pid in wp:
        ex.save(f"/api/ontology/weather_point/{pid}")
        ex.save(f"/api/weather/{pid}?start={(end - timedelta(days=60)).isoformat()}&end={end.isoformat()}")

    # komórki H3: shardy wg rodzica r3
    shards: dict[str, dict] = {}
    for cell in [r["h3"] for r in db.query_rows("SELECT h3 FROM grid_cell")]:
        d = ex.fetch(f"/api/ontology/grid_cell/{cell}")
        if d is not None:
            shards.setdefault(h3.cell_to_parent(cell, CELL_SHARD_RES), {})[cell] = d
    for parent, cells in shards.items():
        ex.write(f"ontology/grid_cell/{parent}.json", cells)

    # indeks wyszukiwarki (filtrowany po stronie klienta)
    idx = db.query_rows("""SELECT 'admin_unit' AS type, id, name AS label, level AS sub,
                                  round(ST_Y(ST_PointOnSurface(geom))::numeric, 4) lat,
                                  round(ST_X(ST_PointOnSurface(geom))::numeric, 4) lon FROM admin_unit""")
    if linked["fire_station"]:
        idx += db.query_rows("""SELECT 'fire_station' AS type, id::text, name AS label, kind AS sub,
                                       round(ST_Y(geom)::numeric, 5) lat, round(ST_X(geom)::numeric, 5) lon
                                FROM fire_station WHERE id = ANY(%s)""", ([int(s) for s in linked["fire_station"]],))
    ex.write("search_index.json", idx + infra_search_rows())
    export_delta(ex)
    export_infra(ex)
    export_plans(ex)
    dmeta = ex.fetch("/api/delta/meta")
    if dmeta:
        export_areas(ex, dmeta)
        export_forecast(ex)
        export_teraz(ex)
    log.info("GOTOWE: %d plików, %.1f MB w %s", ex.n, ex.bytes / 1e6, out)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    args = sys.argv[1:]
    if args[:1] == ["delta"]:
        run_delta(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["areas"]:
        run_areas(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["forecast"]:
        run_forecast(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["infra"]:
        run_infra(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["live"]:   # ćwiczenie na żywo: przebieg nagrany przez prawdziwy backend (live/<id>.json)
        from . import live_record
        o = Path(args[1]) if len(args) > 1 else OUT_DEFAULT
        try:
            run_sluzba(o)       # Służba w demo (gotowość, karty obiektów) — przed nagraniem, niezależnie od jego wyniku
        except Exception as e:  # noqa: BLE001
            log.warning("eksport Służby: %s", e)
        live_record.run(o)
        try:
            run_routing(o)      # trasa A→B w demo (wycinek grafu dla przeglądarki)
        except Exception as e:  # noqa: BLE001 — brak wycinka grafu nie wstrzymuje wydania
            log.warning("eksport grafu dla przeglądarki: %s", e)
    elif args[:1] == ["routing"]:
        run_routing(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["osint"]:
        run_osint(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["wx"]:
        run_wx(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["teraz"]:
        run_teraz(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["plans"]:
        run_plans(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["objects_pl"]:
        run_objects_pl(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["ref_pl"]:     # graf dróg po województwach + historia KSRG (lokalnie, paczka ref-pl)
        o = Path(args[1]) if len(args) > 1 else OUT_DEFAULT
        n = export_ksrg_gminy(o)
        idx = export_routing_pl(o)
        write_ref_meta(o, n, idx)
    elif args[:1] == ["ksrg"]:
        export_ksrg_gminy(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    elif args[:1] == ["sluzba"]:
        run_sluzba(Path(args[1]) if len(args) > 1 else OUT_DEFAULT)
    else:
        run(Path(args[0]) if args else OUT_DEFAULT)
