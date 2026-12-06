"""Kontrakt „Na podstawie”: każda propozycja AI ma listę podstaw z danych — bez podstawy nie powstaje.

Podstawa (rekord): {zrodlo, rekord, czas, wartosc, metoda, typ, source_id?}
- typ: pomiar | prognoza | dane | meldunek | procedura | założenie | ćwiczenie;
- `source_id` — identyfikator źródła z `sources.SOURCES` (stan aktualności sprawdzany przy zapisie).

`build()` składa podstawę z jawnego `evidence` (lista rekordów albo słownik z kluczem `sources`) i z parametrów
propozycji tam, gdzie same parametry są rekordem danych (czas dojazdu z grafu, numer zgłoszenia, strefa wstępna z
procedury). Gdy nie da się wskazać żadnego rekordu — `ok = False`: propozycja jest ODRZUCANA przy zapisie
(`proposals.create`) i wpisywana do `ai_rejected` z powodem.

Nieaktualne dane (`stale`): źródło w stanie „nieaktualne”/„brak” albo prognoza oznaczona jako nieaktualna →
propozycja nie jest wykonywana automatycznie (autonomia spada do „propozycji”) i ma etykietę w uzasadnieniu.
Wartości z ustawień komendy oznaczone „założenie” są dopuszczalne — z typem „założenie”.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field

from .. import db

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS ai_rejected (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), kind text,
  incident_id bigint, source text, agent text, reason text, why text, params jsonb);
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS basis jsonb;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS labels jsonb;
"""
_DONE = False

SOURCE_LABEL = {"obserwator": "obserwator akcji (reguły na danych dziennika)", "rój": "rój agentów", "pakiet": "pakiet startowy",
                "trasy": "plan terenowy — trasy (graf drogowy OSM)", "ewakuacja": "plan ewakuacji (graf drogowy, ludność)",
                "dowodzenie": "miejsca SD/PPS (teren, dojazd)", "hazmat": "moduł hazmat", "mapa taktyczna": "mapa taktyczna",
                "zgloszenia": "kolejka zgłoszeń", "dysponent": "wytyczne dysponowania (ewidencja komendy)"}
# klucze w słownikach evidence, które same są rekordem z nazwanego źródła
KEY_SOURCES = {
    "log_id": ("dziennik akcji — meldunek", "meldunek", None),
    "event": ("ostrzeżenie IMGW-PIB", "dane", "warn"),
    "river": ("wodowskaz IMGW-PIB", "pomiar", "hydro"),
    "closure": ("zamknięcia dróg", "dane", None),
    "population": ("ludność (Kontur, siatka)", "dane", None),
    "fire_min": ("model pożaru na siatce (poglądowy)", "prognoza", None),
    "row": ("wytyczne dysponowania (ewidencja komendy)", "procedura", None),
    "age_min": ("dziennik akcji — czas od zgłoszenia", "dane", None),
    "next_min": ("rejestr sił + graf drogowy", "dane", None),
    "on_scene_min": ("dziennik akcji — czas na miejscu", "dane", None),
    "pop_lost": ("pokrycie rejonu (siły gotowe, graf drogowy)", "dane", None),
    "budget": ("bilans wody (Woda)", "dane", None),
    "compare": ("optymalizacja przydziału (MILP)", "dane", None),
    "feature": ("mapa taktyczna — obiekt", "dane", None),
    "risk": ("Krytyk — ryzyko z faktów roju", "dane", None),
    "m": ("kolejka zgłoszeń — odległość", "dane", None),
    "first": ("kolejka zgłoszeń", "dane", None),
    "code": ("wymagania taktyczne", "procedura", None),
    "zone": ("strefa hazmat", "procedura", None),
    "weights": ("miejsca SD/PPS — wagi kryteriów", "założenie", None),
    "minutes": ("bilans wody / czas", "dane", None),
    "quiet_min": ("dziennik akcji — ostatni meldunek", "dane", None),
    "route_unit": ("trasa dojazdu (graf drogowy) × zasięg ognia za 60 min", "prognoza", None),
    "relief": ("dziennik akcji — etapy zastępów", "dane", None),
    "summary": ("obraz województwa (zdarzenia, siły)", "dane", None),
    "hazards": ("wydanie Delty (silnik zagrożeń)", "prognoza", "delta"),
    "tools": ("narzędzia asystenta (dane systemu)", "dane", None),
    "czerwony": ("segregacja START (meldunek KDR)", "meldunek", None),
}
FORECAST_SID = (("ICON-D2", "icon_d2"), ("ICON-EU", "icon_eu"), ("synop", "synop"), ("telemetria", "tele"),
                ("DWD (Niemcy)", "dwd_obs"), ("ČHMÚ (Czechy)", "chmi_obs"), ("ECMWF", "ens"), ("Open-Meteo", None), ("ćwiczeniowa", None))


@dataclass
class Basis:
    records: list = field(default_factory=list)
    labels: list = field(default_factory=list)
    stale: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.records)


def ensure() -> None:
    global _DONE
    if not _DONE:
        db.execute(DDL)
        _DONE = True


def _short(v) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s[:160]


def _rec(zrodlo, rekord=None, czas=None, wartosc=None, metoda=None, typ="dane", source_id=None) -> dict:
    r = {"zrodlo": zrodlo, "rekord": rekord, "czas": czas, "wartosc": wartosc, "metoda": metoda, "typ": typ}
    if source_id:
        r["source_id"] = source_id
    return {k: v for k, v in r.items() if v not in (None, "")}


def _from_sources(src: list) -> list[dict]:
    out = []
    for s in src or []:
        if not isinstance(s, dict) or not (s.get("source") or s.get("zrodlo")):
            continue
        name = s.get("source") or s.get("zrodlo")
        sid = next((sid for key, sid in FORECAST_SID if key in name), None)
        meth = s.get("method") or s.get("metoda") or ""
        typ = s.get("typ") or ("ćwiczenie" if "ćwicz" in name else ("pomiar" if "pomiar" in meth else
                                                     "prognoza" if any(k in name for k in ("ICON", "ECMWF", "Open-Meteo")) else "dane"))
        out.append(_rec(name, s.get("id") or s.get("rekord"), s.get("time") or s.get("czas"), s.get("value") or s.get("wartosc"),
                        s.get("method") or s.get("metoda"), typ, sid))
    return out


def build(kind: str, params: dict, reason: str | None, evidence, source: str | None, incident: dict | None = None) -> Basis:
    b = Basis()
    ev = evidence
    if isinstance(ev, list):
        b.records += _from_sources(ev)
    elif isinstance(ev, dict) and ev:
        if ev.get("sources"):
            b.records += _from_sources(ev["sources"])
        b.labels += [x for x in ev.get("labels") or [] if isinstance(x, str)]
        if ev.get("usable_for_auto") is False:
            b.stale.append("prognoza nieaktualna albo bez bliskiej obserwacji")
        for k, (name, typ, sid) in KEY_SOURCES.items():
            if k in ev and ev[k] not in (None, "", [], {}):
                b.records.append(_rec(name, _short(ev.get("id") or ev.get(k)) if k in ("river", "event") else None,
                                      ev.get("valid_from") or ev.get("ts"),
                                      (f"{ev[k]:g} min" if k.endswith("_min") and isinstance(ev[k], (int, float)) else
                                       _short(ev[k])) if k not in ("river",) else ev.get("why"),
                                      None, typ, sid))
        if not b.records and not ev.get("sources") and "tools" not in ev and any(v not in (None, "", [], {}) for v in ev.values()):
            # słownik bez znanego klucza — nadal rekord danych systemu, z nazwą modułu
            b.records.append(_rec(SOURCE_LABEL.get(source or "", source or "dane systemu"), None, None, _short(ev), "dane systemu", "dane"))
    # parametry, które same są rekordem danych
    if kind == "dysponowanie" and params.get("minutes") is not None:
        b.records.append(_rec("rejestr sił + graf drogowy OSM", params.get("unit_id"), None, f"dojazd ok. {params['minutes']:.0f} min",
                              "najkrótsza trasa bez ruchu drogowego", "dane"))
    if kind == "zdarzenie_ze_zgloszenia" and params.get("call_id"):
        b.records.append(_rec("kolejka zgłoszeń", f"zgłoszenie #{params['call_id']}", None, None, "treść i kategoria zgłoszenia", "meldunek"))
    if kind == "strefa_wstepna" and params.get("basis"):
        b.records.append(_rec("procedura — strefa wstępna", None, None, _short(params["basis"]), "z rodzaju zdarzenia i substancji", "procedura"))
    if kind in ("trasa", "plan_ewakuacji") and params.get("incident_id"):
        b.records.append(_rec(SOURCE_LABEL.get(source or "", "plan terenowy"), f"zdarzenie #{params['incident_id']}", None, None,
                              "graf drogowy OSM", "dane"))
    if source == "pakiet" and kind in ("przypomnienie", "dysponowanie"):
        b.records.append(_rec("pakiet startowy — ustawienia komendy (pakiet_startowy.json)", None, None, None,
                              "lista działań / liczba zastępów dla rodzaju zdarzenia", "założenie" if "założenie" in (reason or "") else "procedura"))
    if re.search(r"założeni", reason or "") and not any(r.get("typ") == "założenie" for r in b.records):
        b.labels.append("założenie")
    if incident and incident.get("mode") == "exercise":
        b.labels.append("ćwiczenie")
    if any(r.get("typ") == "ćwiczenie" for r in b.records):
        b.labels.append("ćwiczenie")
    b.labels = list(dict.fromkeys(b.labels))
    # stan źródeł danych (z sources.status, cache 60 s)
    st = _status()
    for r in b.records:
        s = st.get(r.get("source_id"))
        if s in ("nieaktualne", "brak"):
            b.stale.append(f"{r['zrodlo']}: {s}")
    b.stale = list(dict.fromkeys(b.stale))
    return b


_ST: dict = {"t": 0, "v": {}}


def _status() -> dict:
    if time.time() - _ST["t"] > 60:
        try:
            from .. import sources
            _ST["v"] = {s["id"]: s["status"] for s in sources.status()["sources"]}
        except Exception:  # noqa: BLE001
            _ST["v"] = {}
        _ST["t"] = time.time()
    return _ST["v"]


def reject(kind: str, params: dict, reason: str | None, why: str, incident_id: int | None, source: str | None, agent: str | None) -> None:
    ensure()
    log.warning("AI: odrzucono propozycję %s (#%s, %s/%s): %s", kind, incident_id, source, agent, why)
    try:
        db.execute("""INSERT INTO ai_rejected (kind, incident_id, source, agent, reason, why, params) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                   (kind, incident_id, source, agent, (reason or "")[:500], why,
                    json.dumps(params, ensure_ascii=False, default=str)[:4000]))
    except Exception as e:  # noqa: BLE001
        log.info("ai_rejected: %s", e)


# ------------------------------------------------------------------ walidator liczb w odpowiedziach czatu
_NUM = re.compile(r"(?<![\w#./:-])(\d+(?:[.,]\d+)?)(?![\w:/-])")
_SKIP = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}|#\s?\d+|^\s*\d+\.\s", re.M)


def _numbers_in(obj, out: set) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        for m in _NUM.finditer(obj):
            out.add(float(m.group(1).replace(",", ".")))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers_in(v, out)
    elif isinstance(obj, list):
        out.add(float(len(obj)))
        for v in obj:
            _numbers_in(v, out)


def unverified_numbers(answer: str, tool_outputs: list[str], context: str = "") -> list[str]:
    """Liczby z odpowiedzi, których nie ma (z dokładnością do zaokrąglenia) w wynikach narzędzi, pytaniu i kontekście.
    Pomijane: daty, godziny, numery zdarzeń (#12), numeracja listy."""
    known: set = set()
    for o in tool_outputs:
        try:
            _numbers_in(json.loads(o), known)
        except (ValueError, TypeError):
            _numbers_in(o, known)
    _numbers_in(context, known)
    text = _SKIP.sub(" ", answer)
    bad = []
    for m in _NUM.finditer(text):
        s = m.group(1)
        x = float(s.replace(",", "."))
        dec = len(s.replace(",", ".").split(".")[1]) if "." in s.replace(",", ".") else 0
        tol = 0.5 * 10 ** -dec + 1e-9
        if not any(abs(x - k) <= tol for k in known):
            bad.append(s)
    return list(dict.fromkeys(bad))
