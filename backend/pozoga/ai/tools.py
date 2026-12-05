"""Narzędzia asystenta AI. Wszystkie tylko do odczytu i w zakresie obszaru konta — poza jednym: `zaproponuj`,
które zapisuje propozycję do akceptacji człowieka (niczego nie wykonuje).

Wyniki narzędzi nie zawierają nazwisk ani loginów (autor wpisu = „człowiek” / „AI” / „system”).
Każde narzędzie dokłada odnośniki (`ctx.links`), które interfejs pokazuje jako przyciski „pokaż na mapie”.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .. import auth, db, live
from . import proposals

AUTHOR = {"human": "człowiek", "ai": "AI", "system": "system"}


@dataclass
class Ctx:
    user: dict | None
    area_id: str = "pl"
    incident_id: int | None = None
    source: str = "chat"
    provider: str = "offline"
    links: list = field(default_factory=list)
    proposals: list = field(default_factory=list)
    tools_used: list = field(default_factory=list)
    outputs: list = field(default_factory=list)          # wyniki narzędzi (walidator liczb w odpowiedzi)
    basis: list = field(default_factory=list)            # podstawa podana jawnie przez zewnętrznego agenta (REST)

    def link(self, kind: str, id, label: str, lat=None, lon=None):
        key = (kind, str(id))
        if any((x["kind"], str(x["id"])) == key for x in self.links) or len(self.links) >= 16:
            return
        self.links.append({"kind": kind, "id": str(id), "label": label[:80],
                           **({"lat": round(float(lat), 5), "lon": round(float(lon), 5)} if lat is not None else {})})

    def allowed(self, target: str | None) -> bool:
        from ..api import area as area_api
        return self.user is None or auth.in_area(self.user["area_id"], target, area_api.ancestors)


def _ancestors(aid):
    from ..api import area as area_api
    return area_api.ancestors(aid)


def _mins(iso: str | None) -> int | None:
    if not iso:
        return None
    t = datetime.fromisoformat(iso)
    return max(0, round((datetime.now(timezone.utc) - t).total_seconds() / 60))


def _incident(ctx: Ctx, iid: int) -> dict:
    inc = live.get(int(iid))
    if not ctx.allowed(inc["area_id"]):
        raise PermissionError("zdarzenie spoza obszaru konta")
    return inc


def _resolve_area(ctx: Ctx, obszar: str | None) -> str:
    from ..api import area as area_api
    if not obszar:
        return ctx.area_id
    H = area_api.hierarchy()
    aid = obszar if obszar in H["units"] or obszar == "pl" else None
    if aid is None:
        hits = area_api.search_areas(obszar, None, 1)
        if not hits:
            raise LookupError(f"nie znam obszaru „{obszar}”")
        aid = hits[0]["id"]
    if not ctx.allowed(aid):
        raise PermissionError("obszar poza zakresem konta")
    return aid


# ------------------------------------------------------------------ narzędzia odczytu
def sytuacja_obszaru(ctx: Ctx, obszar: str | None = None) -> dict:
    from ..api import area as area_api
    aid = _resolve_area(ctx, obszar)
    a = area_api.area(aid)
    ctx.link("area", aid, a["area"].get("short") or a["area"].get("name") or aid)
    hz = [{"zagrozenie": h["name"], "poziom": h["level_name"], "kiedy": h["when"], "powody": h["reasons"][:2],
           "ludnosc_w_strefie": h["people_3plus"] if h["level"] >= 3 else h["people_2plus"]}
          for h in a["hazards"] if h["level"] >= 2]
    w = [{"ostrzezenie": x["event"], "stopien": x["level"], "do": x["valid_to"]} for x in a["warnings"]["items"][:6]]
    hy = [{"wodowskaz": x["name"], "rzeka": x["river"], "stan": {2: "rośnie", 3: "ostrzegawczy", 4: "alarmowy"}.get(x["level"]),
           "powod": x["why"]} for x in a["hydro"]["items"][:6]]
    for x in a["hydro"]["items"][:6]:
        ctx.link("gauge", x["id"], f"{x['name']} ({x['river']})", x["lat"], x["lon"])
    return {"obszar": a["area"].get("name"), "wydanie": a["issued"], "stan": a["status"]["text"],
            "zagrozenia_72h": hz, "ostrzezenia_imgw": w, "wodowskazy": hy,
            "sily": {"gotowe": a["forces"]["ready"], "wszystkie": a["forces"]["total"],
                     "dane_przykladowe": a["forces"]["sample"]},
            "zadania_otwarte": a["recommendations"]["open"],
            "zadania_najwazniejsze": [r["title"] for r in a["recommendations"]["top"][:5]],
            "pozary_aktywne": a["fires"]["active"]}


def zdarzenia(ctx: Ctx) -> dict:
    rows = live.list_open(ctx.user, _ancestors)
    for i in rows[:12]:
        ctx.link("op", i["id"], f"#{i['id']} {i['title']}", i["lat"], i["lon"])
    return {"zdarzenia": [{"id": i["id"], "tytul": i["title"], "rodzaj": i["kind_label"], "status": i["status"],
                           "priorytet": i["priority_label"], "zastepy_w_akcji": i["units_active"],
                           "min_od_zgloszenia": _mins(i["created_at"]), "min_od_ostatniego_wpisu": _mins(i["last_log_at"]),
                           "cwiczenie": i["mode"] == "exercise"} for i in rows[:30]]}


def zdarzenie(ctx: Ctx, id: int) -> dict:
    inc = _incident(ctx, id)
    d = live.detail(inc["id"])
    ctx.link("op", d["id"], f"#{d['id']} {d['title']}", d["lat"], d["lon"])
    pend = proposals.pending(ctx.user, _ancestors, d["id"])
    return {"id": d["id"], "tytul": d["title"], "rodzaj": d["kind_label"], "status": d["status"], "priorytet": d["priority_label"],
            "adres": d["address"], "polozenie": [round(d["lat"], 4), round(d["lon"], 4)],
            "cwiczenie": d["mode"] == "exercise", "min_od_zgloszenia": _mins(d["created_at"]),
            "zastepy": [{"jednostka_id": x["unit_id"], "nazwa": x["unit_name"], "etap": x["status"],
                         "dojazd_min": x["minutes"], "sprzet": x.get("equipment"), "min_od_zadysponowania": _mins(x["dispatched_at"])}
                        for x in d["dispatches"]],
            "os_czasu": [{"min_temu": _mins(l["at"]), "rodzaj": l["kind_label"], "autor": AUTHOR.get(l["author_kind"], "człowiek"),
                          "tekst": l["text"]} for l in d["log"][-20:]],
            "propozycje_oczekujace": [{"id": p["id"], "tytul": p["title"]} for p in pend]}


def najblizsze_jednostki(ctx: Ctx, zdarzenie_id: int | None = None, lat: float | None = None, lon: float | None = None,
                         sprzet: str | None = None, limit: int = 6) -> dict:
    mode = "real"
    exclude = set()
    if zdarzenie_id:
        inc = _incident(ctx, zdarzenie_id)
        lat, lon, mode = inc["lat"], inc["lon"], inc["mode"]
        exclude = {d["unit_id"] for d in live.dispatches(inc["id"])}
    if lat is None or lon is None:
        raise ValueError("podaj zdarzenie_id albo lat i lon")
    rows = live.nearest_units(float(lat), float(lon), limit=max(1, min(int(limit or 6), 12)), equipment=sprzet or None,
                              exclude=exclude, mode=mode)
    for u in rows:
        ctx.link("unit", u["id"], u["name"], u["lat"], u["lon"])
    return {"jednostki": [{"jednostka_id": u["id"], "nazwa": u["name"], "rodzaj": u["kind"], "dojazd_min": u["minutes"],
                           "szacunek_w_linii_prostej": bool(u.get("estimated")), "sprzet": u["equipment"]} for u in rows],
            "uwaga": "czas dojazdu z grafu drogowego OSM, bez ruchu i warunków" if rows else "brak wolnych jednostek w zasięgu"}


def infrastruktura_w_poblizu(ctx: Ctx, zdarzenie_id: int | None = None, lat: float | None = None, lon: float | None = None,
                             promien_km: float = 3) -> dict:
    if zdarzenie_id:
        inc = _incident(ctx, zdarzenie_id)
        lat, lon = inc["lat"], inc["lon"]
    if lat is None or lon is None:
        raise ValueError("podaj zdarzenie_id albo lat i lon")
    r = max(0.3, min(float(promien_km or 3), 15))
    rows = db.query_rows("""SELECT name, kind, sector, crit, lat, lon,
                                   ST_Distance(geom::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography) / 1000 km
                            FROM infra WHERE ST_DWithin(geom::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
                            ORDER BY crit DESC NULLS LAST, km LIMIT 15""", (lon, lat, lon, lat, r * 1000))
    for x in rows[:8]:
        if x["lat"] is not None:
            ctx.link("infra", f"{x['kind']}:{x['lat']:.4f}", f"{x['name'] or x['kind']} ({x['km']:.1f} km)", x["lat"], x["lon"])
    return {"promien_km": r, "obiekty": [{"nazwa": x["name"], "rodzaj": x["kind"], "sektor": x["sector"], "krytycznosc": x["crit"],
                                          "km": round(float(x["km"]), 2)} for x in rows]}


def obiekty_w_poblizu(ctx: Ctx, zdarzenie_id: int | None = None, lat: float | None = None, lon: float | None = None,
                      promien_km: float = 1.0, kategorie: str | None = None) -> dict:
    """Obiekty ważne dla PSP (katalog: ludzie, materiały, pożar/wybuch, dziedzictwo, krytyczna, dostęp) — każdy ze
    źródłem, identyfikatorem i dokładnością; z jawną uwagą o kompletności."""
    from .. import objects_psp
    if zdarzenie_id:
        inc = _incident(ctx, zdarzenie_id)
        lat, lon = inc["lat"], inc["lon"]
    if lat is None or lon is None:
        raise ValueError("podaj zdarzenie_id albo lat i lon")
    cats = [c.strip() for c in (kategorie or "").split(",") if c.strip()] or None
    res = objects_psp.near(lat, lon, promien_km or 1.0, cats, limit=25)
    for o in res["obiekty"][:8]:
        ctx.link("infra", o["id"], f"{o['nazwa'] or o['nazwa_rodzaju']} ({o['odleglosc_m']} m)", o["lat"], o["lon"])
    for o in res["obiekty"]:
        o.pop("lat", None), o.pop("lon", None)
    return res


def pogoda_w_punkcie(ctx: Ctx, zdarzenie_id: int | None = None, lat: float | None = None, lon: float | None = None,
                     godzin: int = 6) -> dict:
    """Pomiar z najbliższej stacji (odległość, wiek) + prognoza ICON z DWD skorygowana o zmierzony błąd, z etykietami."""
    from ..weather import point as WP
    if zdarzenie_id:
        inc = _incident(ctx, zdarzenie_id)
        lat, lon = inc["lat"], inc["lon"]
    if lat is None or lon is None:
        raise ValueError("podaj zdarzenie_id albo lat i lon")
    p = WP.point(lat, lon, hours=max(1, min(int(godzin or 6), 48)))
    rows = [{"za_h": r["in_h"], "wiatr_kmh": r["value"].get("wind"), "z_kierunku": r["value"].get("wdir"),
             "poryw_kmh": r["value"].get("gust"), "temp_c": r["value"].get("temp"), "opad_mm": r["value"].get("precip")}
            for r in p["forecast"]["rows"] if r["in_h"] >= 0][:12]
    return {"podsumowanie": WP.brief(p), "teraz_pomiar": p["now"], "prognoza": rows, "model": p["forecast"]["label"],
            "bieg": p["forecast"]["run"], "blad_30_dni": p["skill"], "zespol_ecmwf": p["ens"], "etykiety": p["labels"],
            "zrodla": p["evidence"]}


def zadania(ctx: Ctx, obszar: str | None = None) -> dict:
    from ..api import area as area_api
    aid = _resolve_area(ctx, obszar)
    a = area_api.area(aid)
    return {"obszar": a["area"].get("name"), "otwarte": a["recommendations"]["open"],
            "najwazniejsze": [{"tytul": r["title"], "rodzaj": r.get("kind"), "zagrozenie": r.get("hazard_name"),
                               "dzien": r.get("date"), "dzialanie": (r.get("actions") or [None])[0], "status": r.get("status")}
                              for r in a["recommendations"]["top"][:8]]}


def szukaj(ctx: Ctx, fraza: str) -> dict:
    from ..api import area as area_api
    q = (fraza or "").strip()
    if len(q) < 2:
        raise ValueError("fraza za krótka")
    areas = [a for a in area_api.search_areas(q, None, 8) if ctx.allowed(a["id"])]
    units = db.query_rows("""SELECT id, name, kind, status, ST_Y(geom) lat, ST_X(geom) lon FROM ops_unit
                             WHERE name ILIKE %s ORDER BY kind DESC, name LIMIT 8""", (f"%{q}%",))
    for a in areas[:4]:
        ctx.link("area", a["id"], a["short"])
    for u in units[:4]:
        ctx.link("unit", u["id"], u["name"], u["lat"], u["lon"])
    return {"obszary": [{"id": a["id"], "nazwa": a["short"], "szczebel": a["level"]} for a in areas],
            "jednostki": [{"jednostka_id": u["id"], "nazwa": u["name"], "rodzaj": u["kind"], "status": u["status"]} for u in units]}


# ------------------------------------------------------------------ propozycja (jedyny zapis)
P_KIND = {"dysponowanie", "etap", "status_zdarzenia", "wpis", "komunikat"}


def zaproponuj(ctx: Ctx, rodzaj: str, zdarzenie_id: int | None, jednostka_id: str | None, wartosc: str | None,
               uzasadnienie: str) -> dict:
    if rodzaj not in P_KIND:
        raise ValueError(f"rodzaj: {', '.join(sorted(P_KIND))}")
    iid = zdarzenie_id or None
    if iid:
        _incident(ctx, iid)
    params: dict = {}
    if rodzaj in ("dysponowanie", "etap"):
        params["unit_id"] = jednostka_id
    if rodzaj == "etap":
        params["stage"] = wartosc
    elif rodzaj == "status_zdarzenia":
        params["status"] = wartosc
    elif rodzaj in ("wpis", "komunikat"):
        params["text"] = wartosc
    used = [t for t in ctx.tools_used if t != "zaproponuj"]
    ext = [b for b in ctx.basis if isinstance(b, dict) and (b.get("zrodlo") or b.get("source"))]
    if ctx.source == "człowiek":       # propozycja wpisana przez człowieka — jego ocena jest podstawą (jawnie opisaną)
        ev: dict = {"sources": ext or [{"zrodlo": f"ocena człowieka ({(ctx.user or {}).get('login') or 'konto'})",
                                        "metoda": "propozycja wpisana ręcznie"}]}
    elif used or ext:
        ev = {"tools": list(dict.fromkeys(used)), "sources": ext}
    else:   # kontrakt „Na podstawie”: propozycja AI musi wynikać z danych (narzędzia z tej rozmowy albo jawna podstawa)
        from . import evidence as EV
        EV.reject(rodzaj, params, uzasadnienie, "asystent nie sprawdził danych narzędziami", iid, ctx.source, "asystent")
        return {"utworzono": False, "powod": "najpierw sprawdź dane narzędziem (albo podaj `podstawa`: źródło, rekord, czas) — "
                                             "propozycja bez podstawy w danych jest odrzucana"}
    p = proposals.create(rodzaj, params, uzasadnienie, incident_id=iid, area_id=ctx.area_id, source=ctx.source,
                         provider=ctx.provider, evidence=ev)
    if p is None:
        return {"utworzono": False, "powod": "propozycja zbędna (duplikat, nieaktualna, limit na zdarzenie albo brak podstawy w danych)"}
    ctx.proposals.append(p)
    return {"utworzono": True, "id": p["id"], "tytul": p["title"],
            "uwaga": "czeka na decyzję człowieka — nic nie zostało wykonane"}


FUNCS = {"sytuacja_obszaru": sytuacja_obszaru, "zdarzenia": zdarzenia, "zdarzenie": zdarzenie,
         "najblizsze_jednostki": najblizsze_jednostki, "infrastruktura_w_poblizu": infrastruktura_w_poblizu,
         "zadania": zadania, "szukaj": szukaj, "zaproponuj": zaproponuj, "obiekty_w_poblizu": obiekty_w_poblizu,
         "pogoda_w_punkcie": pogoda_w_punkcie}
LABELS = {"sytuacja_obszaru": "sprawdzam sytuację w obszarze", "zdarzenia": "przeglądam otwarte zdarzenia",
          "zdarzenie": "czytam kartę zdarzenia", "najblizsze_jednostki": "liczę dojazdy",
          "infrastruktura_w_poblizu": "szukam obiektów w pobliżu", "zadania": "przeglądam zadania",
          "szukaj": "szukam", "zaproponuj": "przygotowuję propozycję", "obiekty_w_poblizu": "sprawdzam obiekty ważne dla PSP",
          "pogoda_w_punkcie": "sprawdzam pomiary i prognozę w punkcie"}

_EQ = ["GBA", "GCBA", "SLRt", "SCD", "PNP", "AGR", "PIL", "SRw", "ZBW"]
_N = {"type": ["integer", "null"]}
SCHEMAS = [
    {"name": "sytuacja_obszaru", "description": "Stan obszaru: zagrożenia 72 h z poziomami, ostrzeżenia IMGW, wodowskazy, "
     "siły (gotowe/wszystkie), zadania, pożary. Domyślnie obszar konta użytkownika.",
     "input_schema": {"type": "object", "properties": {"obszar": {"type": "string", "description": "id (np. gmi:2206011) "
                      "albo nazwa gminy / komendy / województwa"}}}},
    {"name": "zdarzenia", "description": "Lista otwartych zdarzeń (akcji) w obszarze konta: status, priorytet, "
     "liczba zastępów, minuty od zgłoszenia i od ostatniego wpisu.", "input_schema": {"type": "object", "properties": {}}},
    {"name": "zdarzenie", "description": "Karta zdarzenia: zastępy z etapami i czasami, oś czasu (meldunki), "
     "oczekujące propozycje.", "input_schema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"name": "najblizsze_jednostki", "description": "Najbliższe WOLNE jednostki z czasem dojazdu (graf drogowy) do "
     "zdarzenia albo punktu, opcjonalnie z wymaganym sprzętem.",
     "input_schema": {"type": "object", "properties": {
         "zdarzenie_id": {"type": "integer"}, "lat": {"type": "number"}, "lon": {"type": "number"},
         "sprzet": {"type": "string", "enum": _EQ, "description": "GBA gaśniczy, GCBA ciężki z wodą, SLRt ratownictwo "
                    "techniczne, SCD drabina/podnośnik, PNP pompa, AGR agregat, PIL pilarka, SRw łódź, ZBW zbiornik wody"},
         "limit": {"type": "integer"}}}},
    {"name": "infrastruktura_w_poblizu", "description": "Obiekty infrastruktury krytycznej (szpitale, szkoły, energetyka, "
     "woda, zakłady Seveso…) w promieniu od zdarzenia albo punktu, od najbardziej krytycznych.",
     "input_schema": {"type": "object", "properties": {"zdarzenie_id": {"type": "integer"}, "lat": {"type": "number"},
                      "lon": {"type": "number"}, "promien_km": {"type": "number"}}}},
    {"name": "obiekty_w_poblizu", "description": "Obiekty, o których straż musi wiedzieć (kategorie: ludzie — szpitale, DPS, "
     "szkoły, budynki ≥ 10 kondygnacji, hotele, zgromadzenia; materialy — Seveso, LPG, zbiorniki, składowiska; pozar — duże "
     "magazyny, silosy, PV, magazyny energii; dziedzictwo; krytyczna; dostep) w promieniu od zdarzenia albo punktu. Każdy "
     "obiekt ma źródło (OSM / BDOT10k / GIOŚ), identyfikator i odległość. Dane nie są kompletne — podawaj uwagę.",
     "input_schema": {"type": "object", "properties": {"zdarzenie_id": {"type": "integer"}, "lat": {"type": "number"},
                      "lon": {"type": "number"}, "promien_km": {"type": "number"},
                      "kategorie": {"type": "string", "description": "lista po przecinku: ludzie,materialy,pozar,dziedzictwo,krytyczna,dostep"}}}},
    {"name": "pogoda_w_punkcie", "description": "Wiatr, poryw, temperatura, opad w punkcie: pomiar z najbliższej stacji "
     "(IMGW/DWD, z odległością i wiekiem) i prognoza ICON (DWD) z korektą zmierzonego błędu, błąd z 30 dni, rozrzut ECMWF ENS "
     "i etykiety braków. Podawaj liczby wyłącznie stąd, ze źródłem.",
     "input_schema": {"type": "object", "properties": {"zdarzenie_id": {"type": "integer"}, "lat": {"type": "number"},
                      "lon": {"type": "number"}, "godzin": {"type": "integer"}}}},
    {"name": "zadania", "description": "Otwarte zadania (rekomendacje wyprzedzające) dla obszaru.",
     "input_schema": {"type": "object", "properties": {"obszar": {"type": "string"}}}},
    {"name": "szukaj", "description": "Szukaj obszaru (gmina, komenda, województwo) albo jednostki po nazwie.",
     "input_schema": {"type": "object", "properties": {"fraza": {"type": "string"}}, "required": ["fraza"]}},
    {"name": "zaproponuj", "description": "Zapisz PROPOZYCJĘ działania do akceptacji przez dyżurnego. Niczego nie wykonuje. "
     "Rodzaje: dysponowanie (jednostka_id), etap (jednostka_id + wartosc: w drodze / na miejscu / powrót / zakończony), "
     "status_zdarzenia (wartosc: zgłoszone / w toku / opanowane / zakończone), wpis (wartosc: tekst do osi czasu), "
     "komunikat (wartosc: tekst do zespołu). Uzasadnienie: 1–2 zdania z faktami z narzędzi.",
     "strict": True,
     "input_schema": {"type": "object", "additionalProperties": False,
                      "properties": {"rodzaj": {"type": "string", "enum": sorted(P_KIND)}, "zdarzenie_id": _N,
                                     "jednostka_id": {"type": ["string", "null"]}, "wartosc": {"type": ["string", "null"]},
                                     "uzasadnienie": {"type": "string"}},
                      "required": ["rodzaj", "zdarzenie_id", "jednostka_id", "wartosc", "uzasadnienie"]}},
]


def _check_args(name: str, args) -> dict:
    """Walidacja wejścia narzędzia (wejście strumieniowane bez walidacji po stronie API)."""
    if not isinstance(args, dict):
        raise ValueError("INVALID_JSON")
    schema = next(s for s in SCHEMAS if s["name"] == name)["input_schema"]
    props = schema.get("properties", {})
    for k in schema.get("required", []):
        if k not in args:
            raise ValueError(f"brak pola {k}")
    out = {}
    for k, v in args.items():
        if k not in props or (v is None and k not in schema.get("required", [])):
            continue
        t = props[k].get("type")
        ts = t if isinstance(t, list) else [t]
        if v is None and "null" in ts:
            out[k] = None
        elif "integer" in ts and isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer():
            out[k] = int(v)
        elif "number" in ts and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            out[k] = float(v)
        elif "string" in ts and isinstance(v, str):
            if "enum" in props[k] and v not in props[k]["enum"]:
                raise ValueError(f"{k}: dozwolone {', '.join(props[k]['enum'])}")
            out[k] = v
        else:
            raise ValueError(f"zły typ pola {k}")
    return out


def run(ctx: Ctx, name: str, args) -> tuple[str, bool]:
    """Wykonuje narzędzie → (wynik JSON, czy błąd). Błędy wracają do modelu jako tool_result z is_error."""
    if name not in FUNCS:
        return json.dumps({"blad": f"nieznane narzędzie {name}"}, ensure_ascii=False), True
    try:
        a = _check_args(name, args)
        ctx.tools_used.append(name)
        res = FUNCS[name](ctx, **a)
        out = json.dumps(res, ensure_ascii=False, default=str)[:30000]
        ctx.outputs.append(out)
        return out, False
    except ValueError as e:
        if str(e) == "INVALID_JSON":
            return json.dumps({"INVALID_JSON": json.dumps(args, default=str)[:2000]}, ensure_ascii=False), True
        return json.dumps({"blad": str(e)}, ensure_ascii=False), True
    except (LookupError, PermissionError) as e:
        return json.dumps({"blad": str(e)}, ensure_ascii=False), True
