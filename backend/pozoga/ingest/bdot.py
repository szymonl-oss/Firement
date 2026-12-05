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


def download(teryt: str, client: httpx.Client, force: bool = False) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"{teryt}_BUBD.xml.gz"
    if out.exists() and not force:
        return out
    z = zipfile.ZipFile(io.BufferedReader(_Range(URL.format(woj=teryt[:2], teryt=teryt), client), 1 << 20))
    name = next(i.filename for i in z.infolist() if i.filename.endswith("OT_BUBD_A.xml"))
    with z.open(name) as src, gzip.open(out, "wb") as dst:
        while chunk := src.read(1 << 20):
            dst.write(chunk)
    log.info("BDOT10k %s: %s (%.1f MB)", teryt, name.rsplit("/", 1)[-1], out.stat().st_size / 1e6)
    return out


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
                        "egib": _tag(x, "identyfikatorEGiB"), "name": _tag(x, "nazwa"), "version": _tag(x, "wersja")})
    return out


def load(woj: str = "22", download_missing: bool = True) -> dict:
    """Wczytuje BDOT10k dla województwa do `infra` (zastępuje poprzednie obiekty BDOT10k tego województwa)."""
    import h3
    import pandas as pd
    from pyproj import Transformer

    from .infra import KINDS, _isok_classes
    tr = Transformer.from_crs(2180, 4326, always_xy=True)
    rows = []
    with httpx.Client(headers=HTTP_HEADERS, timeout=120, follow_redirects=True) as c:
        for t in POWIATY[woj]:
            p = RAW / f"{t}_BUBD.xml.gz"
            if not p.exists():
                if not download_missing:
                    continue
                try:
                    p = download(t, c)
                except Exception as e:  # noqa: BLE001 — jeden powiat niedostępny nie zatrzymuje reszty
                    log.warning("BDOT10k %s: %s", t, e)
                    continue
            fetched = datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).date().isoformat()
            for r in parse(p):
                r["teryt"], r["fetched"] = t, fetched
                rows.append(r)
    if not rows:
        return {"objects": 0}
    df = pd.DataFrame(rows)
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
                               "dokladnosc": "obrys budynku z EGiB (środek obrysu)"}, ensure_ascii=False) for r in df.itertuples()]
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
    out = df.kind.value_counts().to_dict()
    log.info("BDOT10k woj. %s: %d obiektów %s", woj, len(df), out)
    return {"objects": len(df), "by_kind": out}


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(load(sys.argv[1] if len(sys.argv) > 1 else "22"))
