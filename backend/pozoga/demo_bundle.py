"""Paczki codziennego potoku demo (GitHub Actions → wydanie → Vercel).

* `ref`      — jednorazowo, z pełnej instancji: szczupły zrzut bazy (pg_dump -Fc bez danych tylko do trenowania modeli,
               bez kont i dziennika), ostatnie 30 dni `risk_daily` (CSV.gz) i pliki `data/{models,derived,glofas,ens}`;
               całość pocięta na części < 50 MB z manifestem sha256 (trafia na gałąź `demo-ref`).
* `restore`  — w potoku: składa części, sprawdza sha256, odtwarza bazę i pliki.
* `state-dump` / `state-restore` — stan narastający między przebiegami (archiwum wydań, sumy dobowe radaru i telemetrii,
               ocena miesięczna).
* `validate` — sprawdza eksport przed publikacją (wydanie z dziś, komórki z zagrożeniami, liczba plików).
* `pointer`  — mały wskaźnik `web/demo-data.json` (data, adres paczki, sha256), którego commit uruchamia wdrożenie.

Polecenia pg_dump / pg_restore idą przez `--pg` (np. `docker exec -i <kontener> pg_dump -U pozoga -d pozoga`), żeby
wersja narzędzi zgadzała się z serwerem (postgis/postgis:16-3.4).

    python -m pozoga.demo_bundle ref --out DIR --pg "docker exec -i pozoga-db-1"
    python -m pozoga.demo_bundle restore --src DIR --pg "docker exec -i <id>"
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import logging
import shlex
import subprocess
import sys
import tarfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db
from .config import DATA_DIR

log = logging.getLogger(__name__)
CHUNK = 45 * 1024 * 1024
PG_ARGS = "-U pozoga -d pozoga"
# dane potrzebne tylko do trenowania / zasilania modeli albo prywatne — bez danych (sama struktura)
NO_DATA = ["risk_daily", "ndvi_cell", "psp_daily", "power_daily", "opad_daily", "building_cell", "nowcast_raw",
           "spatial_ref_sys", "app_session", "app_user", "audit_log", "subscription", "alert_sent", "feedback",
           "reco_assign", "reco_comment", "team_event", "shift_handover", "delta_reco_log"]
RISK_DAYS = 30
DATA_PARTS = ["models", "derived", "glofas", "ens"]
SKIP_FILES = {"training_set.parquet", "graph.npz", "poi.parquet"}   # graf drogowy całej Polski — za duży (wycinki: TERRAIN_PARTS)
# plan terenowy w nagraniach ćwiczeń: wycinki grafu drogowego + POI, paliwo (siatka pożaru), kafle DEM — osobna paczka
TERRAIN_PARTS = ["derived/roads/regions", "derived/fuel", "derived/dem_tiles"]
STATE_TABLES = ["delta_issue", "hazard_forecast_archive", "forecast_archive", "radar_daily", "tele_station", "tele_daily",
                "delta_eval"]
TZ = ZoneInfo("Europe/Warsaw")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _pg(prefix: str, tool: str, args: str) -> list[str]:
    return shlex.split(prefix) + [tool] + shlex.split(PG_ARGS) + shlex.split(args)


def _split(src: Path, out: Path) -> list[dict]:
    parts = []
    with src.open("rb") as f:
        for i, b in enumerate(iter(lambda: f.read(CHUNK), b"")):
            p = out / f"{src.name}.part{i:03d}"
            p.write_bytes(b)
            parts.append({"name": p.name, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()})
    return parts


def ref(out: Path, pg: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "_build"
    tmp.mkdir(exist_ok=True)
    dump = tmp / "ref.dump"
    with dump.open("wb") as f:
        subprocess.run(_pg(pg, "pg_dump", "-Fc -Z 6 " + " ".join(f"--exclude-table-data={t}" for t in NO_DATA)),
                       stdout=f, check=True)
    risk = tmp / "risk_daily.csv.gz"
    d1 = db.query_rows("SELECT max(date) d FROM risk_daily")[0]["d"]
    with db.conn() as c, gzip.open(risk, "wb") as g:
        with c.cursor().copy("COPY (SELECT * FROM risk_daily WHERE date > %s) TO STDOUT WITH CSV HEADER",
                             (d1 - timedelta(days=RISK_DAYS),)) as cp:
            for chunk in cp:
                g.write(chunk)
    files = tmp / "data.tar.gz"
    with tarfile.open(files, "w:gz") as t:
        for part in DATA_PARTS:
            for p in sorted((DATA_DIR / part).rglob("*")):
                if p.is_file() and p.name not in SKIP_FILES:
                    t.add(p, arcname=str(p.relative_to(DATA_DIR)))
    manifest = {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "risk_until": d1.isoformat(),
                "postgres": "postgis/postgis:16-3.4", "files": []}
    for f in (dump, risk, files):
        manifest["files"].append({"name": f.name, "bytes": f.stat().st_size, "sha256": _sha(f), "parts": _split(f, out)})
        f.unlink()
    tmp.rmdir()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    log.info("Paczka referencyjna: %s", [(f["name"], round(f["bytes"] / 1e6, 1), len(f["parts"])) for f in manifest["files"]])
    return manifest


def terrain(out: Path) -> dict:
    """Dopisz do istniejącej paczki referencyjnej (`out` z manifest.json, np. checkout gałęzi demo-ref) dane terenowe
    z DATA_DIR (TERRAIN_PARTS) jako `terrain.tar.gz`; poprzednia wersja tej paczki jest zastępowana."""
    mf = out / "manifest.json"
    m = json.loads(mf.read_text())
    tmp = out / "_build"
    tmp.mkdir(exist_ok=True)
    _buildings_export()
    _hydrants_export()
    f = tmp / "terrain.tar.gz"
    with tarfile.open(f, "w:gz") as t:
        for part in TERRAIN_PARTS:
            for p in sorted((DATA_DIR / part).rglob("*")):
                if p.is_file():
                    t.add(p, arcname=str(p.relative_to(DATA_DIR)))
    for old in [x for x in m["files"] if x["name"] == f.name]:
        for part in old["parts"]:
            (out / part["name"]).unlink(missing_ok=True)
    m["files"] = [x for x in m["files"] if x["name"] != f.name]
    m["files"].append({"name": f.name, "bytes": f.stat().st_size, "sha256": _sha(f), "parts": _split(f, out)})
    m["terrain_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    f.unlink()
    tmp.rmdir()
    mf.write_text(json.dumps(m, indent=1))
    log.info("Paczka terenowa: %.1f MB", m["files"][-1]["bytes"] / 1e6)
    return m["files"][-1]


def _buildings_export() -> None:
    """Komórki zabudowy (`building_cell`, w paczce referencyjnej tylko schemat — cała Polska to ~1 mln wierszy) dla
    obszarów wycinków grafu: `regions/<nazwa>.buildings.parquet`. Bez nich plan ewakuacji w nagraniu nie widzi ludności.
    Brane są całe komórki r6 dotykające obszaru, bo udział ludności liczony jest w obrębie komórki r6."""
    import pandas as pd
    for bb in sorted((DATA_DIR / "derived" / "roads" / "regions").glob("*.bbox.json")):
        w, s, e, n = json.loads(bb.read_text())
        df = pd.DataFrame(db.query_rows("""
            SELECT h3, h3_r6, n, ST_X(geom) lon, ST_Y(geom) lat FROM building_cell
            WHERE h3_r6 IN (SELECT DISTINCT h3_r6 FROM building_cell WHERE geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326))""",
                                        (w, s, e, n)))
        name = bb.name.removesuffix(".bbox.json")
        if df.empty:
            log.warning("Zabudowa %s: brak komórek (building_cell pusta?)", name)
            continue
        df.to_parquet(bb.with_name(f"{name}.buildings.parquet"), index=False)
        log.info("Zabudowa %s: %d komórek r9", name, len(df))


def _buildings_restore() -> None:
    import pandas as pd
    if db.query_rows("SELECT EXISTS (SELECT 1 FROM building_cell) e")[0]["e"]:
        return
    for p in sorted((DATA_DIR / "derived" / "roads" / "regions").glob("*.buildings.parquet")):
        df = pd.read_parquet(p)
        db.upsert_df(df, "building_cell", key=["h3"], columns=["h3", "h3_r6", "n", "lat", "lon"],
                     geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
        log.info("Zabudowa z %s: %d komórek", p.name, len(df))


def _hydrants_export() -> None:
    """Hydranty z OSM (`ops_hydrant`, poza paczką referencyjną — cała Polska to ~400 tys.) dla obszarów wycinków grafu:
    `regions/<nazwa>.hydrants.parquet`. Bez nich agent Woda w nagraniu widzi tylko zbiorniki i cieki."""
    import pandas as pd
    if not db.query_rows("SELECT to_regclass('ops_hydrant') IS NOT NULL e")[0]["e"]:
        log.warning("Hydranty: brak tabeli ops_hydrant (python -m pozoga.ingest.osm_ops hydrants)")
        return
    for bb in sorted((DATA_DIR / "derived" / "roads" / "regions").glob("*.bbox.json")):
        w, s, e, n = json.loads(bb.read_text())
        df = pd.DataFrame(db.query_rows("""
            SELECT id, type, diameter, flow_lpm, pressure_bar, name, ST_X(geom) lon, ST_Y(geom) lat FROM ops_hydrant
            WHERE geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)""", (w, s, e, n)))
        name = bb.name.removesuffix(".bbox.json")
        if df.empty:
            log.warning("Hydranty %s: brak w obszarze", name)
            continue
        for c in ("diameter", "flow_lpm"):
            df[c] = df[c].astype("Int64")
        df.to_parquet(bb.with_name(f"{name}.hydrants.parquet"), index=False)
        log.info("Hydranty %s: %d", name, len(df))


def _hydrants_restore() -> None:
    import pandas as pd
    from .ingest import osm_ops
    files = sorted((DATA_DIR / "derived" / "roads" / "regions").glob("*.hydrants.parquet"))
    if not files:
        return
    db.execute(osm_ops.DDL)
    if db.query_rows("SELECT EXISTS (SELECT 1 FROM ops_hydrant) e")[0]["e"]:
        return
    for p in files:
        df = pd.read_parquet(p)
        db.upsert_df(df, "ops_hydrant", key=["id"], columns=["id", "type", "diameter", "flow_lpm", "pressure_bar", "name",
                                                              "lat", "lon"],
                     geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"})
        log.info("Hydranty z %s: %d", p.name, len(df))


def _join(src: Path, f: dict, dest: Path) -> Path:
    p = dest / f["name"]
    with p.open("wb") as o:
        for part in f["parts"]:
            b = (src / part["name"]).read_bytes()
            if hashlib.sha256(b).hexdigest() != part["sha256"]:
                raise ValueError(f"suma kontrolna części {part['name']} nie zgadza się")
            o.write(b)
    if _sha(p) != f["sha256"]:
        raise ValueError(f"suma kontrolna {f['name']} nie zgadza się")
    return p


def restore(src: Path, pg: str, work: Path) -> None:
    m = json.loads((src / "manifest.json").read_text())
    work.mkdir(parents=True, exist_ok=True)
    by = {f["name"]: _join(src, f, work) for f in m["files"]}
    with by["ref.dump"].open("rb") as f:   # błędy „już istnieje” (rozszerzenie postgis) są oczekiwane — sprawdzamy wynik
        r = subprocess.run(_pg(pg, "pg_restore", "--no-owner --no-privileges"), stdin=f, capture_output=True, text=True)
    errs = [x for x in r.stderr.splitlines() if "error" in x.lower() and "already exists" not in x]
    log.info("pg_restore: kod %s, istotnych błędów %d", r.returncode, len(errs))
    for x in errs[:20]:
        log.warning("%s", x)
    with db.conn() as c, gzip.open(by["risk_daily.csv.gz"], "rb") as g:
        with c.cursor().copy("COPY risk_daily FROM STDIN WITH CSV HEADER") as cp:
            for b in iter(lambda: g.read(1 << 20), b""):
                cp.write(b)
    with tarfile.open(by["data.tar.gz"], "r:gz") as t:
        t.extractall(DATA_DIR, filter="data")
    if "terrain.tar.gz" in by:
        with tarfile.open(by["terrain.tar.gz"], "r:gz") as t:
            t.extractall(DATA_DIR, filter="data")
        log.info("Dane terenowe (wycinki grafu, paliwo, DEM) rozpakowane")
        _buildings_restore()
        _hydrants_restore()
    n = {t: db.query_rows(f"SELECT count(*) n FROM {t}")[0]["n"] for t in ("grid_cell", "admin_unit", "risk_daily", "ops_unit")}
    log.info("Odtworzono: %s", n)
    if not n["grid_cell"] or not n["admin_unit"]:
        raise SystemExit("odtworzenie niekompletne: brak siatki lub obszarów")


def _existing(tables: list[str]) -> list[str]:
    have = {r["t"] for r in db.query_rows("SELECT tablename t FROM pg_tables WHERE schemaname = 'public'")}
    return [t for t in tables if t in have]


def state_dump(out: Path, pg: str) -> None:
    tabs = _existing(STATE_TABLES)
    with out.open("wb") as f:
        subprocess.run(_pg(pg, "pg_dump", "-Fc --data-only " + " ".join(f"-t {t}" for t in tabs)), stdout=f, check=True)
    log.info("Stan demo: %s → %s (%.1f MB)", tabs, out, out.stat().st_size / 1e6)


def state_restore(src: Path, pg: str) -> None:
    if not src.exists() or not src.stat().st_size:
        log.info("Stan demo: brak (pierwszy przebieg)")
        return
    for t in _existing(STATE_TABLES):
        db.execute(f"TRUNCATE {t}")
    with src.open("rb") as f:
        r = subprocess.run(_pg(pg, "pg_restore", "--data-only --disable-triggers"), stdin=f, capture_output=True, text=True)
    log.info("Stan demo odtworzony (kod %s) %s", r.returncode, r.stderr[-500:])


def validate(data: Path, today: date | None = None) -> list[str]:
    """Lista błędów (pusta = można publikować)."""
    today = today or datetime.now(TZ).date()
    errs = []
    try:
        meta = json.loads((data / "delta" / "meta.json").read_text())
    except Exception as e:  # noqa: BLE001
        return [f"brak delta/meta.json: {e}"]
    if meta.get("issued") != today.isoformat():
        errs.append(f"wydanie {meta.get('issued')} ≠ dziś {today}")
    try:
        hz = json.loads((data / "delta" / "hazards__k-0.json").read_text())
        cells = hz.get("cells", hz) if isinstance(hz, dict) else hz
        if not cells:
            errs.append("brak komórek z zagrożeniami w dobie 0")
        elif not any(c.get("p") is not None for c in cells if isinstance(c, dict)):
            log.warning("brak P (prognoza zespołowa) w dobie 0 — publikuję, karta mówi to wprost")
    except Exception as e:  # noqa: BLE001
        errs.append(f"brak delta/hazards__k-0.json: {e}")
    n = sum(1 for p in data.rglob("*.json"))
    if n < 3000:
        errs.append(f"za mało plików: {n}")
    for need in ("team/events.json", "area/index.json", "delta/recommendations.json", "meta.json"):
        if not (data / need).exists():
            errs.append(f"brak {need}")
    if not (data / "live" / "index.json").exists():
        log.warning("brak live/index.json — demo bez ćwiczenia na żywo")
    return errs


def pack(data: Path, out: Path) -> dict:
    """tar.gz katalogu danych demo (deterministyczna kolejność plików)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as t:
        for p in sorted(data.rglob("*")):
            if p.is_file():
                t.add(p, arcname=str(p.relative_to(data)))
    out.write_bytes(buf.getvalue())
    return {"bytes": out.stat().st_size, "sha256": _sha(out)}


def pointer(data: Path, tar: Path, url: str, out: Path) -> dict:
    meta = json.loads((data / "delta" / "meta.json").read_text())
    p = {"date": datetime.now(TZ).date().isoformat(), "issued": meta.get("issued"),
         "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "url": url, "bytes": tar.stat().st_size, "sha256": _sha(tar)}
    out.write_text(json.dumps(p, indent=1) + "\n")
    return p


OBJECTS_TAG = "obiekty-pl"


def objects_pack(data: Path, out_dir: Path, repo: str, pointer_out: Path) -> dict:
    """Paczka obiektów PSP całej Polski (export_static objects_pl → katalog z objects/pl/…) na osobnej gałęzi danych
    `obiekty-pl-data` (jeden plik, raw.githubusercontent.com): dane zmieniają się rzadko (BDOT10k, rejestry), więc nie
    wchodzą do codziennej paczki demo. Wskaźnik `web/objects-pl.json` (adres, sha256) czyta build Vercel
    (web/scripts/fetch-demo-data.mjs)."""
    src = data / "objects" / "pl"
    meta = json.loads((src / "meta.json").read_text())
    day = datetime.now(TZ).date().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    tar = out_dir / f"{OBJECTS_TAG}-{day}-{datetime.now(TZ):%H%M}.tar.gz"   # godzina: nowa nazwa = brak starej kopii w CDN
    info = pack(src, tar)
    p = {"date": day, "obiekty": meta.get("obiekty"), "potwierdzone": meta.get("potwierdzone"),
         "url": f"https://raw.githubusercontent.com/{repo}/{OBJECTS_TAG}-data/{tar.name}", **info}
    pointer_out.write_text(json.dumps(p, indent=1) + "\n")
    return {**p, "tar": str(tar)}


HYDRO_NAME = "wody-pl"
PART_BYTES = 45_000_000   # GitHub ostrzega od 50 MB na plik — większą paczkę dzielimy na części


def hydro_pack(tiles: Path, out_dir: Path, repo: str, pointer_out: Path) -> dict:
    """Paczka kafli wód (ingest.hydro tiles → {z}/{x}/{y}.pbf + meta.json) na tej samej gałęzi danych co obiekty.
    Gdy tar.gz > PART_BYTES — części `.00`, `.01`, … (sha256 liczone z całości, sklejane przy buildzie)."""
    meta = json.loads((tiles / "meta.json").read_text())
    return split_pack(tiles, HYDRO_NAME, out_dir, repo, pointer_out, {"kafle": meta.get("kafle")})


REF_NAME = "ref-pl"


def ref_pack(src: Path, out_dir: Path, repo: str, pointer_out: Path) -> dict:
    """Paczka ref-pl (export_static ref_pl → ref/meta.json, ref/trasy/{woj}.bin.gz, ref/ksrg/{woj}.json): graf dróg
    województw do trasy w karcie wyjazdowej i historia interwencji KSRG gmin — dane rzadko zmieniane, budowane lokalnie."""
    meta = json.loads((src / "meta.json").read_text())
    return split_pack(src, REF_NAME, out_dir, repo, pointer_out,
                      {"ksrg_gminy": meta.get("ksrg_gminy"), "trasy_woj": meta.get("trasy_woj")})


def split_pack(src: Path, name: str, out_dir: Path, repo: str, pointer_out: Path, extra: dict) -> dict:
    day = datetime.now(TZ).date().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    tar = out_dir / f"{name}-{day}-{datetime.now(TZ):%H%M}.tar.gz"   # godzina: nowa nazwa = brak starej kopii w CDN
    info = pack(src, tar)
    base = f"https://raw.githubusercontent.com/{repo}/{OBJECTS_TAG}-data/"
    p = {"date": day, **extra, "url": base + tar.name, **info}
    files = [tar]
    if info["bytes"] > PART_BYTES:
        data, files = tar.read_bytes(), []
        for i in range(0, len(data), PART_BYTES):
            f = out_dir / f"{tar.name}.{i // PART_BYTES:02d}"
            f.write_bytes(data[i:i + PART_BYTES])
            files.append(f)
        p["parts"] = [base + f.name for f in files]
    pointer_out.write_text(json.dumps(p, indent=1) + "\n")
    return {**p, "files": [str(f) for f in files]}


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m pozoga.demo_bundle")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("ref", "restore", "state-dump", "state-restore"):
        s = sub.add_parser(name)
        s.add_argument("--pg", default="", help="prefiks poleceń pg_dump/pg_restore, np. 'docker exec -i pozoga-db-1'")
        s.add_argument("path", type=Path)
        if name == "restore":
            s.add_argument("--work", type=Path, default=Path("/tmp/demo-ref-work"))
    tr = sub.add_parser("terrain")
    tr.add_argument("path", type=Path)
    v = sub.add_parser("validate")
    v.add_argument("data", type=Path)
    k = sub.add_parser("pack")
    k.add_argument("data", type=Path)
    k.add_argument("out", type=Path)
    p = sub.add_parser("pointer")
    p.add_argument("data", type=Path)
    p.add_argument("tar", type=Path)
    p.add_argument("url")
    p.add_argument("out", type=Path)
    o = sub.add_parser("objects-pack")
    o.add_argument("data", type=Path, help="katalog eksportu (z objects/pl/meta.json)")
    o.add_argument("out", type=Path, help="katalog na paczkę tar.gz")
    o.add_argument("--repo", default="szymonl-oss/Firement")
    o.add_argument("--pointer", type=Path, default=Path(__file__).resolve().parents[2] / "web" / "objects-pl.json")
    h = sub.add_parser("hydro-pack")
    h.add_argument("tiles", type=Path, help="katalog kafli wód (z meta.json)")
    h.add_argument("out", type=Path, help="katalog na paczkę tar.gz")
    h.add_argument("--repo", default="szymonl-oss/Firement")
    h.add_argument("--pointer", type=Path, default=Path(__file__).resolve().parents[2] / "web" / "wody-pl.json")
    rp = sub.add_parser("ref-pack")
    rp.add_argument("src", type=Path, help="katalog ref (z meta.json)")
    rp.add_argument("out", type=Path, help="katalog na paczkę tar.gz")
    rp.add_argument("--repo", default="szymonl-oss/Firement")
    rp.add_argument("--pointer", type=Path, default=Path(__file__).resolve().parents[2] / "web" / "ref-pl.json")
    a = ap.parse_args(argv)
    if a.cmd == "ref":
        ref(a.path, a.pg)
    elif a.cmd == "restore":
        restore(a.path, a.pg, a.work)
    elif a.cmd == "state-dump":
        state_dump(a.path, a.pg)
    elif a.cmd == "state-restore":
        state_restore(a.path, a.pg)
    elif a.cmd == "terrain":
        print(json.dumps({k: v for k, v in terrain(a.path).items() if k != "parts"}))
    elif a.cmd == "validate":
        errs = validate(a.data)
        for e in errs:
            print("BŁĄD:", e)
        if errs:
            sys.exit(1)
        print("OK")
    elif a.cmd == "pack":
        print(json.dumps(pack(a.data, a.out)))
    elif a.cmd == "objects-pack":
        print(json.dumps(objects_pack(a.data, a.out, a.repo, a.pointer)))
    elif a.cmd == "hydro-pack":
        print(json.dumps(hydro_pack(a.tiles, a.out, a.repo, a.pointer)))
    elif a.cmd == "ref-pack":
        print(json.dumps(ref_pack(a.src, a.out, a.repo, a.pointer)))
    elif a.cmd == "pointer":
        print(json.dumps(pointer(a.data, a.tar, a.url, a.out)))


if __name__ == "__main__":
    main()
