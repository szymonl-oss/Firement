"""Agent roju: kto (id, nazwa, rola), co obserwuje (zakres: zdarzenie / obszar), w jakiej kolejności w takcie.

Agenci nie wykonują działań operacyjnych — tworzą PROPOZYCJE (`ai.proposals.create`), a ich wiedza trafia na wspólną
tablicę (`swarm.blackboard`). Kto zaproponował, zapisuje się sam: koordynator ustawia `CURRENT` na czas pracy agenta,
a `proposals.create` czyta go do kolumny `ai_proposal.agent` (istniejące moduły bez przepisywania).

Ryzyko czynności:
* `low` — wpis do dziennika, przypomnienie: przy poziomie „auto” wykonywane od razu, z „Cofnij” (przekreślenie wpisu);
* `ops` — wszystko, co rusza siły, trasy, strefy i ewakuację: zawsze propozycja do decyzji człowieka.

Priorytet propozycji (przy limicie na zdarzenie ważniejsza wypycha najmniej ważną oczekującą): życie ludzi >
bezpieczeństwo ratowników > rozwój zdarzenia > logistyka > dokumentacja.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable

CURRENT: ContextVar[str | None] = ContextVar("swarm_agent", default=None)
SKIPS: ContextVar[list | None] = ContextVar("swarm_skips", default=None)   # pominięte propozycje (do śladu taktu)

LOW = {"wpis", "przypomnienie"}
LEVELS = ("auto", "propose", "off")
LEVEL_LABEL = {"auto": "autopilot niskiego ryzyka", "propose": "tylko propozycje", "off": "wyłączony"}

# klasa celu → priorytet (wyżej = ważniejsze)
PRIORITY = {
    # życie ludzi
    "ewakuacja_termin": 100, "plan_ewakuacji": 95, "ewakuacja_strefy": 95, "dysponowanie_plan": 92,
    "dysponowanie": 90, "dysponowanie_wg": 90,
    # bezpieczeństwo ratowników
    "trasa": 85, "podmiana": 82, "korekta_miejsca": 80,
    # rozwój zdarzenia
    "punkt_wody": 75, "zaopatrzenie_wodne": 75, "miejsce_sd": 62, "miejsce_pps": 60,
    # logistyka
    "przesuniecie": 55, "etap": 50, "status_zdarzenia": 50, "przydzial": 45, "scalenie": 40,
    # dokumentacja
    "komunikat": 25, "wpis": 20, "przypomnienie": 20,
}
# kto „ma” rodzaj propozycji, gdy powstała poza taktem roju (meldunek, nagranie ćwiczenia, ręczne „przelicz”)
KIND_OWNER = {
    "dysponowanie": "dysponent", "dysponowanie_wg": "dysponent", "dysponowanie_plan": "optymalizator",
    "trasa": "teren", "plan_ewakuacji": "teren", "ewakuacja_termin": "teren", "miejsce_sd": "teren", "miejsce_pps": "teren",
    "przesuniecie": "sily", "podmiana": "sily", "scalenie": "zgloszenia", "przydzial": "zgloszenia",
    "ewakuacja_strefy": "hazmat", "punkt_wody": "woda", "zaopatrzenie_wodne": "woda",
    "etap": "sytuacja", "status_zdarzenia": "sytuacja", "wpis": "sytuacja", "przypomnienie": "sytuacja",
    "komunikat": "dysponent", "korekta_miejsca": "krytyk",
}


def priority(kind: str) -> int:
    return PRIORITY.get(kind, 30)


def risk(kind: str) -> str:
    return "low" if kind in LOW else "ops"


@dataclass
class Agent:
    id: str
    name: str
    role: str                       # jedno zdanie: za co odpowiada
    icon: str                       # nazwa ikony w UI
    scope: str                      # "incident" — wołany dla każdego otwartego zdarzenia; "area" — raz na takt
    order: int                      # kolejność w takcie (percepcja < planiści < krytyk)
    run: Callable                   # incident: run(ctx) ; area: run(tick) — zwraca listę propozycji albo liczbę
    reads: tuple = ()               # fakty innych agentów, z których korzysta (do opisu w UI)
    kinds: tuple = field(default_factory=tuple)   # rodzaje propozycji, które tworzy

    def card(self) -> dict:
        return {"id": self.id, "name": self.name, "role": self.role, "icon": self.icon, "scope": self.scope,
                "order": self.order, "reads": list(self.reads), "kinds": list(self.kinds)}


REGISTRY: dict[str, Agent] = {}


def register(a: Agent) -> Agent:
    REGISTRY[a.id] = a
    return a


def ordered() -> list[Agent]:
    from . import agents  # noqa: F401 — rejestracja agentów
    return sorted(REGISTRY.values(), key=lambda a: (a.order, a.id))


def name_of(aid: str | None) -> str | None:
    if not aid:
        return None
    from . import agents  # noqa: F401
    a = REGISTRY.get(aid)
    return a.name if a else ("Asystent (czat)" if aid == "asystent" else aid)


@contextmanager
def acting(agent_id: str):
    tok = CURRENT.set(agent_id)
    try:
        yield
    finally:
        CURRENT.reset(tok)
