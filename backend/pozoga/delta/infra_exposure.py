"""Infrastruktura krytyczna w strefach zagrożeń Delta → rekomendacja „ochrona infrastruktury”.

Dla każdego zagrożenia liczą się tylko obiekty, na które ono realnie działa (np. wichura: linie i stacje WN,
maszty, szpitale bez zasilania; powódź: wszystko, ale tylko w strefie zalewowej ISOK Q 1%). Rekomendacja powstaje
dla komendy powiatowej PSP, gdy w komórkach z poziomem ≥ wysokie leży ≥ 1 obiekt o krytyczności 3,
≥ 3 obiekty o krytyczności 2 albo ≥ 10 km istotnych linii (drogi, kolej, linie WN, rurociągi, wały).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import h3
import pandas as pd

from .. import db

LEVEL = 3
ALL = None
RELEVANT_POINTS: dict[str, set[str] | None] = {
    "flood": ALL,
    "wind": {"elektrownia", "stacja_wn", "maszt_telekom", "wezel_telekom", "szpital", "dps", "lotnisko", "port", "seveso_zdr", "seveso_zzr"},
    "cold": {"elektrownia", "stacja_wn", "stacja_gazowa", "suw", "przepompownia", "szpital", "dps"},
    "heat": {"elektrownia", "stacja_wn", "suw", "szpital", "dps", "seveso_zdr", "seveso_zzr"},
    "wildfire": {"elektrownia", "stacja_wn", "stacja_gazowa", "baza_paliw", "szpital", "dps", "maszt_telekom", "seveso_zdr", "seveso_zzr"},
}
RELEVANT_LINES: dict[str, set[str]] = {
    "flood": {"wal", "autostrada", "droga_ekspresowa", "droga_krajowa", "linia_kolejowa", "gazociag", "ropociag"},
    "wind": {"linia_wn", "linia_kolejowa", "autostrada", "droga_ekspresowa", "droga_krajowa"},
    "cold": {"linia_wn", "linia_kolejowa", "autostrada", "droga_ekspresowa"},
    "heat": {"linia_wn"},
    "wildfire": {"linia_wn", "gazociag", "ropociag", "linia_kolejowa"},
}
ACTIONS = {
    "energetyka": "Uzgodnij z PSE / OSD gotowość ekip i priorytety zasilania obiektów krytycznych",
    "paliwa i gaz": "Powiadom operatora gazociągu / bazy paliw: strefy wyłączeń, drogi dojazdu, łączność",
    "woda": "Wod-kan: zasilanie awaryjne SUW i przepompowni, zabezpieczenie oczyszczalni",
    "wal": "Dozór wałów (przesiąki, przelania) z Wodami Polskimi i gminą; worki i sprzęt przy odcinkach krytycznych",
    "drogi": "Z GDDKiA / zarządcą drogi: objazdy, monitoring mostów i przepustów",
    "kolej": "Powiadom PKP PLK (centrum zarządzania): zagrożone odcinki i mosty kolejowe",
    "lotniska i porty": "Powiadom zarządzającego lotniskiem / portem",
    "ratownictwo i zdrowie": "Szpitale: potwierdź zasilanie awaryjne i gotowość do ewakuacji (wojewódzki koordynator RM)",
    "obiekty wrażliwe": "DPS w strefie: lista mieszkańców do ewakuacji, transport dla osób leżących",
    "zakłady Seveso": "Zakład ZDR/ZZR w strefie: powiadom prowadzącego, sprawdź plan operacyjno-ratowniczy i zabezpieczenie substancji niebezpiecznych (Natech)",
    "łączność": "Operatorzy telekomunikacyjni: zasilanie awaryjne masztów i węzłów",
}


def _plural(n: int, label: str) -> str:
    return f"{n} × {label.lower()}"


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(punkty o krytyczności ≥ 2, km linii w komórkach)."""
    from ..ingest.infra import KINDS
    line_kinds = [k for k, v in KINDS.items() if v[2] == "line"]
    try:
        pts = db.query_df("""SELECT id, kind, sector, name, crit, lat, lon, h3, isok FROM infra
                             WHERE crit >= 2 AND kind <> ALL(%s)""", (line_kinds,))
        try:    # obrysy: obiekt w każdej pokrytej komórce (duplikaty usuwane po zawężeniu do komórek strefy)
            ac = db.query_df("SELECT id, h3 FROM infra_area_cell")
        except Exception:  # noqa: BLE001 — baza sprzed obrysów
            ac = pd.DataFrame()
        if len(ac):
            extra = pts.drop(columns="h3").merge(ac, on="id")
            pts = pd.concat([pts, extra[pts.columns]]).drop_duplicates(["id", "h3"])
        lines = db.query_df("""SELECT c.h3, i.kind, i.sector, sum(c.km) km, sum(c.km_q1) km_q1 FROM infra_line_cell c
                               JOIN infra i USING (id) GROUP BY 1, 2, 3""")
    except Exception:  # noqa: BLE001 — brak tabel infra (przed `make infra`)
        return pd.DataFrame(), pd.DataFrame()
    return pts, lines


def recommendations(hz: pd.DataFrame, d0: date, names: dict, ex: pd.DataFrame,
                    data: tuple[pd.DataFrame, pd.DataFrame] | None = None) -> list[dict]:
    """hz: h3, day, hazard, level, reasons (+ kppsp_id, woj_id). ex: grid_cell po h3."""
    from ..ingest.infra import KINDS
    from .engine import HAZARDS, LEVELS
    pts, lines = data if data is not None else load()
    if pts.empty and lines.empty:
        return []
    hot = hz[hz.level >= LEVEL]
    if hot.empty:
        return []
    out = []
    for (area, hazard), g in hot.groupby(["kppsp_id", "hazard"]):
        if area is None or hazard not in RELEVANT_LINES:
            continue
        cells = set(g.h3)
        p = pts[pts.h3.isin(cells)] if len(pts) else pts
        rel = RELEVANT_POINTS[hazard]
        if rel is not None:
            p = p[p.kind.isin(rel)]
        if hazard == "flood":
            p = p[p.isok >= 2]                      # w strefie zalewowej Q 1% (lub Q 10%)
        p = p.drop_duplicates("id")
        ln = lines[lines.h3.isin(cells) & lines.kind.isin(RELEVANT_LINES[hazard])] if len(lines) else lines
        km = (ln.groupby("kind").km_q1.sum() if hazard == "flood" else ln.groupby("kind").km.sum()) if len(ln) else pd.Series(dtype=float)
        km = km[km >= 0.5].round(1)
        n3, n2, km_tot = int((p.crit >= 3).sum()), int((p.crit == 2).sum()), float(km.sum())
        if not (n3 >= 1 or n2 >= 3 or km_tot >= 10):
            continue
        mx = int(g.level.max())
        first = int(g[g.level == mx].day.min())
        counts = p.kind.value_counts()
        parts = [_plural(int(n), KINDS[k][0]) for k, n in counts.head(4).items()]
        parts += [f"{v:.0f} km: {KINDS[k][0].lower()}" for k, v in km.sort_values(ascending=False).head(2).items()]
        sectors = list(dict.fromkeys(list(p.sort_values("crit", ascending=False).sector) +
                                     ["wal" if k == "wal" else KINDS[k][1] for k in km.index]))
        top = p.sort_values(["crit", "isok"], ascending=False).head(25)
        if len(top):
            lat, lon = float(top.iloc[0].lat), float(top.iloc[0].lon)
        else:
            lat, lon = h3.cell_to_latlng(ln.sort_values("km").h3.iloc[-1])
        reasons = pd.Series([x for rs in g[g.level == mx].reasons for x in rs]).value_counts().head(3).index.tolist()
        # P(≥ umiarkowane) z silnika (udział członków ECMWF ENS ponad progiem albo model skutków liczony na ENS)
        # w komórkach z obiektami — to prawdopodobieństwo ZAGROŻENIA w miejscu obiektu, nie awarii obiektu
        pr = g[g.h3.isin(set(top.h3))].prob.dropna() if "prob" in g and len(top) else pd.Series(dtype=float)
        prob = {"p_zagrozenia_max": round(float(pr.max()), 2),
                "opis": "prawdopodobieństwo zagrożenia ≥ umiarkowane w komórkach z obiektami (prognoza zespołowa "
                        "ECMWF ENS lub model skutków na ENS); to nie jest prawdopodobieństwo awarii obiektu"} if len(pr) else None
        woj = ex.loc[sorted(cells)[0], "woj_id"] if sorted(cells)[0] in ex.index else None
        prio = mx * 10 - 1.5 + min(4.0, (3 * n3 + n2) / 3) + min(2.0, math.log10(1 + km_tot))
        out.append({
            "area_id": area, "area_name": names.get(area, area), "woj": names.get(woj), "woj_id": woj, "hazard": hazard,
            "hazard_name": HAZARDS.get(hazard, hazard), "level_name": LEVELS[mx],
            "level": mx, "day": first, "date": (d0 + timedelta(days=first)).isoformat(),
            "lat": round(lat, 4), "lon": round(lon, 4),
            "cells": sorted(set(top.h3) | set(ln.h3))[:200] or sorted(cells)[:200],
            "kind": "infrastruktura", "priority": round(prio, 1),
            "title": "Infrastruktura krytyczna w strefie: " + ", ".join(parts[:4]),
            "actions": [ACTIONS[s] for s in sectors if s in ACTIONS][:5],
            "reasons": reasons + (["obiekty w strefie zalewowej ISOK Q 1%"] if hazard == "flood" else []),
            "evidence": {"obiekty_krytyczność_3": n3, "obiekty_krytyczność_2": n2,
                         "obiekty": {KINDS[k][0]: int(n) for k, n in counts.items()},
                         **({"km_linii": {KINDS[k][0]: float(v) for k, v in km.items()}} if len(km) else {}),
                         **({"prawdopodobienstwo": prob} if prob else {})},
            "infra": [{"id": r.id, "kind": r.kind, "label": KINDS[r.kind][0], "name": r.name if isinstance(r.name, str) else None, "crit": int(r.crit),
                       "lat": round(float(r.lat), 5), "lon": round(float(r.lon), 5)} for r in top.itertuples()],
            "units": [],
        })
    return out
