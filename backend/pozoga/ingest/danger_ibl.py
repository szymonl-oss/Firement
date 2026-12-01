"""Stopień zagrożenia pożarowego lasów (SZPL) — krajowy system prognozowania IBL,
publikowany w serwisie traxelektronik.pl (tabele per RDLP, strefy prognostyczne).

Skala 0–3 (brak / mały / średni / duży). Poza sezonem (X–III) zwykle „brak danych”.
"""
from __future__ import annotations

import logging
import re
from datetime import date

import httpx
import pandas as pd

from .. import db
from ..config import HTTP_HEADERS

log = logging.getLogger(__name__)

BASE = "https://www.traxelektronik.pl/pogoda/las/"


def _text(html: str) -> str:
    t = re.sub(r"<[^>]+>", "|", html)
    t = t.replace("&nbsp;", " ")
    return re.sub(r"[|\s]*\|[|\s]*", "|", t)


def parse_region(html: str) -> tuple[str, str | None, list[dict]]:
    text = _text(html)
    m = re.search(r"\|([^|]+) - Zagrożenie pożarowe\|", text)
    rdlp = m.group(1).strip() if m else "?"
    ts = re.search(r"pochodzą z\s*\|\s*(\d{4}-\d{2}-\d{2} \d{2}):\d{2}", text)
    zones = []
    for zm in re.finditer(r"\|\s*strefa ([0-9]+_[A-Z0-9]+)\s*\|\s*- SZPL:\s*\|\s*([^|]+?)\s*\|", text):
        val = zm.group(2).strip()
        deg = int(val) if val.isdigit() else None
        zones.append({"zone_id": zm.group(1), "zone_name": rdlp, "degree": deg})
    return rdlp, ts.group(1) if ts else None, zones


def update() -> int:
    with httpx.Client(timeout=30, headers=HTTP_HEADERS, follow_redirects=True) as client:
        main = client.get(BASE).content.decode("iso-8859-2", errors="replace")
        ids = sorted(set(re.findall(r"rejon\.php\?RejID=(\d+)", main)), key=int)
        rows = []
        for rid in ids:
            try:
                html = client.get(BASE + "rejon.php", params={"RejID": rid}).content.decode("iso-8859-2", errors="replace")
            except httpx.HTTPError as e:
                log.warning("IBL %s: %s", rid, e)
                continue
            rdlp, ts, zones = parse_region(html)
            d = ts[:10] if ts else date.today().isoformat()
            hour = int(ts[11:13]) if ts else 13
            for z in zones:
                rows.append({**z, "date": d, "hour": hour})
    df = pd.DataFrame(rows)
    if df.empty:
        return 0
    df = df.drop_duplicates(["date", "zone_id", "hour"])
    n = db.upsert_df(df, "forest_danger", key=["date", "zone_id", "hour"],
                     columns=["date", "zone_id", "zone_name", "hour", "degree"])
    log.info("SZPL: %d stref (%d z wartością)", len(df), df.degree.notna().sum())
    db.log_job("ibl_danger", n)
    return n


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    update()
