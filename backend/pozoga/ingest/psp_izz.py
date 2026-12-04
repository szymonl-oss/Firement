"""Interwencje PSP (dane.gov.pl, zbiór 3573 „Zestawienie zdarzeń” — KSRG, roczne CSV ~0,6–0,8 GB, cp1250, `;`).

Nie przechowujemy surowych meldunków: plik jest pobierany równolegle kawałkami (serwer dławi pojedyncze połączenie),
agregowany do liczby zdarzeń na **gminę TERYT (6 cyfr) × dobę × kategorię** i kasowany. Separator `;` lub `,` (zależnie od rocznika). Kategorie:
* `wind` — MZ silne wiatry, `flood` — MZ przybory wód, `snow` — MZ opady śniegu, `rain` — MZ opady deszczu,
* `forest_fire` — pożar lasu (dowolny z F_POZ_LAS_1..4), `fire` — wszystkie pożary (RODZAJ = P), `mz` — wszystkie MZ.
* skutki zimowe (etap W; słownik ustalony z rozkładów OBIEKT_KOD / PRZYCZYNA_KOD dla każdej flagi, zob. README):
  * `road` — MZ drogowe (F_MZ_RODZ_10; w 2025 r. 82% z obiektem 504 „Drogowe – samochody osobowe”, 80% z przyczyną
    „niezachowanie zasad bezpieczeństwa ruchu”),
  * `heating` — pożary z przyczyną 13–20 (wady i nieprawidłowa eksploatacja urządzeń ogrzewczych: elektrycznych, na paliwo
    stałe — w tym pożary sadzy w przewodach kominowych — ciekłe i gazowe),
  * `co` — MZ chemiczne (F_MZ_RODZ_5) w budynkach mieszkalnych (OBIEKT_KOD 2xx): w praktyce wyjazdy do czadu i ulatniającego
    się gazu (przyczyny: instalacje gazowe, urządzenia ogrzewcze); kategorii „tlenek węgla” w meldunku nie ma,
  * `ice` — MZ na wodzie (F_MZ_RODZ_13, obiekty 811/812: zbiorniki, cieki, akweny) w miesiącach XI–III.
Data = DATA_ZAU (zauważenie). Fałszywe alarmy (RODZAJ AF) pomijamy.
Wynik: `psp_daily (teryt6, date, kind, n)` + kopia `data/psp/izz_{rok}.parquet`.
"""
from __future__ import annotations

import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd

from .. import db
from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)

URLS = {
    2016: "20250321/zestawienie_dane_IzZ_2016.csv", 2017: "20250321/zestawienie_dane_IzZ_2017.csv",
    2018: "20250321/zestawienie_dane_IzZ_2018.csv", 2019: "20250321/zestawienie_dane_IzZ_2019.csv",
    2020: "20250321/zestawienie_dane_IzZ_2020.csv", 2021: "20250321/zestawienie_dane_IzZ_2021.csv",
    2022: "20250321/zestawienie_dane_IzZ_2022.csv", 2023: "20240327/zestawienie_dane_IzZ_2023.csv",
    2024: "20250217/zestawienie_dane_IzZ_2024.csv", 2025: "20260223/zestawienie_dane_IzZ_2025.csv",
}
BASE = "https://api.dane.gov.pl/media/resources/"
OUT = DATA_DIR / "psp"
PARTS = 16
MZ = {1: "wind", 2: "flood", 3: "snow", 4: "rain"}
MZ_ROAD, MZ_CHEM, MZ_WATER = 10, 5, 13
HEATING_CAUSES = {str(c) for c in range(13, 21)}       # PRZYCZYNA_KOD pożarów: urządzenia ogrzewcze (13–20)
WINTER_MONTHS = {"11", "12", "01", "02", "03"}
KINDS = ["fire", "mz", "forest_fire", *MZ.values(), "road", "heating", "co", "ice"]
COLS = (["RODZAJ", "TERYT", "DATA_ZAU", "OBIEKT_KOD_1", "PRZYCZYNA_KOD"] + [f"F_POZ_LAS_{i}" for i in range(1, 5)]
        + [f"F_MZ_RODZ_{i}" for i in [*MZ, MZ_ROAD, MZ_CHEM, MZ_WATER]])

DDL = """
CREATE TABLE IF NOT EXISTS psp_daily (teryt6 text, date date, kind text, n int, PRIMARY KEY (teryt6, date, kind));
"""


def download(year: int) -> Path:
    url = BASE + URLS[year]
    OUT.mkdir(parents=True, exist_ok=True)
    dst = OUT / f"izz_{year}.csv"
    size = int(httpx.head(url, headers=HTTP_HEADERS, timeout=60).headers["content-length"])
    if dst.exists() and dst.stat().st_size == size:
        return dst
    step = size // PARTS + 1

    def part(i: int) -> Path:
        p = OUT / f"izz_{year}.part{i}"
        a, b = i * step, min(size, (i + 1) * step) - 1
        for _ in range(5):
            r = subprocess.run(["curl", "-sf", "--retry", "5", "-r", f"{a}-{b}", "-o", str(p), url])
            if r.returncode == 0 and p.stat().st_size == b - a + 1:
                return p
        raise RuntimeError(f"{year} część {i}: pobieranie nieudane")

    with ThreadPoolExecutor(PARTS) as ex:
        parts = list(ex.map(part, range(PARTS)))
    with open(dst, "wb") as f:
        for p in parts:
            f.write(p.read_bytes())
            p.unlink()
    return dst


def categorize(ch: pd.DataFrame) -> dict[str, pd.Series]:
    """Maski skutków zimowych dla kawałka meldunków (kolumny jak w COLS, wartości tekstowe)."""
    mz = ch.RODZAJ == "MZ"
    obj = ch.OBIEKT_KOD_1.fillna("").str.strip()
    cause = ch.PRZYCZYNA_KOD.fillna("").str.strip().str.replace(r"\.0$", "", regex=True)
    month = ch.DATA_ZAU.str[5:7]
    return {
        "road": mz & ch[f"F_MZ_RODZ_{MZ_ROAD}"].eq("Y"),
        "heating": (ch.RODZAJ == "P") & cause.isin(HEATING_CAUSES),
        "co": mz & ch[f"F_MZ_RODZ_{MZ_CHEM}"].eq("Y") & obj.str.startswith("2"),
        "ice": mz & ch[f"F_MZ_RODZ_{MZ_WATER}"].eq("Y") & month.isin(WINTER_MONTHS),
    }


def aggregate(path: Path) -> pd.DataFrame:
    out = []
    with open(path, "rb") as f:
        head = f.readline()
    sep = ";" if head.count(b";") > head.count(b",") else ","     # starsze roczniki: przecinek
    for ch in pd.read_csv(path, sep=sep, encoding="cp1250", usecols=COLS, dtype=str, chunksize=200_000,
                          on_bad_lines="skip"):
        ch = ch[ch.RODZAJ.isin(["P", "MZ"])]
        ch = ch.assign(teryt6=ch.TERYT.str.zfill(6).str[:6], date=ch.DATA_ZAU.str[:10])
        ch = ch[ch.date.str.match(r"\d{4}-\d{2}-\d{2}", na=False)]
        kinds = {"fire": ch.RODZAJ == "P", "mz": ch.RODZAJ == "MZ",
                 "forest_fire": (ch.RODZAJ == "P") & ch[[f"F_POZ_LAS_{i}" for i in range(1, 5)]].eq("Y").any(axis=1)}
        for i, k in MZ.items():
            kinds[k] = (ch.RODZAJ == "MZ") & ch[f"F_MZ_RODZ_{i}"].eq("Y")
        kinds.update(categorize(ch))
        for k, m in kinds.items():
            g = ch[m].groupby(["teryt6", "date"]).size().rename("n").reset_index()
            out.append(g.assign(kind=k))
    df = pd.concat(out).groupby(["teryt6", "date", "kind"], as_index=False).n.sum()
    return df


def run(years: list[int]) -> int:
    """Pobiera brakujące lata i ładuje wszystkie zagregowane lata naraz (meldunek z pliku roku R może dotyczyć
    zdarzenia z 31.12 roku R-1 — sumujemy po wszystkich plikach)."""
    db.execute(DDL)
    for y in years:
        pq = OUT / f"izz_{y}.parquet"
        if not pq.exists() or not {"road", "heating", "co"} <= set(pd.read_parquet(pq, columns=["kind"]).kind.unique()):
            src = download(y)
            log.info("PSP %s: pobrano %.0f MB, agreguję", y, src.stat().st_size / 1e6)
            aggregate(src).to_parquet(pq)
            src.unlink()
    df = pd.concat([pd.read_parquet(p) for p in sorted(OUT.glob("izz_*.parquet"))])
    df = df.groupby(["teryt6", "date", "kind"], as_index=False).n.sum()
    db.execute("TRUNCATE psp_daily")
    total = db.copy_df(df[["teryt6", "date", "kind", "n"]], "psp_daily")
    log.info("PSP: %s wierszy, %s–%s, zdarzeń MZ %s", total, df.date.min(), df.date.max(), int(df[df.kind == "mz"].n.sum()))
    db.log_job("psp_izz", total)
    return total


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    run([int(a) for a in sys.argv[1:]] or [2023, 2024, 2025])
