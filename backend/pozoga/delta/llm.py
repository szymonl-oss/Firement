"""Briefing sytuacyjny: furtka na model językowy (domyślnie wyłączona).

Silnik Delta (`engine.py`) liczy zagrożenia i rekomendacje sam — deterministycznie, z jawnymi progami.
Model językowy, jeśli zostanie włączony, służy WYŁĄCZNIE do redakcji briefingu z gotowych danych
(nie podejmuje decyzji, nie zmienia priorytetów). Brak konfiguracji = briefing z szablonu.

Konfiguracja (zmienne środowiskowe):
* POZOGA_LLM_PROVIDER — `template` (domyślnie) | `anthropic`
* POZOGA_LLM_MODEL    — identyfikator modelu (dla `anthropic` domyślnie claude-opus-5-5)
* ANTHROPIC_API_KEY   — klucz API (tylko dla `anthropic`; SDK `anthropic` instalowane opcjonalnie)

Własnego dostawcę dodaje się przez `register("nazwa", Klasa)` — klasa implementuje `brief(ctx) -> str`.
Dane wysyłane do zewnętrznego API to wyłącznie zagregowane rekomendacje (bez danych osobowych).
"""
from __future__ import annotations

import json
import logging
import os
from typing import Protocol

log = logging.getLogger(__name__)


class Provider(Protocol):
    name: str

    def brief(self, ctx: dict) -> str: ...


class TemplateProvider:
    """Briefing z szablonu — działa zawsze, bez sieci."""
    name = "template"

    def brief(self, ctx: dict) -> str:
        recs, hz = ctx.get("recommendations", []), ctx.get("hazard_summary", [])
        lines = [f"BRIEFING DELTA — {ctx.get('issued')} (horyzont 72 h)" + (f" — {ctx['area']}" if ctx.get("area") else "")]
        if ctx.get("exercise"):
            if ctx["exercise"].startswith("Odtworzenie"):
                lines.append(f"ODTWORZENIE: {ctx['exercise']} — dane archiwalne, nie stan bieżący")
            else:
                lines.append(f"ĆWICZENIE: {ctx['exercise']} — dane syntetyczne, nie stan rzeczywisty")
        lines.append("")
        active = [h for h in hz if h["max_level"] >= 2]
        if not active:
            lines.append("Brak zagrożeń na poziomie umiarkowanym lub wyższym w horyzoncie 72 h.")
        else:
            lines.append("Zagrożenia:")
            for h in sorted(active, key=lambda h: -h["max_level"]):
                lines.append(f"• {h['name']}: {h['level_name']} — {h['cells_2plus']} komórek ≥ umiarkowane, "
                             f"szczyt {h['peak_date']}" + (f"; główne powody: {', '.join(h['top_reasons'][:2])}" if h.get("top_reasons") else ""))
        if ctx.get("warnings"):
            lines += ["", ("Ostrzeżenia IMGW w mocy (cały kraj): " if ctx.get("area") else "Ostrzeżenia IMGW w mocy: ")
                      + "; ".join(ctx["warnings"][:6])]
        if recs:
            lines += ["", f"Rekomendacje ({len(recs)}, najważniejsze):"]
            for r in recs[:8]:
                lines.append(f"{r['rank']}. [{r['kind']}] {r['area_name']}: {r['title']}")
                if r.get("actions"):
                    lines.append(f"   → {r['actions'][0]}")
        if ctx.get("sample_resources"):
            lines += ["", "Uwaga: rejestr sił i środków zawiera dane przykładowe — bilans sprzętu poglądowy."]
        return "\n".join(lines)


class AnthropicProvider:
    """Redakcja briefingu przez Claude (Messages API, oficjalne SDK `anthropic`)."""
    name = "anthropic"
    SYSTEM = ("Jesteś oficerem operacyjnym Państwowej Straży Pożarnej. Na podstawie danych JSON z systemu "
              "analitycznego napisz zwięzły briefing po polsku na odprawę (maks. 250 słów): najpierw 2–3 zdania "
              "o sytuacji, potem lista priorytetowych działań z uzasadnieniem. Używaj wyłącznie faktów z danych, "
              "nie dodawaj nowych liczb ani zaleceń. Jeśli dane zawierają flagę sample_resources, zaznacz, że bilans "
              "sprzętu jest poglądowy. Jeśli pole exercise jest ustawione, zacznij od słowa ĆWICZENIE i nazwy scenariusza.")

    def __init__(self):
        import anthropic  # opcjonalna zależność: pip install anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = os.environ.get("POZOGA_LLM_MODEL", "claude-opus-5-5")

    def brief(self, ctx: dict) -> str:
        payload = {k: ctx.get(k) for k in ("issued", "area", "exercise", "hazard_summary", "warnings", "sample_resources")}
        payload["recommendations"] = [{k: r.get(k) for k in ("rank", "kind", "area_name", "hazard_name", "level_name",
                                                             "date", "title", "actions", "reasons")}
                                      for r in ctx.get("recommendations", [])[:15]]
        r = self.client.beta.messages.create(
            model=self.model, max_tokens=4000, system=self.SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}])
        if r.stop_reason == "refusal":
            raise RuntimeError("model odmówił odpowiedzi")
        text = "".join(b.text for b in r.content if b.type == "text").strip()
        if not text:
            raise RuntimeError("pusta odpowiedź modelu")
        return text


_REGISTRY: dict[str, type] = {"template": TemplateProvider, "anthropic": AnthropicProvider}


def register(name: str, cls: type) -> None:
    _REGISTRY[name] = cls


def provider_name() -> str:
    return os.environ.get("POZOGA_LLM_PROVIDER", "template").strip().lower() or "template"


def briefing(ctx: dict) -> dict:
    """Zwraca {text, provider, fallback}. Każdy błąd dostawcy → szablon (system działa bez LLM)."""
    name = provider_name()
    if name != "template":
        try:
            p = _REGISTRY[name]()
            return {"text": p.brief(ctx), "provider": name, "fallback": False}
        except Exception as e:  # noqa: BLE001 — brak klucza/SDK/sieci nie może zatrzymać briefingu
            log.warning("LLM %s niedostępny (%s) — briefing z szablonu", name, e)
            return {"text": TemplateProvider().brief(ctx), "provider": "template", "fallback": True, "error": str(e)[:200]}
    return {"text": TemplateProvider().brief(ctx), "provider": "template", "fallback": False}
