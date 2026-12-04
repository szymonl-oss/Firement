"""Substancje niebezpieczne i CBRN w zdarzeniu: numer rozpoznawczy zagrożenia (Kemler), nr UN, klasa ADR, strefy.

* Dekoder numeru Kemlera to reguła z ADR 5.3.2.3 (cyfry → rodzaj zagrożenia, podwojenie = nasilenie, 0 = brak
  zagrożenia dodatkowego, X = reaguje niebezpiecznie z wodą) plus kilka kombinacji szczególnych, które ADR opisuje
  osobno. Inne kombinacje szczególne — sprawdź w ADR.
* Lista UN to tylko numery z „Zasad ewidencjonowania zdarzeń w SWD PSP” (1016, 1971, 0000) i kilka najczęstszych par
  z tablic pomarańczowych w transporcie drogowym. Każdy inny numer wpisuje się ręcznie — bez nazw z baz, których nie
  zweryfikowano.
* Strefy NIE są wyliczane z odległości normatywnych (ERG itp.): promień strefy zagrożenia, zasięg strefy ewakuacji
  z wiatrem i jej szerokość podaje KDR. System rysuje okrąg i sektor zgodnie z wiatrem (warunki mapy taktycznej),
  liczy ludność, budynki, obiekty wrażliwe i zakłady Seveso w strefach i proponuje polecenie ewakuacji obiektów.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from . import auth, db, live, team

SPEC = json.loads((Path(__file__).parent / "data" / "hazmat.json").read_text(encoding="utf-8"))
DIGITS: dict[str, str] = SPEC["cyfry"]
FIRST9: str = SPEC["pierwsza9"]
SPECIAL: dict[str, str] = SPEC["szczegolne"]
ADR_CLASSES: dict[str, str] = SPEC["klasy"]
# nr UN → (nazwa, Kemler, klasa ADR, źródło)
UN_COMMON = {k: (v["name"], v["kemler"], v["adr_class"], v["source"]) for k, v in SPEC["un"].items()}
LIMITS = {k: tuple(v) for k, v in SPEC["limity"].items()}
DEFAULT_SECTOR = SPEC["sektor_domyslny"]
EVAC_KINDS = set(SPEC["ewakuacja"])     # obiekty z ludźmi → polecenie ewakuacji
NOTE = SPEC["uwaga"]


def kemler(code: str | None) -> dict:
    """Numer rozpoznawczy zagrożenia (górne pole tablicy pomarańczowej) → opis wg ADR 5.3.2.3."""
    raw = (code or "").strip().upper().replace(" ", "")
    out = {"code": raw, "valid": False, "water": False, "parts": [], "text": "", "special": None}
    if not raw:
        return out
    x = raw.startswith("X")
    d = raw[1:] if x else raw
    if not (d.isdigit() and 2 <= len(d) <= 3):
        out["text"] = "numer Kemlera: 2–3 cyfry, opcjonalnie poprzedzone X"
        return out
    if d[0] not in DIGITS:
        out["text"] = "pierwsza cyfra numeru Kemlera: 2–9"
        return out
    if "0" in d[:-1] or (d[-1] == "0" and len(d) == 3):
        out["text"] = "zero tylko jako druga cyfra (brak zagrożenia dodatkowego)"
        return out
    groups: list[str] = []          # ciągi tych samych cyfr: „336” → ["33", "6"]
    for c in d:
        if groups and groups[-1][0] == c:
            groups[-1] += c
        else:
            groups.append(c)
    parts = []
    for i, g in enumerate(groups):
        if g[0] == "0":
            parts.append("brak zagrożenia dodatkowego")
            continue
        t = (FIRST9 if g[0] == "9" else DIGITS[g[0]]) if i == 0 else "dodatkowo: " + DIGITS[g[0]]
        parts.append(t + (" — nasilone" if len(g) > 1 else ""))
    out.update(valid=True, water=x, parts=parts, special=SPECIAL.get(d))
    txt = "; ".join(parts)
    if out["special"]:
        txt = f"{out['special']} ({txt})"
    if x:
        txt += ". X — reaguje niebezpiecznie z wodą: wody używać tylko za zgodą ekspertów"
    out["text"] = txt
    return out


def un_info(un: str | None) -> dict | None:
    u = (un or "").strip()
    if not u:
        return None
    if not (u.isdigit() and len(u) == 4):
        raise ValueError("nr UN: 4 cyfry")
    c = UN_COMMON.get(u)
    return {"un": u, "name": c[0], "kemler": c[1], "adr_class": c[2], "source": c[3]} if c else {"un": u, "name": None}


# ------------------------------------------------------------------ geometria stref
def _off(lat: float, lon: float, m: float, bearing: float) -> list[float]:
    b = math.radians(bearing)
    dlat = m * math.cos(b) / 111320
    dlon = m * math.sin(b) / (111320 * math.cos(math.radians(lat)))
    return [round(lon + dlon, 6), round(lat + dlat, 6)]


def circle(lat: float, lon: float, m: float, n: int = 48) -> dict:
    pts = [_off(lat, lon, m, 360 * i / n) for i in range(n)]
    return {"type": "Polygon", "coordinates": [pts + [pts[0]]]}


def wedge(lat: float, lon: float, m: float, toward: float, width: float, n: int = 24) -> dict:
    """Sektor koła: wierzchołek w miejscu zdarzenia, oś w kierunku `toward` (azymut), szerokość `width` stopni."""
    if width >= 360:
        return circle(lat, lon, m)
    arc = [_off(lat, lon, m, toward - width / 2 + width * i / n) for i in range(n + 1)]
    apex = [round(lon, 6), round(lat, 6)]
    return {"type": "Polygon", "coordinates": [[apex, *arc, apex]]}


# ------------------------------------------------------------------ stan w zdarzeniu
def _tac(iid: int) -> dict:
    from . import tactical
    tactical.ensure()           # kolumna op_incident.tactical
    r = db.query_rows("SELECT tactical FROM op_incident WHERE id = %s", (iid,))
    return dict((r[0]["tactical"] if r else None) or {})


def get(iid: int) -> dict | None:
    return _tac(iid).get("hazmat")


def set_hazmat(iid: int, user: dict | None, un: str | None = None, kemler_code: str | None = None, adr_class: str | None = None,
               name: str | None = None, zone_m: float | None = None, evac_m: float | None = None,
               sector_deg: float | None = None, note: str | None = None) -> dict | None:
    """Rozpoznana substancja i strefy wpisane przez KDR. Wszystko puste = usunięcie."""
    from . import tactical
    tactical.ensure()
    inc = live.get(iid)
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    tac = _tac(iid)
    vals = [un, kemler_code, adr_class, name, zone_m, evac_m]
    if all(v in (None, "") for v in vals):
        tac.pop("hazmat", None)
        txt = "Substancja niebezpieczna: usunięto rozpoznanie i strefy"
        hz = None
    else:
        info = un_info(un)
        k = kemler(kemler_code) if kemler_code else None
        if k and not k["valid"]:
            raise ValueError(k["text"])
        if adr_class and adr_class not in ADR_CLASSES:
            raise ValueError(f"klasa ADR: {', '.join(ADR_CLASSES)}")
        for key, v in (("zone_m", zone_m), ("evac_m", evac_m), ("sector_deg", sector_deg)):
            lo, hi = LIMITS[key]
            if v is not None and not lo <= float(v) <= hi:
                raise ValueError(f"{key}: {lo}–{hi}")
        if evac_m is not None and zone_m is not None and evac_m < zone_m:
            raise ValueError("strefa ewakuacji nie może być mniejsza niż strefa zagrożenia")
        hz = {"un": info["un"] if info else None, "name": (name or "").strip()[:120] or (info or {}).get("name"),
              "kemler": k["code"] if k else (info or {}).get("kemler"), "adr_class": adr_class or (info or {}).get("adr_class"),
              "zone_m": float(zone_m) if zone_m is not None else None, "evac_m": float(evac_m) if evac_m is not None else None,
              "sector_deg": float(sector_deg) if sector_deg is not None else DEFAULT_SECTOR,
              "note": (note or "").strip()[:160] or None, "at": datetime.now(timezone.utc).isoformat(),
              "by": (user or {}).get("display_name"), "evac_ordered": (tac.get("hazmat") or {}).get("evac_ordered", [])}
        tac["hazmat"] = hz
        bits = [f"UN {hz['un']}" if hz["un"] else None, hz["name"], f"Kemler {hz['kemler']}" if hz["kemler"] else None,
                f"kl. ADR {hz['adr_class']}" if hz["adr_class"] else None,
                f"strefa zagrożenia {hz['zone_m']:g} m" if hz["zone_m"] else None,
                f"strefa ewakuacji z wiatrem {hz['evac_m']:g} m ({hz['sector_deg']:g}°)" if hz["evac_m"] else None]
        txt = "Substancja niebezpieczna: " + ", ".join(b for b in bits if b) + (f" — {hz['note']}" if hz["note"] else "")
    db.execute("UPDATE op_incident SET tactical = %s::jsonb, updated_at = now() WHERE id = %s",
               (json.dumps(tac, ensure_ascii=False), iid))
    live.add_log(iid, user, txt, "uwaga", {"hazmat": hz}, emit=False)
    team.emit("tactical", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
    auth.audit("hazmat_set", "incident", str(iid), hz or {}, inc["area_id"], user=user)
    return hz


def block(inc: dict, cond: dict, exposure) -> dict | None:
    """Substancja, opis Kemlera i strefy (okrąg + sektor z wiatrem) z ekspozycją — do obrazu taktycznego."""
    hz = get(inc["id"])
    if not hz:
        return None
    out = {**hz, "kemler_info": kemler(hz.get("kemler")) if hz.get("kemler") else None,
           "adr_label": ADR_CLASSES.get(hz.get("adr_class") or ""), "zones": [], "note_rules": NOTE}
    down = (float(cond["wind_from"]) + 180) % 360
    if hz.get("zone_m"):
        g = circle(inc["lat"], inc["lon"], hz["zone_m"])
        out["zones"].append({"kind": "hz_zone", "label": f"strefa zagrożenia {hz['zone_m']:g} m", "geom": g,
                             "analysis": exposure(g, with_roads=True)})
    if hz.get("evac_m"):
        g = wedge(inc["lat"], inc["lon"], hz["evac_m"], down, hz.get("sector_deg") or DEFAULT_SECTOR)
        out["zones"].append({"kind": "hz_evac", "label": f"strefa ewakuacji {hz['evac_m']:g} m z wiatrem", "geom": g,
                             "toward": round(down), "analysis": exposure(g, with_roads=True)})
    return out


def _sig(hz: dict, cond: dict) -> str:
    return hashlib.sha1(json.dumps([hz.get("zone_m"), hz.get("evac_m"), hz.get("sector_deg"), round(cond["wind_from"] / 10)])
                        .encode()).hexdigest()[:8]


def warnings(hz: dict | None) -> list[dict]:
    w = []
    for z in (hz or {}).get("zones", []):
        a = z["analysis"]
        todo = [o for o in a["objects"] if o["kind"] in EVAC_KINDS and o["id"] not in hz.get("evac_ordered", [])]
        if todo:
            w.append({"code": f"hz_obj_{z['kind']}", "level": "critical",
                      "text": f"W strefie „{z['label']}” obiekty z ludźmi: " + "; ".join(f"{o['label']} {o['name'] or ''}".strip() for o in todo[:6])
                              + f" — ok. {a['population']} os. w strefie."})
        infra = [o for o in a["objects"] if o["kind"] not in EVAC_KINDS and o["kind"] not in ("seveso_zdr", "seveso_zzr")]
        if infra:
            w.append({"code": f"hz_infra_{z['kind']}", "level": "serious",
                      "text": f"W strefie „{z['label']}” infrastruktura: " + "; ".join(sorted({o["label"] for o in infra}))
                              + " — zabezpieczenie, powiadomienie operatorów."})
        if a["seveso"]:
            w.append({"code": f"hz_seveso_{z['kind']}", "level": "critical",
                      "text": f"W strefie „{z['label']}” zakład Seveso: " + "; ".join(s["name"] or s["kind"] for s in a["seveso"])
                              + " — ryzyko efektu domina, uzgodnij działania z operatorem."})
    k = (hz or {}).get("kemler_info")
    if k and k.get("water"):
        w.append({"code": "hz_water", "level": "critical", "text": f"Kemler {k['code']}: materiał reaguje niebezpiecznie z wodą."})
    return w


# ------------------------------------------------------------------ propozycja: ewakuacja obiektów w strefie
def _p_check(p: dict) -> str | None:
    inc = db.query_rows("SELECT status FROM op_incident WHERE id = %s", (p["incident_id"],))
    if not inc or inc[0]["status"] == "zakończone":
        return "zdarzenie zakończone"
    hz = get(p["incident_id"])
    if not hz:
        return "usunięto strefy"
    from . import tactical
    if _sig(hz, tactical.conditions(live.get(p["incident_id"]))) != p.get("sig"):
        return "strefy albo wiatr zmienione"
    return None


def _p_title(p: dict) -> str:
    return f"Ewakuacja obiektów w strefie ({len(p['objects'])}): " + ", ".join(o["label"] for o in p["objects"][:4])


def _p_validate(p: dict) -> dict:
    if not p.get("objects"):
        raise ValueError("brak obiektów")
    return p


def _p_execute(p: dict, user: dict | None, tag: str) -> None:
    iid = p["incident_id"]
    tac = _tac(iid)
    hz = tac.get("hazmat") or {}
    hz["evac_ordered"] = sorted({*hz.get("evac_ordered", []), *[o["id"] for o in p["objects"]]})
    tac["hazmat"] = hz
    db.execute("UPDATE op_incident SET tactical = %s::jsonb, updated_at = now() WHERE id = %s",
               (json.dumps(tac, ensure_ascii=False), iid))
    names = "; ".join(f"{o['label']} {o.get('name') or ''}".strip() for o in p["objects"])
    live.add_log(iid, user, f"Polecenie: ewakuacja obiektów w strefie „{p['zone_label']}”: {names}{tag}", "uwaga",
                 {"hazmat_evac": [o["id"] for o in p["objects"]]})


def observe(inc: dict) -> list[dict]:
    """Obiekty wrażliwe w strefach (bez wydanego polecenia) → propozycja polecenia ewakuacji."""
    from . import tactical
    from .ai import proposals
    if not get(inc["id"]):
        return []
    t = tactical.tactical(inc["id"])
    hz = t.get("hazmat") or {}
    out = []
    for z in hz.get("zones", []):
        todo = [{"id": o["id"], "label": o["label"], "name": o["name"]} for o in z["analysis"]["objects"]
                if o["kind"] in EVAC_KINDS and o["id"] not in hz.get("evac_ordered", [])]
        if not todo:
            continue
        sig = _sig(hz, t["conditions"])
        p = proposals.create("ewakuacja_strefy", {"incident_id": inc["id"], "zone": z["kind"], "zone_label": z["label"],
                                                   "objects": todo[:12], "sig": sig},
                             f"Strefa „{z['label']}” (wyznaczona przez KDR, sektor z wiatrem) obejmuje obiekty wrażliwe; "
                             f"ok. {z['analysis']['population']} os. w strefie (Kontur).",
                             incident_id=inc["id"], source="hazmat", evidence={"zone": z["kind"], "sig": sig},
                             dedup=f"hz:{inc['id']}:{z['kind']}:{sig}:{','.join(sorted(o['id'] for o in todo))}", ttl_min=60)
        if p:
            out.append(p)
    return out


def auto_params(iid: int, disp: list[dict]) -> dict:
    """Potwierdzona substancja → okoliczność „subst” w wytycznych dysponowania (jeśli wiersz ją przewiduje)."""
    hz = get(iid)
    return {"circ": ["subst"]} if hz and (hz.get("un") or hz.get("kemler")) else {}


_REG = False


def ensure() -> None:
    global _REG
    if _REG:
        return
    from .ai import proposals
    proposals.register("ewakuacja_strefy", "ewakuacja obiektów w strefie", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_execute)
    live.PSP_AUTO.append(auto_params)
    _REG = True


ensure()
