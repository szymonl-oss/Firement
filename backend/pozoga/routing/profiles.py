"""Profile pojazdów do trasowania.

Masa i wysokość to WARTOŚCI TYPOWE dla klas pojazdów pożarniczych (rząd wielkości z kart katalogowych podwozi),
nie dane konkretnego wozu — komenda ustawia własne (`POZOGA_PROFILES` w .env jako JSON albo parametr zapytania).
Limit z OSM (`maxweight` / `maxheight`) mniejszy od profilu wyklucza drogę dla tego profilu; brak limitu w OSM nie
znaczy, że go nie ma (OSM nie zna wszystkich mostów) — trasa pokazuje mosty i brody jako ostrzeżenia.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    mass_t: float          # masa rzeczywista (założenie)
    height_m: float        # wysokość (założenie)
    speed_mult: float      # mnożnik czasu przejazdu względem wozu średniego
    unpaved_mult: float    # dodatkowy mnożnik na drogach gruntowych
    ford_ok: bool          # czy dopuszczać brody (z ostrzeżeniem)


PROFILES: dict[str, Profile] = {p.id: p for p in (
    Profile("lekki", "lekki (SLRt, SLOp)", 3.5, 2.8, 0.95, 1.15, False),
    Profile("sredni", "średni (GBA)", 14.0, 3.2, 1.0, 1.25, True),
    Profile("ciezki", "ciężki (GCBA, cysterna)", 18.0, 3.4, 1.1, 1.4, True),
    Profile("drabina", "drabina / podnośnik (SD, SH)", 16.0, 3.5, 1.1, 2.0, False),
    Profile("dowodzenie", "wóz dowodzenia (SLRd)", 3.5, 2.9, 0.95, 1.2, False),
)}
DEFAULT = "sredni"

_env = os.environ.get("POZOGA_PROFILES")
if _env:
    try:
        for k, v in json.loads(_env).items():
            base = asdict(PROFILES.get(k, PROFILES[DEFAULT]))
            base.update(v, id=k)
            PROFILES[k] = Profile(**base)
    except (ValueError, TypeError):
        pass


def get(pid: str | None) -> Profile:
    return PROFILES.get(pid or DEFAULT, PROFILES[DEFAULT])


def for_vehicle(kind: str | None) -> str:
    """Rodzaj pojazdu z rejestru sił (np. „GBA”, „GCBA”, „SCD”, „SLRt”) → id profilu."""
    k = (kind or "").upper()
    if k.startswith(("GCBA", "SCC", "GCBM")):
        return "ciezki"
    if k.startswith(("SD", "SH", "SHD")):
        return "drabina"
    if k.startswith("SLRD") or k.startswith("SLD"):
        return "dowodzenie"
    if k.startswith(("SL", "SLR", "SLOP", "SLRT", "GLM", "GLBM")):
        return "lekki"
    return "sredni"


def listing() -> list[dict]:
    return [asdict(p) for p in PROFILES.values()]
