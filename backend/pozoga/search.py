"""Poszukiwanie osób zaginionych: sektory wokół ostatniego miejsca, w którym widziano osobę (LKP), przydział i postęp.

* Generator dzieli obszar o promieniu podanym przez KDR na pierścienie (środek + ćwiartki N/E/S/W w kolejnych
  pierścieniach) albo na siatkę kwadratów. Sektor to element mapy taktycznej (`op_feature`, rodzaj `sektor_p`):
  widzą go wszyscy dyżurni, każda zmiana jest w osi czasu.
* Sektor ma stan (nieprzeszukany / w trakcie / przeszukany), przydział (zastęp, grupa z psami, dron — tekst) i
  procent przeszukania; postęp całości to średnia ważona powierzchnią.
* Promień i podział wybiera KDR — system nie przyjmuje modelu prawdopodobieństwa położenia osoby.
"""
from __future__ import annotations

import json
import math

from . import auth, db, live, tactical, team
from .hazmat import _off

STATUS = ("nieprzeszukany", "w trakcie", "przeszukany")
MODES = ("pierscienie", "siatka")
QUAD = (("N", 0), ("E", 90), ("S", 180), ("W", 270))
MAX_SECTORS = 64


def _ring(lat: float, lon: float, r0: float, r1: float, a0: float, a1: float, n: int = 12) -> dict:
    outer = [_off(lat, lon, r1, a0 + (a1 - a0) * i / n) for i in range(n + 1)]
    inner = [_off(lat, lon, r0, a1 - (a1 - a0) * i / n) for i in range(n + 1)] if r0 > 0 else [[round(lon, 6), round(lat, 6)]]
    pts = outer + inner
    return {"type": "Polygon", "coordinates": [pts + [pts[0]]]}


def sectors(lat: float, lon: float, radius_m: float, mode: str = "pierscienie", rings: int = 3, cell_m: float | None = None
            ) -> list[tuple[str, dict]]:
    """(etykieta, geometria) sektorów wokół punktu."""
    if mode not in MODES:
        raise ValueError(f"podział: {', '.join(MODES)}")
    if not 50 <= radius_m <= 20000:
        raise ValueError("promień 50–20000 m")
    out = []
    if mode == "pierscienie":
        if not 1 <= rings <= 4:
            raise ValueError("pierścienie: 1–4")
        step = radius_m / rings
        n = 48
        pts = [_off(lat, lon, step, 360 * i / n) for i in range(n)]
        out.append(("A", {"type": "Polygon", "coordinates": [pts + [pts[0]]]}))
        for k in range(1, rings):
            for q, b in QUAD:
                out.append((f"{'ABCD'[k]}-{q}", _ring(lat, lon, step * k, step * (k + 1), b - 45, b + 45)))
    else:
        cell = float(cell_m or radius_m / 2)
        n = math.ceil(2 * radius_m / cell)
        if n * n > MAX_SECTORS:
            raise ValueError(f"za dużo sektorów ({n * n}) — zwiększ bok kwadratu (≤ {MAX_SECTORS})")
        half = n * cell / 2
        for i in range(n):          # wiersze od północy (litery), kolumny od zachodu (cyfry)
            for j in range(n):
                y0, y1 = half - i * cell, half - (i + 1) * cell
                x0, x1 = -half + j * cell, -half + (j + 1) * cell
                corner = lambda x, y: _off(lat, lon, math.hypot(x, y), math.degrees(math.atan2(x, y)) % 360)  # noqa: E731
                ring = [corner(x0, y0), corner(x1, y0), corner(x1, y1), corner(x0, y1)]
                out.append((f"{chr(65 + i)}{j + 1}", {"type": "Polygon", "coordinates": [ring + [ring[0]]]}))
    return out


def _lkp(iid: int) -> tuple[float, float, str]:
    r = db.query_rows("""SELECT geom FROM op_feature WHERE incident_id = %s AND kind = 'lkp' AND removed_at IS NULL
                         ORDER BY id DESC LIMIT 1""", (iid,))
    if r:
        lon, lat = r[0]["geom"]["coordinates"]
        return float(lat), float(lon), "LKP"
    inc = live.get(iid)
    return inc["lat"], inc["lon"], "miejsce zdarzenia"


def generate(iid: int, user: dict | None, radius_m: float, mode: str = "pierscienie", rings: int = 3,
             cell_m: float | None = None, replace: bool = False) -> int:
    tactical.ensure()
    inc = live.get(iid)
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    lat, lon, src = _lkp(iid)
    secs = sectors(lat, lon, radius_m, mode, rings, cell_m)
    if replace:
        db.execute("""UPDATE op_feature SET removed_at = now(), removed_by = %s WHERE incident_id = %s AND kind = 'sektor_p'
                      AND removed_at IS NULL""", ((user or {}).get("id"), iid))
    for label, g in secs:
        db.execute("""INSERT INTO op_feature (incident_id, kind, label, geom, props, created_by)
                      VALUES (%s, 'sektor_p', %s, %s::jsonb, %s::jsonb, %s)""",
                   (iid, label, json.dumps(g), json.dumps({"status": STATUS[0], "team": None, "pct": 0}), (user or {}).get("id")))
    how = f"{rings} pierścienie" if mode == "pierscienie" else f"siatka {cell_m or radius_m / 2:g} m"
    txt = f"Poszukiwania: {len(secs)} sektorów ({how}, promień {radius_m:g} m od: {src})"
    live.add_log(iid, user, txt, "uwaga", {"search": {"n": len(secs), "mode": mode, "radius_m": radius_m}}, emit=False)
    team.emit("tactical", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("search_generate", "incident", str(iid), {"n": len(secs), "mode": mode, "radius_m": radius_m, "replace": replace},
               inc["area_id"], user=user)
    return len(secs)


def update(iid: int, fid: int, user: dict | None, status: str | None = None, team_: str | None = None,
           pct: float | None = None) -> dict:
    tactical.ensure()
    inc = live.get(iid)
    r = db.query_rows("""SELECT label, props FROM op_feature WHERE id = %s AND incident_id = %s AND kind = 'sektor_p'
                         AND removed_at IS NULL""", (fid, iid))
    if not r:
        raise LookupError(f"Nie ma sektora #{fid}")
    props = dict(r[0]["props"] or {})
    old = dict(props)
    if status is not None:
        if status not in STATUS:
            raise ValueError(f"stan: {', '.join(STATUS)}")
        props["status"] = status
        if status == "przeszukany":
            props["pct"] = 100
        elif status == "nieprzeszukany":
            props["pct"] = 0
    if team_ is not None:
        props["team"] = team_.strip()[:60] or None
    if pct is not None:
        if not 0 <= pct <= 100:
            raise ValueError("postęp 0–100%")
        props["pct"] = round(pct)
        props["status"] = "przeszukany" if pct >= 100 else "w trakcie" if pct > 0 else props.get("status", STATUS[0])
    db.execute("UPDATE op_feature SET props = %s::jsonb WHERE id = %s", (json.dumps(props, ensure_ascii=False), fid))
    bits = []
    if props.get("team") != old.get("team"):
        bits.append(f"przydział: {props['team'] or '—'}")
    if props.get("status") != old.get("status") or props.get("pct") != old.get("pct"):
        bits.append(f"{props['status']} ({props.get('pct', 0)}%)")
    if bits:
        txt = f"Sektor {r[0]['label']}: " + ", ".join(bits)
        live.add_log(iid, user, txt, "uwaga", {"sector": fid, "props": props}, emit=False)
        team.emit("tactical", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
        auth.audit("search_sector", "incident", str(iid), {"sector": fid, **props}, inc["area_id"], user=user)
    return props


def _area(geom: dict) -> float:
    pts = geom["coordinates"][0]
    lat0 = math.radians(pts[0][1])
    xy = [(p[0] * 111320 * math.cos(lat0), p[1] * 111320) for p in pts]
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(xy, xy[1:]))) / 2


def summary(feats: list[dict]) -> dict | None:
    secs = [f for f in feats if f["kind"] == "sektor_p"]
    if not secs:
        return None
    tot = sum(_area(f["geom"]) for f in secs) or 1
    done = sum(_area(f["geom"]) * (f.get("props") or {}).get("pct", 0) / 100 for f in secs)
    by = {s: sum(1 for f in secs if (f.get("props") or {}).get("status") == s) for s in STATUS}
    return {"n": len(secs), "by_status": by, "pct": round(100 * done / tot), "km2": round(tot / 1e6, 2),
            "unassigned": [f["label"] for f in secs if not (f.get("props") or {}).get("team")
                           and (f.get("props") or {}).get("status") != "przeszukany"]}
