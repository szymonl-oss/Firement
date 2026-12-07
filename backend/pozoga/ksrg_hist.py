"""Historia interwencji KSRG per gmina (karta wyjazdowa: „co tu się zwykle dzieje”).

Źródło: meldunki KSRG (KG PSP, dane.gov.pl) zagregowane w `psp_daily (teryt6, date, kind, n)` przez `ingest/psp_izz.py`.
Wynik dla województwa: {"lata": [y0, y1], "zrodlo": …, "g": {teryt6: {"r": {rodzaj: średnio na rok}, "mP": [12], "mMZ": [12]}}}
— rodzaje: fire (pożary, P), mz (miejscowe zagrożenia), a w nich m.in. forest_fire, road, wind, flood, rain, snow, ice, heating, co
(kategorie z opisu meldunku, mogą się nakładać); mP / mMZ — suma z lat wg miesiąca.
"""
from __future__ import annotations

from . import db

KINDS = ("fire", "mz", "forest_fire", "road", "wind", "flood", "rain", "snow", "ice", "heating", "co")
SOURCE = "KG PSP — informacja o zdarzeniach (meldunki KSRG), dane.gov.pl"
Y0, Y1 = 2021, 2025


def by_woj(woj: str | None = None, y0: int = Y0, y1: int = Y1) -> dict[str, dict]:
    rows = db.query_rows("""SELECT teryt6, kind, EXTRACT(month FROM date)::int m, sum(n)::int n FROM psp_daily
                            WHERE date BETWEEN %s AND %s AND (%s::text IS NULL OR teryt6 LIKE %s || '%%') GROUP BY 1, 2, 3""",
                         (f"{y0}-01-01", f"{y1}-12-31", woj, woj or ""))
    yrs = y1 - y0 + 1
    out: dict[str, dict] = {}
    for r in rows:
        t = r["teryt6"]
        if not t or len(t) < 6 or not t[:2].isdigit():
            continue
        e = out.setdefault(t[:2], {}).setdefault(t, {"r": {}, "mP": [0] * 12, "mMZ": [0] * 12})
        e["r"][r["kind"]] = e["r"].get(r["kind"], 0) + r["n"]
        if r["kind"] == "fire":
            e["mP"][r["m"] - 1] += r["n"]
        elif r["kind"] == "mz":
            e["mMZ"][r["m"] - 1] += r["n"]
    res = {}
    for w, gm in out.items():
        for e in gm.values():
            e["r"] = {k: round(v / yrs, 1) for k, v in e["r"].items() if k in KINDS}
        res[w] = {"lata": [y0, y1], "zrodlo": SOURCE, "g": gm}
    return res
