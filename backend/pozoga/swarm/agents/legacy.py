"""Istniejące moduły jako agenci roju (bez przepisywania): każdy dostaje nazwę, rolę i miejsce w takcie,
a jego propozycje — podpis agenta (koordynator ustawia `swarm.agent.CURRENT`)."""
from __future__ import annotations

from ..agent import Agent, register


def _dysponent(ctx):
    from ... import dispatch_rules
    from ...ai import observer
    return observer.check_incident(ctx.inc, rules=(1, 2)) + dispatch_rules.observe(ctx.inc)


def _sytuacja(ctx):
    from ...ai import observer
    return observer.check_incident(ctx.inc, rules=(3, 4))


def _teren(ctx):
    from ...routing import plan
    return plan.observe(ctx.inc, now=ctx.now)


def _hazmat(ctx):
    from ... import hazmat
    return hazmat.observe(ctx.inc)


def _medyk(ctx):
    from ... import casualties
    return casualties.observe(ctx.inc)


def _taktyka(ctx):
    from ... import tactical
    return tactical.check(ctx.inc)


def _zgloszenia(tick):
    from ... import calls
    return calls.observe()["created"]


def _sily(tick):
    from ... import forces_live
    return forces_live.observe()["created"]


register(Agent("zgloszenia", "Zgłoszenia", "Kolejka zgłoszeń masowych: duplikaty, priorytet, przydział do zdarzeń.",
               "phone", "area", 20, _zgloszenia, kinds=("scalenie", "przydzial")))
register(Agent("dysponent", "Dysponent", "Zgłoszenie bez zastępu, braki wg ramowych wytycznych i SGR, luka pokrycia "
               "po zadysponowaniu.", "truck", "incident", 30, _dysponent,
               kinds=("dysponowanie", "dysponowanie_wg", "komunikat")))
register(Agent("teren", "Teren", "Trasy dojazdu i objazdy, plan ewakuacji, terminy ewakuacji z modelu pożaru, miejsce SD "
               "i PPS.", "route", "incident", 40, _teren, reads=("wiatr_za_60", "ogien_za_60"),
               kinds=("trasa", "plan_ewakuacji", "ewakuacja_termin", "miejsce_sd", "miejsce_pps")))
register(Agent("hazmat", "Hazmat", "Strefy zagrożenia chemicznego, klin ewakuacji, obiekty w strefie.", "flask",
               "incident", 50, _hazmat, kinds=("ewakuacja_strefy",)))
register(Agent("medyk", "Medyk", "Poszkodowani (segregacja START), siły ratownictwa medycznego.", "cross", "incident", 55,
               _medyk))
register(Agent("taktyka", "Taktyka", "Rysunek taktyczny: strefy, sektory, ostrzeżenia z analizy stref.", "map",
               "incident", 60, _taktyka))
register(Agent("sily", "Siły i odwody", "Pokrycie rejonów, przesunięcia do pustych remiz, podmiany zastępów po długim "
               "czasie pracy.", "shield", "area", 65, _sily, kinds=("przesuniecie", "podmiana")))
register(Agent("sytuacja", "Sytuacja", "Meldunki (odczyt struktury, etapy zastępów), ostrzeżenia IMGW i wodowskazy w gminie, "
               "cisza meldunkowa.", "radio", "incident", 70, _sytuacja,
               kinds=("etap", "status_zdarzenia", "wpis", "przypomnienie")))
