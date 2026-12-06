"""Obiekty ważne dla PSP z rejestrów państwowych (otwarte dane, dane.gov.pl, CC BY 4.0) — uzupełnienie OSM i BDOT10k.

- **NID — rejestr zabytków nieruchomych** (Narodowy Instytut Dziedzictwa): nazwa, funkcja, materiał budowy (m.in.
  „drewniane”), datowanie, numer w rejestrze, adres. Bez współrzędnych → geokodowanie adresu usługą GUGiK UUG.
  Pomijamy pozycje, które nie są budynkami (parki, cmentarze, układy urbanistyczne, ogrodzenia, kapliczki).
  Drewniany kościół / kaplica / cerkiew → rodzaj „drewniany obiekt sakralny”, reszta → „zabytek”.
- **SIO / RSPO — wykaz szkół i placówek oświatowych** (MEN, stan bazy SIO na 30.09 roku szkolnego): typ placówki,
  adres, **liczba uczniów**. Bez współrzędnych → UUG. Szkoły → „szkoła”, przedszkola → „przedszkole”, ośrodki
  z zakwaterowaniem (SOSW, MOW, MOS) → „placówka opiekuńcza”, bursy i schroniska młodzieżowe → „hotel”.
  Placówki pod jednym adresem łączymy w jeden obiekt (suma uczniów, lista nazw).

Dokładność położenia jest jawna: do tabeli `infra` trafiają tylko obiekty zgeokodowane do **numeru adresowego**
(„adres”). Pozostałe (tylko ulica / miejscowość albo brak wyniku) są policzone w `registry_coverage` i pokazywane
w kompletności jako „nie na mapie — położenie przybliżone”, bo punkt w środku miejscowości wprowadzałby w błąd.

RPWDL (podmioty lecznicze) nie ma otwartego wydania danych do pobrania — szpitale i DPS zostają z OSM i BDOT10k.
"""
from __future__ import annotations

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import h3
import httpx
import pandas as pd

from .. import db
from ..config import DATA_DIR, H3_GRID, HTTP_HEADERS
from .seveso import TO_WGS, UUG

log = logging.getLogger(__name__)
RAW = DATA_DIR / "raw" / "rejestry"
CACHE = RAW / "geocode.json"
SRC = {
    "nid": {"url": "https://api.dane.gov.pl/resources/2730055,rejestr-zabytkow-nieruchomych-plik-csv/file",
            "file": "nid_zabytki_nieruchome.csv", "label": "NID (rejestr zabytków nieruchomych)",
            "stan": "NID, rejestr zabytków nieruchomych, dane.gov.pl, stan 30.09.2026"},
    "sio": {"url": "https://api.dane.gov.pl/resources/1254769,wykaz-szko-i-placowek-oswiatowych-wg-stanu-bazy-sio-na-30092025/file",
            "file": "sio_2025.xlsx", "label": "RSPO/SIO (wykaz szkół i placówek)",
            "stan": "MEN, wykaz szkół i placówek oświatowych, stan bazy SIO 30.09.2025"},
}
WOJ_NAME = {"02": "dolnośląskie", "04": "kujawsko-pomorskie", "06": "lubelskie", "08": "lubuskie", "10": "łódzkie",
            "12": "małopolskie", "14": "mazowieckie", "16": "opolskie", "18": "podkarpackie", "20": "podlaskie",
            "22": "pomorskie", "24": "śląskie", "26": "świętokrzyskie", "28": "warmińsko-mazurskie",
            "30": "wielkopolskie", "32": "zachodniopomorskie"}
NOT_BUILDING = re.compile(r"park|cmentarz|ogr[oó]d|aleja|zieleń|miasto|wieś|układ|otoczenie|krajobraz|mur/ogrodzenie|"
                          r"ogrodzenie|brama|grodzisko|kurhan|kapliczk|krzyż|figura|pomnik|nagrob|droga|staw|kanał|"
                          r"fortyfikac|wał|założenie|teren", re.I)
SACRAL = re.compile(r"kości|kaplic|cerkiew|dzwonnic|zbór|synagog|klasztor|kirche|molenn", re.I)
SIO_KIND = [
    (re.compile(r"przedszkol", re.I), "przedszkole"),
    (re.compile(r"Specjalny Ośrodek Szkolno|Młodzieżowy Ośrodek (Wychowawczy|Socjoterapii)|Schronisko dla nieletnich|"
                r"Ośrodek Rewalidacyjno", re.I), "placowka_opiekuncza"),
    (re.compile(r"^Bursa|schronisko młodzieżowe|Dom wczasów dziecięcych", re.I), "hotel"),
    (re.compile(r"Szkoła podstawowa|Liceum|Technikum|Branżowa szkoła|Szkoła specjalna|szkoła muzyczna|Szkoła muzyczna|"
                r"szkoła baletowa|Szkoła policealna|Policealna szkoła", re.I), "szkola"),
]


def _download(key: str) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    p = RAW / SRC[key]["file"]
    if not p.exists():
        r = httpx.get(SRC[key]["url"], headers=HTTP_HEADERS, timeout=300, follow_redirects=True)
        r.raise_for_status()
        p.write_bytes(r.content)
    return p


def _s(v) -> str:
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else re.sub(r"\s+", " ", str(v)).strip()


def read_nid(path: Path, woj: str | None) -> pd.DataFrame:
    df = pd.read_csv(path, sep=";", encoding="cp1250", dtype=str)
    if woj:
        df = df[df.WOJEWODZTWO == WOJ_NAME[woj]]
    # „nie budynek” rozstrzyga pole FUNKCJA (klasyfikacja NID); nazwa tylko gdy funkcji brak — w nazwach są wezwania
    # („kościół pw. Świętego Krzyża”), które fałszywie pasują do „krzyż”
    fn = df.FUNKCJA.fillna("")
    df = df[~fn.where(fn != "", df.NAZWA.fillna("")).str.contains(NOT_BUILDING)].copy()
    wood = df.MATERIAL_BUDOWY.fillna("").str.contains("drewn", case=False)
    sacral = df.FUNKCJA.fillna("").str.contains(SACRAL) | df.NAZWA.fillna("").str.contains(SACRAL)
    df["kind"] = ["drewniany_obiekt_sakralny" if w and s else "zabytek" for w, s in zip(wood, sacral)]
    df["rid"] = "nid:" + df.INSPIRE_ID
    df["woj"] = df.WOJEWODZTWO.map({v: k for k, v in WOJ_NAME.items()})
    pw = {}
    try:
        for r in db.query_rows("SELECT code, name FROM admin_unit WHERE level = 'pow'"):
            pw[(r["code"][:2], re.sub(r"^powiat\s+", "", r["name"]).lower())] = r["code"]
    except Exception:  # noqa: BLE001 — bez obszarów: tylko województwo
        pass
    df["teryt"] = [pw.get((w, _s(p).lower()), w or "") for w, p in zip(df.woj, df.POWIAT)]
    df["name"] = df.NAZWA.map(_s)
    df["city"], df["street"], df["num"], df["post"] = df.MIEJSCOWOSC.map(_s), df.ULICA.map(_s), df.NR_ADRESOWY.map(_s), ""
    df["attrs"] = [{"source": SRC["nid"]["label"], "pobrano": SRC["nid"]["stan"], "funkcja": _s(f), "material": _s(m),
                    "datowanie": _s(c), "rejestr": _s(w), "link": _s(lk), "drewniany": bool(d)}
                   for f, m, c, w, lk, d in zip(df.FUNKCJA, df.MATERIAL_BUDOWY, df.CHRONOLOGIA, df.WYKAZ_DOKUMENTOW, df.LINK, wood)]
    return df[["rid", "kind", "name", "city", "street", "num", "post", "attrs", "woj", "teryt"]]


def _sio_kind(t: str, cat: str) -> str | None:
    if cat == "Dorośli":
        return None
    return next((k for rx, k in SIO_KIND if rx.search(t or "")), None)


def read_sio(path: Path, woj: str | None) -> pd.DataFrame:
    df = pd.read_excel(path, dtype=str)
    if woj:
        df = df[df.idTerytWojewodztwo == woj]
    df = df[df["Rodzaj szkoły/placówki"] != "jednostka złożona"].copy()     # uczniowie są w szkołach składowych
    df["kind"] = [_sio_kind(t, c) for t, c in zip(df["Typ podmiotu"], df["Kategoria uczniów"].fillna(""))]
    df = df[df.kind.notna()].copy()
    df["street"] = df.Ulica.map(_s).str.replace(r"^(ul|al|pl|os)\.\s*", "", regex=True)
    df["city"], df["num"], df["post"] = df["Miejscowość"].map(_s), df["Numer domu"].map(_s), df["Kod pocztowy"].map(_s)
    df["pupils"] = pd.to_numeric(df.ucz_ogolem, errors="coerce")
    out = []
    df["teryt"] = df.idTerytGmina.fillna("").str[:6]      # TERYT gminy bez cyfry rodzaju (jak w UUG)
    for (woj_, teryt, kind, city, street, num, post), g in df.groupby(["idTerytWojewodztwo", "teryt", "kind", "city", "street", "num", "post"], dropna=False):
        names = sorted({_s(x).title() if _s(x).isupper() else _s(x) for x in g["Nazwa placówki"]})
        pupils = g.pupils.sum(min_count=1)
        out.append({"rid": f"sio:{kind}:{min(g.RSPO)}", "kind": kind, "name": names[0] if len(names) == 1 else f"{names[0]} (+{len(names) - 1})",
                    "city": city, "street": street, "num": num, "post": post, "woj": woj_, "teryt": teryt,
                    "attrs": {"source": SRC["sio"]["label"], "pobrano": SRC["sio"]["stan"], "rspo": sorted(g.RSPO.tolist()),
                              "placowki": names[:8], "uczniowie": None if pd.isna(pupils) else int(pupils),
                              "uwaga": "liczba uczniów wg SIO (zapisani, nie obecni w danej chwili)"}})
    return pd.DataFrame(out)


def _uug(client: httpx.Client, q: str) -> list[dict]:
    for _ in range(3):
        try:
            r = client.get(UUG, params={"request": "GetAddress", "address": q}, timeout=30)
            res = r.json().get("results") or {}
            return [res[k] for k in sorted(res, key=lambda x: int(x))]
        except Exception:  # noqa: BLE001 — chwilowy błąd usługi
            time.sleep(2)
    return []


def locate(client: httpx.Client, city: str, street: str, num: str, post: str, prefix: str = "") -> dict:
    """Adres → {lat, lon, acc}. acc: „adres” (trafiony numer), „ulica”, „miejscowość”, None (brak wyniku).
    `prefix` — początek kodu TERYT (powiat albo gmina): nazwy miejscowości się powtarzają (np. „Dąbrówka 36” jest
    w kilkunastu gminach), więc wynik spoza obszaru wpisu jest odrzucany, a nie „najbliższy pasujący”."""
    num = re.split(r"[/,\s]", num)[0] if num else ""
    qs = []
    if num:
        qs.append((f"{city}, {street} {num}" if street else f"{city} {num}", "adres"))
    if street:
        qs.append((f"{city}, {street}", "ulica"))
    qs.append((city, "miejscowość"))
    for q, acc in qs:
        for r in _uug(client, q):
            if not r.get("x") or not str(r.get("teryt") or "").startswith(prefix):
                continue
            # kod pocztowy sprawdzamy tylko bez TERYT gminy (kod poczty bywa inny niż kod miejscowości)
            if acc == "adres" and (not r.get("number") or r["number"].lower() != num.lower()
                                   or (len(prefix) < 6 and post and r.get("code") and r["code"] != post)):
                continue
            lon, lat = TO_WGS.transform(float(r["x"]), float(r["y"]))
            return {"lat": lat, "lon": lon, "acc": acc, "teryt": r.get("teryt")}
    return {"lat": None, "lon": None, "acc": None}


def geocode(df: pd.DataFrame, workers: int = 8, uug: bool = True) -> pd.DataFrame:
    """Najpierw lokalnie: punkty adresowe PRG (cała Polska, dopasowanie do numeru — ingest/prg_adresy). Adresy
    nieznalezione w PRG → usługa UUG GUGiK (z pamięcią podręczną), chyba że uug=False."""
    from . import prg_adresy
    RAW.mkdir(parents=True, exist_ok=True)
    df = df.copy()
    df["lat"], df["lon"], df["acc"], df["via"] = None, None, None, None
    try:
        m = prg_adresy.match(df)
        hit = m.prg & (df.num.fillna("") != "")
        if hit.any():
            lon, lat = TO_WGS.transform(m.x[hit].to_numpy(), m.y[hit].to_numpy())
            df.loc[hit, "lon"], df.loc[hit, "lat"] = lon, lat
            df.loc[hit, "acc"], df.loc[hit, "via"] = "adres", "PRG"
        log.info("geokodowanie PRG (lokalnie): %d/%d trafień do numeru", int(hit.sum()), len(df))
    except Exception as e:  # noqa: BLE001 — brak PRG: wszystko przez UUG
        log.warning("PRG niedostępny (%s) — geokodowanie przez UUG", e)
    rest = df[df.acc.isna()]
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    keys = {i: f"{c}|{s}|{n}|{p}|{t}" for i, c, s, n, p, t in zip(rest.index, rest.city, rest.street, rest.num, rest.post, rest.teryt)}
    todo = sorted(set(k for k in keys.values() if k not in cache)) if uug else []
    log.info("geokodowanie UUG: %d adresów (w pamięci %d)", len(todo), len(cache))
    if todo:
        with httpx.Client(headers=HTTP_HEADERS) as client:
            def one(k):
                return k, locate(client, *k.split("|"))
            with ThreadPoolExecutor(workers) as ex:
                for i, (k, v) in enumerate(ex.map(one, todo), 1):
                    cache[k] = v
                    if i % 500 == 0:
                        CACHE.write_text(json.dumps(cache, ensure_ascii=False))
                        log.info("  %d/%d", i, len(todo))
        CACHE.write_text(json.dumps(cache, ensure_ascii=False))
    for i, k in keys.items():
        v = cache.get(k)
        if v and v.get("acc"):
            df.at[i, "lat"], df.at[i, "lon"], df.at[i, "acc"], df.at[i, "via"] = v["lat"], v["lon"], v["acc"], "UUG"
    return df


COVERAGE_DDL = """CREATE TABLE IF NOT EXISTS registry_coverage (source text, woj text, pow text NOT NULL DEFAULT '', kind text,
  total int, on_map int, street_only int, town_only int, not_found int, stan text, loaded_at timestamptz,
  PRIMARY KEY (source, woj, pow, kind))"""


def _coverage_table() -> None:
    """Tabela pokrycia rejestrów per powiat (starsza wersja była per województwo — przeliczana od nowa)."""
    try:
        cols = {r["column_name"] for r in db.query_rows(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'registry_coverage'")}
    except Exception:  # noqa: BLE001
        cols = set()
    if cols and "pow" not in cols:
        db.execute("DROP TABLE registry_coverage")
    db.execute(COVERAGE_DDL)


def load(woj: str = "22", sources: tuple[str, ...] = ("nid", "sio")) -> dict:
    """woj = kod TERYT województwa albo „all” (cały kraj)."""
    from .infra import KINDS, _isok_classes
    w = None if woj == "all" else woj
    _coverage_table()
    out = {}
    for key in sources:
        df = (read_nid if key == "nid" else read_sio)(_download(key), w)
        df = geocode(df)
        ok = df[df.acc == "adres"].copy()
        cov = (df.assign(acc=df.acc.fillna("brak"), pow=df.teryt.fillna("").astype(str).str[:4], wj=df.woj.fillna(""))
               .groupby(["wj", "pow", "kind", "acc"]).size().unstack(fill_value=0))
        rows = [(key, wj, pw, k, int(r.sum()), int(r.get("adres", 0)), int(r.get("ulica", 0)), int(r.get("miejscowość", 0)),
                 int(r.get("brak", 0)), SRC[key]["stan"]) for (wj, pw, k), r in cov.iterrows()]
        if w:
            db.execute("DELETE FROM registry_coverage WHERE source = %s AND woj = %s", (key, w))
        else:
            db.execute("DELETE FROM registry_coverage WHERE source = %s", (key,))
        with db.conn() as c, c.cursor() as cur:
            cur.executemany("""INSERT INTO registry_coverage (source, woj, pow, kind, total, on_map, street_only, town_only,
                               not_found, stan, loaded_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now())""", rows)
        if not ok.empty:
            ok["id"] = ok.rid
            ok["sector"] = ok.kind.map(lambda k: KINDS[k][1])
            ok["crit"] = ok.kind.map(lambda k: KINDS[k][3])
            ok["attrs"] = [json.dumps({**a, "adres": (f"{c}, {s} {n}" if s else f"{c} {n}").strip(), "lokalizacja": f"adres ({via})",
                                       "dokladnosc": "punkt adresowy " + ("PRG (GUGiK)" if via == "PRG" else "z usługi UUG GUGiK"),
                                       "woj": wj}, ensure_ascii=False)
                           for a, c, s, n, wj, via in zip(ok["attrs"], ok.city, ok.street, ok.num, ok.woj, ok.via)]
            ok["osm"], ok["ref"] = None, None
            ok["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(ok.lat, ok.lon)]
            ok["isok"] = _isok_classes(ok.lat.to_numpy(), ok.lon.to_numpy())
            ok["wkt"] = [f"POINT({x:.6f} {y:.6f})" for x, y in zip(ok.lon, ok.lat)]
            if w:
                db.execute("DELETE FROM infra WHERE id LIKE %s AND attrs->>'woj' = %s", (key + ":%", w))
            else:
                db.execute("DELETE FROM infra WHERE id LIKE %s", (key + ":%",))
            cols = ["id", "osm", "kind", "sector", "name", "ref", "attrs", "crit", "lat", "lon", "h3", "isok"]
            db.upsert_df(ok[cols + ["wkt"]], "infra", key=["id"], columns=cols + ["wkt"],
                         geom_sql={"geom": "ST_GeomFromText(wkt, 4326)"})
            db.execute("""UPDATE infra i SET t_psp = r.m FROM (
                            SELECT sr.h3, min(sr.minutes) m FROM station_reach sr JOIN fire_station f ON f.id = sr.station_id
                            WHERE f.kind = 'PSP' GROUP BY sr.h3) r WHERE r.h3 = i.h3 AND i.id LIKE %s""", (key + ":%",))
        out[key] = {"wpisy": len(df), "na_mapie": len(ok), "dokladnosc": df.acc.fillna("brak").value_counts().to_dict(),
                    "przez": df.via.fillna("brak").value_counts().to_dict()}
        log.info("%s (%s): %s", key, woj, out[key])
        db.log_job(f"rejestr_{key}", len(ok))
    return out


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(load(sys.argv[1] if len(sys.argv) > 1 else "22"))
