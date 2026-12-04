"""Słownik PSP i klasyfikacja zdarzeń według „Zasad ewidencjonowania zdarzeń w SWD PSP” (obowiązujących od 1.01.2024).

* rodzaj zdarzenia: pożar (P), miejscowe zagrożenie (MZ), alarm fałszywy (AF, z podtypem);
* wielkość zdarzenia (`size_class`) — kryteria z dokumentu:
  - P: powierzchnia (m²) lub kubatura (m³) spalonych obiektów, powierzchnia (ha) lasów, upraw, traw; gdy kryteriów
    powierzchni nie da się zastosować (odwierty, rurociągi, instalacje poza budynkami) — liczba prądów gaśniczych
    podawanych jednocześnie; do wyższej klasy wystarcza przekroczenie jednego parametru;
  - MZ: ofiary śmiertelne, osoby zabrane przez ZRM (także odmawiające), zastępy jednocześnie w działaniach (z samochodem
    dowódcy), grupa specjalistyczna; siły co najmniej batalionu = MZ/GlK; MZ/M to zdarzenie o ograniczonym zakresie
    działań (rozpoznanie, zabezpieczenie, bez sprzętu specjalnego) — „za wyjątkiem małych” nie decydują parametry;
* słowniki (kody obiektów, przyczyn, działań z pkt 16, sprzętu z pkt 17, miejsca z pkt 18, flag) w `data/psp_slownik.json`
  — ten sam plik czyta przeglądarka (kopia w `web/src/live/data/`, zgodność pilnuje test).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).parent / "data" / "psp_slownik.json"


@lru_cache(maxsize=1)
def D() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


CATEGORIES = ("P", "MZ", "AF")
P_ORDER = ("M", "S", "D", "BD")
MZ_ORDER = ("M", "L", "S", "D", "GLK")
SHORT = {"S": "Ś", "GLK": "GlK"}


def code(cat: str, lvl: str) -> str:
    return f"{cat}/{SHORT.get(lvl, lvl)}"


def _num(x) -> float | None:
    try:
        return None if x is None or x == "" else float(x)
    except (TypeError, ValueError):
        return None


def _band(v: float, edges: tuple[float, ...]) -> int:
    """Indeks klasy: v ≤ edges[0] → 0, ≤ edges[1] → 1, … powyżej ostatniej → len(edges)."""
    for i, e in enumerate(edges):
        if v <= e:
            return i
    return len(edges)


def _fmt(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ") if v >= 10 or v == int(v) else f"{v:.1f}".replace(".", ",")


# granice klas (włącznie) i opisy przedziałów
P_CRIT = {
    "area_m2": ((70, 300, 1000), "m² spalonej powierzchni", ("do 70", "71–300", "301–1000", "powyżej 1000")),
    "volume_m3": ((350, 1500, 5000), "m³ spalonej kubatury", ("do 350", "351–1500", "1501–5000", "powyżej 5000")),
    "area_ha": ((1, 10, 100), "ha lasu / upraw / traw", ("do 1", "powyżej 1 do 10", "powyżej 10 do 100", "powyżej 100")),
}
def plural(n: float, forms: tuple[str, str, str]) -> str:
    """Odmiana po liczebniku: 1 ofiara, 2–4 ofiary, 5 ofiar (12–14 → „ofiar”, 22 → „ofiary”)."""
    if n != int(n):
        return forms[1]
    n = int(n)
    if n == 1:
        return forms[0]
    return forms[1] if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else forms[2]


STREAMS = ((4, 12, 36), ("prąd gaśniczy jednocześnie", "prądy gaśnicze jednocześnie", "prądów gaśniczych jednocześnie"), ("do 4", "5–12", "13–36", "powyżej 36"))
MZ_CRIT = {
    "fatalities": ((1, 3), ("ofiara śmiertelna", "ofiary śmiertelne", "ofiar śmiertelnych"), ("do 1", "2–3", "powyżej 3")),
    "zrm": ((3, 10), ("osoba zabrana przez ZRM", "osoby zabrane przez ZRM", "osób zabranych przez ZRM"), ("do 3", "4–10", "powyżej 10")),
    "zastepy": ((4, 12), ("zastęp jednocześnie", "zastępy jednocześnie", "zastępów jednocześnie"), ("do 4", "5–12", "powyżej 12")),
}


def size_class(category: str | None, p: dict | None = None) -> dict | None:
    """Wielkość zdarzenia z parametrów. Zwraca {class, level, label, why, by: [...]} albo None (AF, brak danych).

    Parametry P: area_m2, volume_m3, area_ha, streams. MZ: fatalities, zrm, zastepy, sgr (liczba grup specjalistycznych),
    battalion (siły ≥ batalionu pod jednym KDR), limited (zakres ograniczony: rozpoznanie, zabezpieczenie — MZ/M)."""
    p = p or {}
    if category == "P":
        by = []
        for k, (edges, unit, bands) in P_CRIT.items():
            v = _num(p.get(k))
            if v is not None and v > 0:
                i = _band(v, edges)
                by.append({"param": k, "value": v, "level": P_ORDER[i], "text": f"{_fmt(v)} {unit} ({bands[i]})"})
        if not by:                                   # kryterium zastępcze: prądy gaśnicze
            v = _num(p.get("streams"))
            if v is not None and v > 0:
                edges, unit, bands = STREAMS
                i = _band(v, edges)
                by.append({"param": "streams", "value": v, "level": P_ORDER[i], "text": f"{_fmt(v)} {plural(v, unit)} ({bands[i]})"})
        if not by:
            return None
        top = max(by, key=lambda b: P_ORDER.index(b["level"]))
        lvl = top["level"]
        return {"class": code("P", lvl), "level": lvl, "label": D()["wielkosc"]["P"][lvl], "why": top["text"], "by": by}
    if category == "MZ":
        by = []
        if p.get("battalion"):
            by.append({"param": "battalion", "value": 1, "level": "GLK", "text": "siły co najmniej batalionu pod jednym KDR"})
        fat = _num(p.get("fatalities")) or 0
        zrm = _num(p.get("zrm")) or 0
        if p.get("limited") and not fat and not zrm and not by:
            return {"class": "MZ/M", "level": "M", "label": D()["wielkosc"]["MZ"]["M"],
                    "why": "ograniczony zakres działań (rozpoznanie, zabezpieczenie, bez sprzętu specjalnego)",
                    "by": [{"param": "limited", "value": 1, "level": "M", "text": "ograniczony zakres działań"}]}
        for k, (edges, unit, bands) in MZ_CRIT.items():
            v = _num(p.get(k))
            if v is not None and v > 0:
                i = _band(v, edges)
                by.append({"param": k, "value": v, "level": ("L", "S", "D")[i], "text": f"{_fmt(v)} {plural(v, unit)} ({bands[i]})"})
        sgr = _num(p.get("sgr")) or 0
        if sgr >= 1:
            by.append({"param": "sgr", "value": sgr, "level": "S", "text": "udział grupy specjalistycznej"})
        if not by:
            return None
        top = max(by, key=lambda b: MZ_ORDER.index(b["level"]))
        lvl = top["level"]
        return {"class": code("MZ", lvl), "level": lvl, "label": D()["wielkosc"]["MZ"][lvl], "why": top["text"], "by": by}
    return None


def defaults(kind: str) -> dict:
    """Rodzaj, podrodzaj, rodzaje MZ i flagi przyjmowane z rodzaju zdarzenia w dzienniku (do zmiany przez człowieka)."""
    d = D()["rodzaje_live"].get(kind) or D()["rodzaje_live"]["inne"]
    return {"category": d["category"], "subtype": d.get("subtype"), "mz_types": list(d.get("mz_types") or []),
            "flags": list(d.get("flags") or []), "object_code": d.get("object_code")}


def validate(category: str, subtype: str | None = None, mz_types: list[str] | None = None, af_type: str | None = None,
             flags: list[str] | None = None, object_code: str | None = None) -> None:
    d = D()
    if category not in CATEGORIES:
        raise ValueError("rodzaj zdarzenia: P, MZ albo AF")
    if category == "AF":
        if af_type not in d["af_typy"]:
            raise ValueError("alarm fałszywy wymaga podtypu: " + ", ".join(d["af_typy"].values()))
    elif af_type:
        raise ValueError("podtyp alarmu fałszywego tylko przy AF")
    if subtype is not None and category in d["podrodzaje"] and subtype not in d["podrodzaje"][category]:
        raise ValueError(f"nieznany podrodzaj {category}: {subtype}")
    bad = [t for t in (mz_types or []) if t not in d["rodzaje_mz"]]
    if bad:
        raise ValueError(f"nieznane rodzaje MZ: {', '.join(bad)}")
    if mz_types and category != "MZ":
        raise ValueError("rodzaje zagrożenia tylko przy MZ")
    bad = [f for f in (flags or []) if f not in d["flagi"]]
    if bad:
        raise ValueError(f"nieznane flagi: {', '.join(bad)}")
    if object_code and object_code not in d["obiekty"]:
        raise ValueError(f"nieznany kod obiektu: {object_code}")


def label(category: str | None, subtype: str | None = None, mz_types: list[str] | None = None,
          af_type: str | None = None) -> str:
    """Krótki opis: „MZ · Wypadek · w transporcie drogowym”, „AF · w dobrej wierze”."""
    d = D()
    if not category:
        return ""
    parts = [category]
    if category == "AF" and af_type:
        parts.append(d["af_typy"].get(af_type, af_type))
    elif subtype:
        parts.append(d["podrodzaje"].get(category, {}).get(subtype, subtype))
    if mz_types:
        parts.append(", ".join(d["rodzaje_mz"].get(t, t) for t in mz_types))
    return " · ".join(parts)
