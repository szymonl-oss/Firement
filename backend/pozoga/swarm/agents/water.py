"""Agent Woda: ile wody jest na miejscu, na jak długo wystarczy i skąd brać dalej.

* Woda na miejscu — zbiorniki zadysponowanych zastępów (na miejscu albo w drodze). Pojemność: z oznaczenia w nazwie
  pojazdu, jeśli jest (np. „GCBA 5/32” → 5 m³), w przeciwnym razie typowa wartość dla typu z rejestru sprzętu
  (`ops_equipment`: GCBA / GBA) — ZAŁOŻENIE, do ustawienia w komendzie (POZOGA_SWARM_WATER, JSON).
* Zużycie — liczba prądów gaśniczych z ewidencji zdarzenia (`psp.streams`), a bez niej 1 prąd na zastęp na miejscu
  (założenie) × wydajność prądu (założenie).
* Fakt `woda_min` — na ile minut wystarczy woda z cystern. Gdy mniej niż próg i nie ma wyznaczonego punktu wody:
  - `punkt_wody` — najbliższe punkty czerpania po drogach (hydranty, punkty czerpania, zbiorniki ppoż., jeziora),
    z czasem dojazdu i — gdy OSM to podaje — średnicą / wydajnością hydrantu;
  - `zaopatrzenie_wodne` — przetłaczanie (długość po drodze, odcinki węża, pompy pośrednie) albo dowóz cysternami
    (czas cyklu, potrzebna liczba cystern → fakt `potrzeby_woda` dla Optymalizatora sił).
OSM rzadko podaje wydajność hydrantów — wtedy „wydajność nieznana, sprawdź na miejscu”.
"""
from __future__ import annotations

import json
import math
import os
import re

from ... import db, live, tactical
from .. import blackboard as B
from ..agent import Agent, register

FIRE_KINDS = {"pozar_budynku", "pozar_lasu"}
ASSUME = {
    "tank_l": {"GCBA": 5000, "GBA": 2500},     # typowa pojemność zbiornika [l] — założenie
    "stream_lpm": 200,                         # wydajność prądu gaśniczego [l/min] — założenie
    "streams_per_unit": 1,                     # prądy na zastęp na miejscu, gdy brak w ewidencji — założenie
    "hose_m": 20,                              # długość odcinka węża [m]
    "relay_every_m": 400,                      # pompa pośrednia co [m] przy przetłaczaniu — założenie (zależy od terenu)
    "relay_max_m": 1500,                       # powyżej — dowóz cysternami zamiast przetłaczania — założenie
    "fill_min": 8,                             # napełnienie cysterny w punkcie czerpania [min] — założenie
    "alert_min": 20,                           # próg: woda z cystern na mniej niż [min]
    "search_km": 3.0,                          # promień szukania punktów wody [km]
}
try:
    ASSUME.update(json.loads(os.environ.get("POZOGA_SWARM_WATER", "{}")))
except ValueError:
    pass
NAME_TANK = re.compile(r"\b(GCBA|GBA)\s*(\d+(?:[.,]\d+)?)\s*/\s*\d+", re.I)


def _tank_l(unit_id: str, name: str | None) -> tuple[float, str]:
    """Pojemność zbiornika zastępu [l] i skąd jest (oznaczenie / założenie)."""
    m = NAME_TANK.search(name or "")
    if m:
        return float(m.group(2).replace(",", ".")) * 1000, f"z oznaczenia {m.group(0)}"
    eq = {r["type"] for r in db.query_rows("SELECT type FROM ops_equipment WHERE unit_id = %s AND count > 0", (unit_id,))}
    for t in ("GCBA", "GBA"):
        if t in eq:
            return float(ASSUME["tank_l"][t]), f"typowy {t} (założenie)"
    return 0.0, "bez zbiornika"


def budget(ctx) -> dict | None:
    """Woda na miejscu i zużycie. None — zdarzenie nie wymaga wody (inny rodzaj) albo brak zastępów."""
    if ctx.inc["kind"] not in FIRE_KINDS:
        return None
    units = [d for d in ctx.active if d["status"] in ("w drodze", "na miejscu")]
    if not units:
        return None
    tanks = []
    for d in units:
        lit, src = _tank_l(d["unit_id"], d.get("unit_name") or d.get("name"))
        if lit:
            tanks.append({"unit_id": d["unit_id"], "unit": d.get("unit_name") or d.get("name") or d["unit_id"],
                          "litres": lit, "source": src, "status": d["status"]})
    total = sum(t["litres"] for t in tanks)
    on = [d for d in units if d["status"] == "na miejscu"]
    streams = (ctx.inc.get("psp") or {}).get("streams")
    s_src = "z ewidencji zdarzenia"
    if not streams:
        streams = max(1, len(on)) * ASSUME["streams_per_unit"]
        s_src = f"założenie: {ASSUME['streams_per_unit']} prąd na zastęp na miejscu"
    use = float(streams) * ASSUME["stream_lpm"]
    minutes = total / use if use else math.inf
    return {"litres": round(total), "tanks": tanks, "streams": int(streams), "streams_source": s_src,
            "use_lpm": round(use), "minutes": round(minutes) if math.isfinite(minutes) else None,
            "text": f"woda w cysternach: {total / 1000:.1f} m³ na ok. {minutes:.0f} min ({int(streams)} "
                    f"{'prąd' if int(streams) == 1 else 'prądy' if int(streams) < 5 else 'prądów'} × {ASSUME['stream_lpm']} l/min)"}


def sources(ctx, limit: int = 3) -> list[dict]:
    """Najbliższe punkty wody po drogach: czas i długość dojazdu z miejsca zdarzenia."""
    from ...routing import route
    inc = ctx.inc
    pts = tactical.water(inc["lat"], inc["lon"], km=ASSUME["search_km"], limit=15)
    if not pts:
        return []
    r = route.router_for((inc["lon"], inc["lat"]), *[(p["lon"], p["lat"]) for p in pts[:15]])
    out = []
    for p in pts:
        rt = None
        if r is not None:
            try:
                rt = r.route((inc["lon"], inc["lat"]), (p["lon"], p["lat"]), "ciezki")
            except Exception:  # noqa: BLE001
                rt = None
        m = rt["properties"]["length_m"] if rt else p["m"] * 1.3
        s = rt["properties"]["time_s"] if rt else m / (30 / 3.6)
        x = {**p, "road_m": round(m), "drive_min": round(s / 60, 1), "routed": bool(rt),
             "geometry": rt["geometry"] if rt else {"type": "LineString", "coordinates": [[inc["lon"], inc["lat"]], [p["lon"], p["lat"]]]}}
        x["why"] = _why(x)
        out.append(x)
    # hydrant blisko (< 150 m po drodze) wygrywa; dalej — czas dojazdu, a zbiorniki „pewne” (ppoż., punkt czerpania) przed
    # hydrantami o nieznanej wydajności przy podobnym czasie
    def score(x):
        sure = x["kind"] in ("zbiornik ppoż.", "punkt czerpania", "jezioro", "zbiornik wodny") or x.get("flow_lpm")
        return x["drive_min"] * (1.0 if sure else 1.25)
    out.sort(key=score)
    return out[:limit]


def _why(x: dict) -> list[str]:
    w = [f"{x['kind']}" + (f" „{x['name']}”" if x.get("name") else ""), f"{x['road_m']} m po drodze (ok. {x['drive_min']:.0f} min)"]
    if x["kind"] == "hydrant":
        bits = [b for b in (x.get("hydrant_type"), f"DN{x['diameter']}" if x.get("diameter") else None,
                            f"{x['flow_lpm']} l/min" if x.get("flow_lpm") else None) if b]
        w.append(", ".join(bits) if bits else "rodzaj i wydajność nieznane (OSM) — sprawdź na miejscu")
        if not x.get("flow_lpm"):
            w.append("wydajność nieznana")
    if not x["routed"]:
        w.append("odległość szacowana (bez grafu drogowego)")
    return w


def supply(b: dict, src: dict) -> dict:
    """Wariant zaopatrzenia z punktu: przetłaczanie (do relay_max_m) albo dowóz cysternami."""
    need = b["use_lpm"]
    if src["road_m"] <= ASSUME["relay_max_m"]:
        hoses = math.ceil(src["road_m"] / ASSUME["hose_m"] * 1.1)       # +10% na łuki i podłączenia
        pumps = max(0, math.ceil(src["road_m"] / ASSUME["relay_every_m"]) - 1)
        return {"mode": "przetłaczanie", "length_m": src["road_m"], "hoses": hoses, "relay_pumps": pumps,
                "text": f"przetłaczanie {src['road_m']} m: ok. {hoses} odcinków węża po {ASSUME['hose_m']} m"
                        + (f", {pumps} {'pompa pośrednia' if pumps == 1 else 'pompy pośrednie'}" if pumps else "")}
    cyc = 2 * src["drive_min"] + ASSUME["fill_min"]
    tank = max((t["litres"] for t in b["tanks"]), default=ASSUME["tank_l"]["GCBA"])
    per_min = tank / cyc
    n = math.ceil(need / per_min)
    return {"mode": "dowóz", "cycle_min": round(cyc, 1), "tank_l": tank, "cisterns": n,
            "text": f"dowóz cysternami: cykl ok. {cyc:.0f} min (2 × {src['drive_min']:.0f} min + napełnianie "
                    f"{ASSUME['fill_min']} min), przy {need} l/min potrzeba ok. {n} cystern po {tank / 1000:.1f} m³"}


def observe(ctx) -> list:
    from ...ai import proposals
    b = budget(ctx)
    if not b:
        B.drop("woda_min", incident_id=ctx.iid)
        return []
    B.put("woda", "woda_min", b, incident_id=ctx.iid, ttl_min=15, now=ctx.now)
    out = []
    if b["minutes"] is None or b["minutes"] >= ASSUME["alert_min"]:
        return out
    has_point = bool(ctx.features_of("woda"))
    p = proposals.create(
        "wpis", {"text": f"Woda: {b['text']}. " + ("Punkt czerpania wyznaczony." if has_point else
                                                   "Brak wyznaczonego punktu czerpania — propozycja w panelu AI."),
                 "log_kind": "uwaga"},
        f"Szacunek agenta Woda; pojemności: " + ", ".join(f"{t['unit']} {t['litres'] / 1000:.1f} m³ ({t['source']})"
                                                         for t in b["tanks"]) + f"; prądy: {b['streams_source']}.",
        incident_id=ctx.iid, source="rój", evidence=b, dedup=f"woda:stan:{ctx.iid}:{b['minutes'] // 10}", ttl_min=30)
    if p:
        out.append(p)
    if has_point:
        return out
    src = sources(ctx)
    if not src:
        B.put("woda", "potrzeby_woda", {"cisterns": 2, "why": "brak punktów wody w promieniu "
                                        f"{ASSUME['search_km']:g} km", "text": "brak punktów wody w pobliżu — dowóz cysternami"},
              incident_id=ctx.iid, ttl_min=30, now=ctx.now)
        return out
    opts = [{"id": s["id"], "kind": s["kind"], "name": s.get("name"), "lon": s["lon"], "lat": s["lat"], "road_m": s["road_m"],
             "drive_min": s["drive_min"], "why": s["why"], "geometry": s["geometry"], "supply": supply(b, s)} for s in src]
    best = opts[0]
    if best["supply"]["mode"] == "dowóz":
        have = sum(1 for d in ctx.active if (_tank_l(d["unit_id"], d.get("unit_name"))[0] or 0) >= ASSUME["tank_l"]["GCBA"])
        B.put("woda", "potrzeby_woda", {"cisterns": max(0, best["supply"]["cisterns"] - have), "point": best["id"],
                                         "text": best["supply"]["text"]}, incident_id=ctx.iid, ttl_min=30, now=ctx.now)
    p = proposals.create(
        "punkt_wody", {"incident_id": ctx.iid, "options": opts, "option": 1, "budget": {k: b[k] for k in
                                                                                         ("litres", "minutes", "use_lpm", "streams")}},
        f"{b['text']} — poniżej progu {ASSUME['alert_min']} min. Najbliższe punkty wody po drogach; wariant 1: "
        + "; ".join(best["why"][:3]) + f". Zaopatrzenie: {best['supply']['text']}.",
        incident_id=ctx.iid, source="rój", evidence={"budget": b, "assume": ASSUME},
        dedup=f"woda:punkt:{ctx.iid}", ttl_min=30)
    if p:
        out.append(p)
    return out


# ------------------------------------------------------------------ propozycja „punkt wody”
def _p_check(p):
    try:
        inc = live.get(p["incident_id"])
    except LookupError:
        return "zdarzenie usunięte"
    if inc["status"] == "zakończone":
        return "zdarzenie zakończone"
    if any(f["kind"] == "woda" for f in tactical.features(p["incident_id"])):
        return "punkt wody już wyznaczony"
    return None


def _p_title(p):
    o = p["options"][max(0, min(len(p["options"]), int(p.get("option") or 1)) - 1)]
    b = p.get("budget") or {}
    return (f"Woda na ok. {b.get('minutes')} min — punkt czerpania: {o['kind']}" + (f" „{o['name']}”" if o.get("name") else "")
            + f", {o['road_m']} m ({o['supply']['mode']})")


def _p_exec(p, user, tag):
    try:
        k = max(1, min(len(p["options"]), int(p.get("option") or 1)))
    except (TypeError, ValueError):
        k = 1
    o = p["options"][k - 1]
    tactical.add_feature(p["incident_id"], user, "woda", {"type": "Point", "coordinates": [o["lon"], o["lat"]]},
                         f"{o['kind']} (wariant {k})", {"why": o["why"], "supply": o["supply"]})
    if o.get("geometry") and len(o["geometry"].get("coordinates") or []) >= 2:
        tactical.add_feature(p["incident_id"], user, "przetlaczanie", o["geometry"], o["supply"]["mode"],
                             {"supply": o["supply"]})
    live.add_log(p["incident_id"], user, f"Zaopatrzenie wodne: {o['kind']}" + (f" „{o['name']}”" if o.get("name") else "")
                 + f" — {o['supply']['text']}" + (f" ({tag})" if tag else ""), "uwaga", {"water_point": o["id"]})


def _register():
    from ...ai import proposals
    proposals.register("punkt_wody", "punkt czerpania wody i zaopatrzenie", check=_p_check, title=_p_title,
                       validate=lambda p: p, execute=_p_exec, editable=("option",))


_register()
register(Agent("woda", "Woda", "Ile wody jest na miejscu i na jak długo wystarczy; skąd brać dalej — punkt czerpania, "
               "przetłaczanie albo dowóz cysternami.", "droplet", "incident", 45, observe,
               kinds=("punkt_wody", "wpis")))
