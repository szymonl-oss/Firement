"""BDOT10k (GUGiK, dane otwarte): budynki z funkcją i liczbą kondygnacji — drugie, urzędowe źródło obiektów PSP.

BDOT10k jest prowadzony przez marszałków województw na podstawie m.in. ewidencji gruntów i budynków (EGiB), więc
funkcja budynku i liczba kondygnacji pochodzą z rejestru, a nie z mapowania społecznościowego (OSM).

Pobieranie: paczka powiatu (`opendata.geoportal.gov.pl/bdot10k/schemat2021/<woj>/<teryt>_GML.zip`, 50–300 MB) —
czytamy z niej TYLKO warstwę budynków `OT_BUBD_A` (kilka MB skompresowane) zapytaniami HTTP Range po katalogu ZIP.
Warstwa zostaje w `DATA_DIR/raw/bdot/<teryt>_BUBD.xml.gz`.

Wybór (reguły jawne, `RULES` + `FLOORS` + `BIG_M2`):
- funkcja szczegółowa / przeważająca z listy → rodzaj z katalogu obiektów PSP (szpital, DPS, szkoła, hotel …);
- liczba kondygnacji ≥ 10 → „budynek ≥ 10 kondygnacji”, ≥ 19 → „budynek ≥ 19 kondygnacji” (BDOT10k nie podaje
  wysokości w metrach — klasy wysokości wg warunków technicznych wymagają pomiaru, tu tylko kondygnacje);
- centrum handlowe / dom towarowy tylko od MALL_M2 powierzchni zabudowy (założenie; BDOT obejmuje też małe sklepy);
- magazyn / budynek produkcyjny o powierzchni zabudowy ≥ BIG_M2 (założenie, konfigurowalne) → „duży budynek
  magazynowy / produkcyjny”.
Tylko obiekty `kategoriaIstnienia = eksploatowany`. Obiekty trafiają do `infra` (id `bdot:<lokalnyId>`, attrs.source
= „BDOT10k”), więc działają dla nich ekspozycja, ISOK, dojazd PSP, wyszukiwarka i narzędzie AI.
"""
from __future__ import annotations

import gzip
import io
import json
import math
import logging
import os
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .. import db
from ..config import DATA_DIR, H3_GRID, HTTP_HEADERS

log = logging.getLogger(__name__)
URL = "https://opendata.geoportal.gov.pl/bdot10k/schemat2021/{woj}/{teryt}_GML.zip"
RAW = DATA_DIR / "raw" / "bdot"
BIG_M2 = float(os.environ.get("POZOGA_BDOT_BIG_M2", "2000"))   # założenie
# założenie: „dom towarowy lub handlowy” w BDOT10k obejmuje też małe sklepy — jako obiekt zgromadzeń liczymy od tej
# powierzchni zabudowy (kontrola na ortofoto 5.12.2026: sklep w zabudowie jednorodzinnej oznaczony jako dom handlowy)
MALL_M2 = float(os.environ.get("POZOGA_BDOT_MALL_M2", "2000"))
POWIATY = {  # TERYT powiatów (pierwsze 4 cyfry); 22 = pomorskie
    "22": ["2201", "2202", "2203", "2204", "2205", "2206", "2207", "2208", "2209", "2210", "2211", "2212", "2213", "2214",
           "2215", "2216", "2261", "2262", "2263", "2264"],
}
RULES: dict[str, str] = {
    "szpital": "szpital", "dom opieki społecznej": "dps", "dom pomocy społecznej": "dps", "hospicjum": "dps",
    "placówka opiekuńczo-wychowawcza": "placowka_opiekuncza", "dom dziecka": "placowka_opiekuncza",
    "żłobek": "przedszkole", "przedszkole": "przedszkole", "szkoła podstawowa": "szkola", "szkoła ponadpodstawowa": "szkola",
    "szkoła specjalna": "szkola", "szkoła wyższa": "uczelnia", "internat lub bursa szkolna": "hotel",
    "hotel": "hotel", "motel": "hotel", "pensjonat": "hotel", "dom wypoczynkowy": "hotel", "schronisko turystyczne": "hotel",
    "ośrodek szkoleniowo-wypoczynkowy": "hotel", "kościół": "obiekt_sakralny", "kaplica": "obiekt_sakralny",
    "cerkiew": "obiekt_sakralny", "klasztor": "obiekt_sakralny", "meczet": "obiekt_sakralny", "synagoga": "obiekt_sakralny",
    "inny budynek kultu religijnego": "obiekt_sakralny", "kino": "kino_teatr", "teatr": "kino_teatr", "filharmonia": "kino_teatr",
    "opera": "kino_teatr", "hala sportowa": "hala_stadion", "hala widowiskowo-sportowa": "hala_stadion",
    "centrum handlowe": "centrum_handlowe", "dom towarowy lub handlowy": "centrum_handlowe", "muzeum": "muzeum",
    "zakład karny lub poprawczy": "zaklad_karny", "zakład karny": "zaklad_karny", "areszt śledczy": "zaklad_karny",
    "dworzec autobusowy": "dworzec_autobusowy", "dworzec kolejowy": "stacja_kolejowa", "stacja paliw": "stacja_paliw",
    "elewator": "silos", "silos": "silos",
}
FLOORS = ((19, "budynek_wysokosciowy"), (10, "budynek_wysoki"))
BIG_FUNCS = {"magazyn", "produkcyjny", "zbiornik, silos lub budynek magazynowy", "budynek magazynowy"}


class _Range(io.RawIOBase):
    """Plik HTTP z odczytem po zakresach (Range) — zipfile czyta tylko katalog i wybraną warstwę."""

    def __init__(self, url: str, client: httpx.Client):
        self.url, self.c, self.p = url, client, 0
        r = client.head(url)
        r.raise_for_status()
        self.n = int(r.headers["content-length"])

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.p

    def seek(self, o, whence=0):
        self.p = o if whence == 0 else (self.p + o if whence == 1 else self.n + o)
        return self.p

    def readinto(self, b):
        if self.p >= self.n:
            return 0
        end = min(self.n, self.p + len(b)) - 1
        d = self.c.get(self.url, headers={"Range": f"bytes={self.p}-{end}"}).content
        b[:len(d)] = d
        self.p += len(d)
        return len(d)


LAYERS = {"BUBD": ("OT_BUBD_A",), "BUZT": ("OT_BUZT_A", "OT_BUZT_P", "OT_BUWT_A", "OT_BUWT_P"),
          # sieć wodna: rzeki i strumienie, kanały, wody powierzchniowe (jeziora, zbiorniki, stawy, szerokie rzeki)
          "HYDRO": ("OT_SWRS_L", "OT_SWKN_L", "OT_PTWP_A")}
_OPTIONAL = {"BUZT", "HYDRO"}


def download(teryt: str, client: httpx.Client, force: bool = False, parts: tuple[str, ...] = ("BUBD", "BUZT")) -> Path:
    """Pobiera z paczki powiatu wybrane warstwy (budynki `BUBD`; budowle przemysłowe i wysokie budowle techniczne
    `BUZT`) do `raw/bdot/<teryt>_<część>.xml.gz`. Paczka ZIP jest otwierana raz; czytane są tylko potrzebne pliki."""
    RAW.mkdir(parents=True, exist_ok=True)
    todo = [k for k in parts if force or not (RAW / f"{teryt}_{k}.xml.gz").exists()]
    if todo:
        z = zipfile.ZipFile(io.BufferedReader(_Range(URL.format(woj=teryt[:2], teryt=teryt), client), 1 << 20))
        for k in todo:
            out = RAW / f"{teryt}_{k}.xml.gz"
            tmp = out.with_suffix(".part")
            with gzip.open(tmp, "wb") as dst:
                for lay in LAYERS[k]:
                    name = next((i.filename for i in z.infolist() if i.filename.endswith(f"{lay}.xml")), None)
                    if name is None:
                        if k not in _OPTIONAL:
                            raise FileNotFoundError(f"{teryt}: brak warstwy {lay}")
                        continue
                    with z.open(name) as src:
                        while chunk := src.read(1 << 20):
                            dst.write(chunk)
            tmp.rename(out)
            log.info("BDOT10k %s: %s (%.1f MB)", teryt, k, out.stat().st_size / 1e6)
    return RAW / f"{teryt}_BUBD.xml.gz"


def powiaty(woj: str) -> list[str]:
    """TERYT powiatów województwa (4 cyfry) z `admin_unit` (PRG); zapas: lista wpisana dla pomorskiego."""
    try:
        rows = db.query_rows("SELECT substr(id, 5, 4) t FROM admin_unit WHERE level = 'pow' AND id LIKE %s ORDER BY 1",
                             (f"pow:{woj}%",))
        if rows:
            return [r["t"] for r in rows]
    except Exception as e:  # noqa: BLE001
        log.warning("powiaty z bazy: %s", e)
    return POWIATY.get(woj, [])


WOJ = ["02", "04", "06", "08", "10", "12", "14", "16", "18", "20", "22", "24", "26", "28", "30", "32"]
COVERAGE_DDL = """CREATE TABLE IF NOT EXISTS bdot_coverage (teryt text PRIMARY KEY, status text, objects int,
                  fetched date, error text, updated timestamptz DEFAULT now())"""


def fetch(wojs: list[str] | None = None, workers: int = 4, force: bool = False,
          parts: tuple[str, ...] = ("BUBD", "BUZT")) -> dict:
    """Pobiera warstwy wszystkich powiatów (wznawialne: pobrane pliki są pomijane). Błąd powiatu → bdot_coverage."""
    from concurrent.futures import ThreadPoolExecutor
    db.execute(COVERAGE_DDL)
    ter = [t for w in (wojs or WOJ) for t in powiaty(w)]

    def one(t):
        with httpx.Client(headers=HTTP_HEADERS, timeout=180, follow_redirects=True) as c:
            for attempt in range(3):
                try:
                    download(t, c, force=force, parts=parts)
                    return t, None
                except Exception as e:  # noqa: BLE001 — powiat niedostępny nie zatrzymuje reszty
                    err = f"{type(e).__name__}: {e}"[:300]
            return t, err

    bad = {}
    with ThreadPoolExecutor(workers) as ex:
        for t, err in ex.map(one, ter):
            if err:
                bad[t] = err
                log.warning("BDOT10k %s: %s", t, err)
                if "BUBD" not in parts:          # sieć wodna ma własny raport (ingest/hydro.py)
                    continue
                db.execute("""INSERT INTO bdot_coverage (teryt, status, error) VALUES (%s, 'blad_pobrania', %s)
                              ON CONFLICT (teryt) DO UPDATE SET status = 'blad_pobrania', error = EXCLUDED.error,
                              updated = now()""", (t, err))
    return {"powiaty": len(ter), "bledy": bad}


_FEAT = re.compile(r"<ot:OT_BUBD_A\b.*?</ot:OT_BUBD_A>", re.S)


def _tag(x: str, t: str) -> str | None:
    m = re.search(rf"<ot:{t}>([^<]*)</ot:{t}>", x)
    return m.group(1).strip() if m else None


def parse(path: Path) -> list[dict]:
    """Budynki spełniające reguły: [{id, kind, func, floors, area_m2, x, y (EPSG:2180), egib, name, version}]."""
    import numpy as np
    text = gzip.open(path, "rt", encoding="utf-8").read()
    out = []
    for m in _FEAT.finditer(text):
        x = m.group(0)
        if (_tag(x, "kategoriaIstnienia") or "") != "eksploatowany":
            continue
        funcs = [f for f in {_tag(x, "funkcjaSzczegolowaBudynku"), _tag(x, "przewazajacaFunkcjaBudynku")} if f]
        try:
            floors = int(_tag(x, "liczbaKondygnacji") or 0)
        except ValueError:
            floors = 0
        pos = re.search(r"<gml:posList>([^<]+)</gml:posList>", x)
        if not pos:
            continue
        c = np.array(pos.group(1).split(), dtype=float).reshape(-1, 2)
        area = 0.5 * abs(np.dot(c[:-1, 0], c[1:, 1]) - np.dot(c[1:, 0], c[:-1, 1]))
        kinds = {RULES[f] for f in funcs if f in RULES}
        for lim, k in FLOORS:
            if floors >= lim:
                kinds.add(k)
                break
        if area >= BIG_M2 and any(f in BIG_FUNCS for f in funcs):
            kinds.add("duzy_magazyn")
        if "centrum_handlowe" in kinds and area < MALL_M2:
            kinds.discard("centrum_handlowe")
        if not kinds:
            continue
        lid = _tag(x, "lokalnyId")
        for k in sorted(kinds):
            out.append({"id": f"bdot:{lid}:{k}", "kind": k, "func": ", ".join(sorted(funcs)), "floors": floors or None,
                        "area_m2": round(float(area)), "x": float(c[:-1, 0].mean()), "y": float(c[:-1, 1].mean()),
                        "egib": _tag(x, "identyfikatorEGiB"), "name": _tag(x, "nazwa"), "version": _tag(x, "wersja"),
                        "ring": c})
    return out


def kat_wysokosci(floors: int | None) -> str | None:
    """Grupa wysokości wg § 8 warunków technicznych (Dz.U. 2022 poz. 1225), kryterium liczby kondygnacji
    nadziemnych: N ≤ 4, SW 5–9, W 10–18, WW ≥ 19 (WW formalnie: > 55 m). BDOT10k nie podaje wysokości w metrach,
    a kryterium kondygnacji w § 8 dotyczy budynków mieszkalnych — dla pozostałych to przybliżenie."""
    if not floors:
        return None
    return "N" if floors <= 4 else "SW" if floors <= 9 else "W" if floors <= 18 else "WW"


KAT_WYS_OPIS = "z liczby kondygnacji (§ 8 WT; bez pomiaru wysokości — dla budynków niemieszkalnych przybliżenie)"
# budowle przemysłowe (OT_BUZT) i wysokie budowle techniczne (OT_BUWT) → rodzaj z katalogu obiektów PSP.
# Zbiornik w BDOT10k nie ma rodzaju zawartości; „informacjaDodatkowa” bywa wypełniona (np. „Azot”). Rodzaj zbiornika
# nadajemy TYLKO, gdy ten opis wskazuje paliwo lub gaz palny — pozostałe zbiorniki nie trafiają na mapę (policzone).
RULES_BUZT: dict[str, str] = {"silos": "silos", "elewator": "silos", "wieża ciśnień": "wieza_cisnien",
                              "maszt lub wieża telekomunikacyjna": "maszt_telekom"}
TANK_CHEM = re.compile(r"chlor|kwas|amoniak|substancj|chemiczn|ług|formaldehyd|metanol|toksycz", re.I)
TANK_PPOZ = re.compile(r"przeciwpożarow|p\.?\s?poż|ppoż", re.I)
TANK_SILO = re.compile(r"silos|elewator|zbo[żz]|pasz|mąk", re.I)
TANK_GAS = re.compile(r"\bgaz|propan|butan|lpg|metan|cng|lng|biogaz", re.I)
TANK_FUEL = re.compile(r"paliw|benzyn|olej|ropa|ropy|diesel|napędow|mazut|asfalt", re.I)
_BUZT = re.compile(r"<ot:(OT_BU(?:ZT|WT)_[AP])\b.*?</ot:\1>", re.S)


def _xy(x: str, with_ring: bool = False):
    """Środek (x, y) w EPSG:2180; z with_ring także pierścień zewnętrzny obrysu (None dla punktu)."""
    import numpy as np
    pos = re.search(r"<gml:posList>([^<]+)</gml:posList>", x) or re.search(r"<gml:pos>([^<]+)</gml:pos>", x)
    if not pos:
        return None
    c = np.array(pos.group(1).split(), dtype=float).reshape(-1, 2)
    ring = c if len(c) >= 4 else None
    if len(c) > 1:
        c = c[:-1]
    xy = (float(c[:, 0].mean()), float(c[:, 1].mean()))
    return (xy, ring) if with_ring else xy


def parse_buzt(path: Path, skipped: dict | None = None) -> list[dict]:
    """Budowle (zbiorniki paliw / gazu, silosy, maszty telekomunikacyjne) z warstw OT_BUZT_* i OT_BUWT_*."""
    text = gzip.open(path, "rt", encoding="utf-8").read()
    out = []
    for m in _BUZT.finditer(text):
        x = m.group(0)
        if (_tag(x, "kategoriaIstnienia") or "") != "eksploatowany":
            continue
        rodzaj = (_tag(x, "rodzaj") or "").lower()
        info = _tag(x, "informacjaDodatkowa") or ""
        kind = RULES_BUZT.get(rodzaj)
        if rodzaj == "zbiornik":
            kind = ("zbiornik_ppoz" if TANK_PPOZ.search(info) else "zbiornik_chemiczny" if TANK_CHEM.search(info)
                    else "zbiornik_gazu" if TANK_GAS.search(info) else "zbiornik_paliw" if TANK_FUEL.search(info)
                    else "silos" if TANK_SILO.search(info) else None)
        if kind is None:
            if skipped is not None:
                skipped[rodzaj] = skipped.get(rodzaj, 0) + 1
            continue
        got = _xy(x, with_ring=True)
        if not got:
            continue
        xy, ring = got
        h = _tag(x, "wysokosc")
        out.append({"id": f"bdot:{_tag(x, 'lokalnyId')}:{kind}", "kind": kind, "func": rodzaj + (f" ({info})" if info else ""),
                    "floors": None, "area_m2": None, "x": xy[0], "y": xy[1], "egib": None, "name": _tag(x, "nazwa"),
                    "version": _tag(x, "wersja"), "height_m": float(h) if h and h.replace(".", "", 1).isdigit() else None,
                    "layer": m.group(1), "ring": ring if m.group(1).endswith("_A") else None})
    return out


SHAPE_DDL = ("CREATE TABLE IF NOT EXISTS bdot_shape (id text PRIMARY KEY, woj text, geom geometry(Geometry, 4326))",
             "CREATE INDEX IF NOT EXISTS bdot_shape_woj ON bdot_shape (woj)")


def _ring_wkt(ring, tr) -> str | None:
    if ring is None or not hasattr(ring, "shape") or len(ring) < 4:
        return None
    lon, lat = tr.transform(ring[:, 0], ring[:, 1])
    pts = ",".join(f"{a:.6f} {b:.6f}" for a, b in zip(lon, lat))
    return f"POLYGON(({pts}))"


def _save_shapes(df, woj: str, tr) -> None:
    """Obrysy budynków i budowli powierzchniowych (pierścień zewnętrzny z BDOT10k) — do rysowania obiektów PSP."""
    for q in SHAPE_DDL:
        db.execute(q)
    db.execute("DELETE FROM bdot_shape WHERE woj = %s", (woj,))
    if "ring" not in df:
        return
    rows = [(i, woj, w) for i, w in ((i, _ring_wkt(r, tr)) for i, r in zip(df["id"], df["ring"])) if w]
    with db.conn() as c, c.cursor() as cur:
        cur.executemany("""INSERT INTO bdot_shape VALUES (%s, %s, ST_MakeValid(ST_GeomFromText(%s, 4326)))
                           ON CONFLICT (id) DO NOTHING""", rows)
    db.execute("""UPDATE bdot_shape SET geom = ST_CollectionExtract(geom, 3) WHERE woj = %s
                  AND GeometryType(geom) = 'GEOMETRYCOLLECTION'""", (woj,))
    db.execute("""DELETE FROM bdot_shape WHERE woj = %s AND GeometryType(geom) NOT IN ('POLYGON', 'MULTIPOLYGON')""", (woj,))


def load(woj: str = "22", download_missing: bool = True) -> dict:
    """Wczytuje BDOT10k dla województwa do `infra` (zastępuje poprzednie obiekty BDOT10k tego województwa).
    `woj="all"` — kolejno wszystkie województwa (pobieranie wznawialne; najpierw zwykle `fetch`)."""
    if woj == "all":
        res = {w: load(w, download_missing) for w in WOJ}
        return {"objects": sum(r.get("objects", 0) for r in res.values()), "by_woj": {w: r.get("objects", 0) for w, r in res.items()}}
    import h3
    import pandas as pd
    from pyproj import Transformer

    from .infra import KINDS, _isok_classes
    tr = Transformer.from_crs(2180, 4326, always_xy=True)
    rows, cov, skipped = [], {}, {}
    db.execute(COVERAGE_DDL)
    with httpx.Client(headers=HTTP_HEADERS, timeout=180, follow_redirects=True) as c:
        for t in powiaty(woj):
            p = RAW / f"{t}_BUBD.xml.gz"
            try:
                if download_missing:
                    download(t, c)
                if not p.exists():
                    cov[t] = ("brak_pliku", 0, None, None)
                    continue
            except Exception as e:  # noqa: BLE001 — jeden powiat niedostępny nie zatrzymuje reszty
                log.warning("BDOT10k %s: %s", t, e)
                cov[t] = ("blad_pobrania", 0, None, f"{type(e).__name__}: {e}"[:300])
                continue
            fetched = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).date().isoformat()
            got = parse(p)
            pz = RAW / f"{t}_BUZT.xml.gz"
            if pz.exists():
                got += parse_buzt(pz, skipped)
            for r in got:
                r["teryt"], r["fetched"] = t, fetched
                rows.append(r)
            cov[t] = ("ok" if pz.exists() else "ok_bez_budowli", len(got), fetched, None)
    with db.conn() as cn, cn.cursor() as cur:
        cur.executemany("""INSERT INTO bdot_coverage (teryt, status, objects, fetched, error) VALUES (%s,%s,%s,%s,%s)
                           ON CONFLICT (teryt) DO UPDATE SET status = EXCLUDED.status, objects = EXCLUDED.objects,
                           fetched = EXCLUDED.fetched, error = EXCLUDED.error, updated = now()""",
                        [(t, *v) for t, v in cov.items()])
    if skipped:
        log.info("BDOT10k woj. %s: budowle pominięte (bez rodzaju z katalogu): %s", woj,
                 dict(sorted(skipped.items(), key=lambda kv: -kv[1])[:12]))
    if not rows:
        return {"objects": 0}
    df = pd.DataFrame(rows)
    for col in ("height_m", "layer"):
        if col not in df:
            df[col] = None
    df["lon"], df["lat"] = tr.transform(df.x.to_numpy(), df.y.to_numpy())
    df["sector"] = df.kind.map(lambda k: KINDS[k][1])
    df["crit"] = df.kind.map(lambda k: KINDS[k][3])
    df["osm"] = None
    df["ref"] = df.egib.where(df.egib.notna(), None)
    def _nn(v, cast=float):        # NaN (brak w rejestrze) → null, nie liczba
        return None if v is None or (isinstance(v, float) and math.isnan(v)) else cast(v)

    df["attrs"] = [json.dumps({"source": "BDOT10k", "funkcja": r.func, "kondygnacje": _nn(r.floors, int),
                               "pow_zabudowy_m2": _nn(r.area_m2, lambda x: round(float(x))),
                               "egib": _nn(r.egib, str), "teryt_powiat": r.teryt, "wersja": _nn(r.version, str), "pobrano": r.fetched,
                               "kat_wysokosci": kat_wysokosci(_nn(r.floors, int)),
                               "kat_wysokosci_opis": KAT_WYS_OPIS if _nn(r.floors, int) else None,
                               "wysokosc_m": _nn(r.height_m), "warstwa": _nn(r.layer, str) or "OT_BUBD_A",
                               "dokladnosc": "obrys budynku z EGiB (środek obrysu)" if _nn(r.layer, str) is None
                               else "budowla z BDOT10k (punkt lub środek obrysu)"}, ensure_ascii=False) for r in df.itertuples()]
    df["h3"] = [h3.latlng_to_cell(a, b, H3_GRID) for a, b in zip(df.lat, df.lon)]
    df["isok"] = _isok_classes(df.lat.to_numpy(), df.lon.to_numpy())
    df["wkt"] = [f"POINT({a:.6f} {b:.6f})" for a, b in zip(df.lon, df.lat)]
    df["area_km2"] = df.area_m2 / 1e6
    cols = ["id", "osm", "kind", "sector", "name", "ref", "attrs", "crit", "lat", "lon", "h3", "area_km2", "isok"]
    db.execute("DELETE FROM infra WHERE id LIKE 'bdot:%%' AND attrs->>'teryt_powiat' LIKE %s", (woj + "%",))
    db.upsert_df(df[cols + ["wkt"]], "infra", key=["id"], columns=cols + ["wkt"], geom_sql={"geom": "ST_GeomFromText(wkt, 4326)"})
    db.execute("""UPDATE infra i SET t_psp = r.m FROM (
                    SELECT sr.h3, min(sr.minutes) m FROM station_reach sr JOIN fire_station f ON f.id = sr.station_id
                    WHERE f.kind = 'PSP' GROUP BY sr.h3) r WHERE r.h3 = i.h3 AND i.id LIKE 'bdot:%%'""")
    _save_shapes(df, woj, tr)
    out = df.kind.value_counts().to_dict()
    log.info("BDOT10k woj. %s: %d obiektów %s", woj, len(df), out)
    return {"objects": len(df), "by_kind": out}


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    arg = sys.argv[1] if len(sys.argv) > 1 else "22"
    if arg == "fetch":
        print(fetch(sys.argv[2:] or None))
    elif arg == "fetch-hydro":
        print(fetch(sys.argv[2:] or None, parts=("HYDRO",)))
    else:
        print(load(arg))
