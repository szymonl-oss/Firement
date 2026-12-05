"""Pogoda w punkcie zdarzenia — obserwacja przed prognozą, prognoza z mierzonym błędem.

Zasady (bez wartości „z powietrza”):
1. **Teraz (0–1 h)** = obserwacja z najbliższej stacji, która ma dane pole: wartość, stacja, źródło, odległość,
   wysokość, wiek pomiaru. Stacja dalej niż OBS_KM albo pomiar starszy niż OBS_AGE_MIN → pole „brak bliskiej
   obserwacji” (wartość z prognozy jest wtedy podana osobno i tak oznaczona).
2. **Prognoza (1–48 h)** = ICON-D2 (DWD) w obszarze modelu, ICON-EU poza nim; surowa wartość ZAWSZE obok
   skorygowanej. Korekta = średnie obciążenie z 7 dni na stacjach w okolicy (verify_point.bias); bez danych do
   korekty — bez korekty i z taką etykietą.
3. **Niepewność** = rozrzut prognozy zespołowej ECMWF ENS (p10–p90 dobowego porywu) i błąd z 30 dni
   (verify_point.skill). ICON poza zakresem p10–p90 zespołu → etykieta „prognoza niepewna”.
4. **Nieaktualne źródło** = bieg modelu starszy niż próg → etykieta „prognoza nieaktualna”, `usable_for_auto` = False.
Progi oznaczone „założenie” są konfigurowalne zmiennymi środowiskowymi.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import obs as OBS
from . import verify_point as V

log = logging.getLogger(__name__)
OBS_KM = float(os.environ.get("POZOGA_OBS_KM", "25"))             # założenie
OBS_AGE_MIN = int(os.environ.get("POZOGA_OBS_AGE_MIN", "30"))     # założenie (synop co godzinę → 70 min, niżej)
SYNOP_AGE_MIN = 70
WAW = ZoneInfo("Europe/Warsaw")
UNITS = {"gust": "km/h", "wind": "km/h", "wdir": "°", "temp": "°C", "rh": "%", "precip": "mm"}
NAMES = {"gust": "poryw", "wind": "wiatr", "wdir": "kierunek wiatru", "temp": "temperatura", "rh": "wilgotność", "precip": "opad"}


def _obs_now(lat: float, lon: float, now: datetime) -> tuple[dict, list[dict]]:
    """Najbliższa świeża obserwacja dla każdego pola + lista stacji (do „Na podstawie”)."""
    st = OBS.nearest(lat, lon, now, radius_km=max(OBS_KM * 2, 50), max_age_min=180, limit=10)
    out: dict[str, dict] = {}
    conv = {"gust": 3.6, "wind": 3.6}
    for f, srcf in (("gust", "gust"), ("wind", "wind"), ("wdir", "wdir"), ("temp", "temp"), ("rh", "rh"), ("precip", "precip10")):
        for s in st:
            v = s["values"].get(srcf)
            if not v:
                continue
            lim = SYNOP_AGE_MIN if s["source"] == "imgw_synop" else OBS_AGE_MIN
            ok = s["dist_km"] <= OBS_KM and v["age_min"] <= lim
            rec = {"value": round(v["value"] * conv.get(f, 1), 1), "unit": UNITS[f], "station": s["name"], "station_id": s["station"],
                   "source": s["source_label"], "dist_km": s["dist_km"], "alt_m": s["alt"], "ts": v["ts"], "age_min": v["age_min"],
                   "near": ok}
            if f == "precip":
                rec["unit"] = "mm/10 min"
            if ok:
                out[f] = rec
                break
            out.setdefault(f, {**rec, "label": "brak bliskiej obserwacji"})
    for f in ("gust", "wind", "wdir", "temp", "rh"):
        out.setdefault(f, {"value": None, "label": "brak obserwacji w promieniu " + f"{max(OBS_KM * 2, 50):.0f} km"})
    return out, st


def _ens_gust(lat: float, lon: float, days: list) -> dict:
    """p10/p50/p90 dobowego porywu [km/h] z ECMWF ENS w najbliższym węźle siatki 0,25° (doby czasu polskiego)."""
    from .. import db
    try:
        rows = db.query_rows("""WITH n AS (SELECT point_id FROM ens_grid ORDER BY (lat - %s)^2 + ((lon - %s) * 0.62)^2 LIMIT 1)
                                SELECT e.date, count(*) m, percentile_cont(0.1) WITHIN GROUP (ORDER BY gust_max) p10,
                                       percentile_cont(0.5) WITHIN GROUP (ORDER BY gust_max) p50,
                                       percentile_cont(0.9) WITHIN GROUP (ORDER BY gust_max) p90
                                FROM hazard_ensemble e JOIN n ON e.node_id = n.point_id WHERE e.date = ANY(%s)
                                GROUP BY e.date""", (lat, lon, days))
        meta = db.query_rows("SELECT model, run_at FROM hazard_ensemble_meta LIMIT 1")
    except Exception:  # noqa: BLE001
        return {}
    src = (meta[0]["model"] if meta else "ECMWF ENS")
    return {str(r["date"]): {"p10": round(r["p10"]), "p50": round(r["p50"]), "p90": round(r["p90"]), "members": r["m"], "source": src}
            for r in rows if r["m"] >= 10}


def point(lat: float, lon: float, now: datetime | None = None, hours: int = 48) -> dict:
    """Pełna informacja pogodowa dla punktu — patrz opis modułu. Zawsze zwraca słownik (z etykietami braków)."""
    from ..ingest import dwd_icon as I
    now = now or datetime.now(timezone.utc)
    labels: list[str] = []
    evidence: list[dict] = []
    now_obs, stations = _obs_now(lat, lon, now)
    for f, o in now_obs.items():
        if o.get("value") is not None:
            evidence.append({"source": o["source"], "id": f"{o['station']} ({o['station_id']})", "time": o["ts"],
                             "value": f"{NAMES[f]} {o['value']} {o['unit']}", "method": f"pomiar, {o['dist_km']} km od punktu"
                             + ("" if o.get("near") else " — poza progiem bliskości")})
    if not any(o.get("near") for o in now_obs.values()):
        labels.append("brak bliskiej obserwacji")

    fc = I.series(lat, lon)
    rows, model, usable = [], None, False
    if fc is None:
        labels.append("brak prognozy ICON (DWD) na serwerze")
    else:
        model = fc["model"]
        age = (now - datetime.fromisoformat(fc["run"])).total_seconds() / 3600
        stale = age > I.STALE_H.get(model, 9)
        usable = not stale
        if stale:
            labels.append(f"prognoza nieaktualna (bieg sprzed {age:.0f} h)")
        if model == "icon-eu":
            labels.append("model zgrubny ICON-EU 6,5 km (punkt poza obszarem ICON-D2)")
        corr_cache: dict[tuple, dict | None] = {}
        no_corr = set()
        for r in fc["rows"]:
            valid = datetime.fromisoformat(r["valid"])
            lead_now = (valid - now).total_seconds() / 3600
            if lead_now < -1 or lead_now > hours:
                continue
            out = {"valid": r["valid"], "in_h": round(lead_now, 1), "lead_h": r["lead_h"], "raw": {}, "value": {}, "precip_h": r["precip_h"]}
            for f, key in (("gust", "gust_kmh"), ("wind", "wind_kmh"), ("wdir", "wdir"), ("temp", "temp"), ("rh", "rh"), ("precip", "precip")):
                raw = r.get(key)
                out["raw"][f] = raw
                val = raw
                if raw is not None and f in V.CORR_FIELDS:
                    k = (f, V.bucket(r["lead_h"])[0])
                    if k not in corr_cache:
                        corr_cache[k] = V.bias(model, f, r["lead_h"], lat, lon)
                    b = corr_cache[k]
                    if b:
                        scale = 3.6 if f in ("gust", "wind") else 1
                        val = raw - b["bias"] * scale
                        val = max(0.0, val) if f != "temp" else val
                        val = min(100.0, val) if f == "rh" else val
                        val = round(val, 1 if f == "temp" else 0)
                    else:
                        no_corr.add(NAMES[f])
                out["value"][f] = val
            rows.append(out)
        if no_corr:
            labels.append("bez korekty błędu (za mało par prognoza–pomiar w okolicy): " + ", ".join(sorted(no_corr)))
        evidence.append({"source": fc["label"], "id": f"komórka {fc['cell_km']} km od punktu", "time": fc["run"],
                         "value": f"{len(rows)} kroków", "method": "prognoza numeryczna; korekta = średni błąd z 7 dni na stacjach ≤ "
                         f"{V.RADIUS_KM:.0f} km (gdy ≥ {V.MIN_PAIRS} par)"})

    # błąd z 30 dni i niepewność z zespołu
    skill = {}
    if model:
        for f in ("gust", "wind", "temp"):
            for lead in (3, 24):
                s = V.skill(model, f, lead, lat, lon)
                if s:
                    scale = 3.6 if f in ("gust", "wind") else 1
                    skill[f"{f}_{lead}"] = {"mae": round(s["mae"] * scale, 1), "unit": UNITS[f], "n": s["n"], "days": s["days"],
                                            "scope": s["scope"], "lead_h": lead}
        if not skill:
            labels.append("błąd prognozy jeszcze nie zmierzony (weryfikacja zbiera pary)")
    days = sorted({datetime.fromisoformat(r["valid"]).astimezone(WAW).date() for r in rows})
    ens = _ens_gust(lat, lon, days) if days else {}
    uncertain = []
    for d in days:
        e = ens.get(str(d))
        mx = [r["value"]["gust"] for r in rows if r["value"].get("gust") is not None
              and datetime.fromisoformat(r["valid"]).astimezone(WAW).date() == d]
        if e and mx and not (e["p10"] <= max(mx) <= e["p90"]):
            uncertain.append(f"{d:%d.%m}: ICON {max(mx):.0f} km/h poza zakresem 80% zespołu ECMWF {e['p10']}–{e['p90']} km/h")
    if uncertain:
        labels.append("prognoza niepewna — " + "; ".join(uncertain))
    if ens:
        evidence.append({"source": next(iter(ens.values()))["source"], "id": "najbliższy węzeł 0,25°", "time": None,
                         "value": "; ".join(f"{k}: poryw p10–p90 {v['p10']}–{v['p90']} km/h" for k, v in ens.items()),
                         "method": "rozrzut prognozy zespołowej (50 członków)"})
    return {"lat": lat, "lon": lon, "at": now.isoformat(), "now": now_obs,
            "stations": [{k: s[k] for k in ("source_label", "name", "station", "dist_km", "alt")} for s in stations[:5]],
            "forecast": {"model": model, "label": fc["label"] if fc else None, "run": fc["run"] if fc else None,
                         "cell_km": fc["cell_km"] if fc else None, "rows": rows},
            "skill": skill, "ens": ens, "labels": labels, "uncertain": bool(uncertain), "usable_for_auto": usable,
            "evidence": evidence}


def at(p: dict, minutes: float) -> dict | None:
    """Skorygowana prognoza na `minutes` od teraz (interpolacja liniowa, kierunek po krótszym łuku)."""
    rows = [r for r in p["forecast"]["rows"] if r["value"].get("wind") is not None and r["value"].get("wdir") is not None]
    if not rows:
        return None
    h = minutes / 60
    if h <= rows[0]["in_h"]:
        return dict(rows[0]["value"])
    for a, b in zip(rows, rows[1:]):
        if a["in_h"] <= h <= b["in_h"]:
            f = (h - a["in_h"]) / max(1e-6, b["in_h"] - a["in_h"])
            va, vb = a["value"], b["value"]
            d = (vb["wdir"] - va["wdir"] + 180) % 360 - 180
            out = {k: (va[k] + f * (vb[k] - va[k]) if va.get(k) is not None and vb.get(k) is not None else va.get(k))
                   for k in ("gust", "wind", "temp", "rh")}
            out["wdir"] = (va["wdir"] + f * d) % 360
            return out
    return dict(rows[-1]["value"])


def brief(p: dict) -> str:
    """Jedno zdanie dla dyżurnego/KDR: teraz (pomiar) → za 1 h i maks. poryw w 6 h (prognoza), z błędem."""
    n = p["now"]
    parts = []
    if n.get("wind", {}).get("near"):
        w, d = n["wind"], n.get("wdir", {})
        parts.append(f"teraz {w['value']:.0f} km/h" + (f" z {d['value']:.0f}°" if d.get("near") else "")
                     + f" ({w['station']}, {w['dist_km']} km, {w['age_min']} min temu)")
    else:
        parts.append("teraz: brak bliskiej obserwacji wiatru")
    a = at(p, 60)
    if a:
        parts.append(f"za 1 h {a['wind']:.0f} km/h z {a['wdir']:.0f}°")
    g6 = [r["value"]["gust"] for r in p["forecast"]["rows"] if 0 <= r["in_h"] <= 6 and r["value"].get("gust") is not None]
    if g6:
        mae = p["skill"].get("gust_3")
        parts.append(f"poryw do {max(g6):.0f} km/h w 6 h" + (f" (błąd ostatnich {mae['days']} dni ±{mae['mae']:.0f} km/h)" if mae else ""))
    s = "; ".join(parts)
    if p["forecast"]["label"]:
        s += f" — {p['forecast']['label']}"
    if p["labels"]:
        s += " · " + " · ".join(p["labels"])
    return s
