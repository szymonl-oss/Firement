"""Agent „Dowodzący wstępny” (etap I): pakiet startowy od razu przy nowym zdarzeniu.

Uruchamiany natychmiast po `live.create` (hak `live.CREATE_HOOKS` → `swarm.coordinator.on_new_incident`) i raz na
zdarzenie. Składa pakiet z istniejących modułów — reguły wyboru się nie zmieniają:

1. **siły** — zestaw wg ramowych wytycznych dysponowania (`dispatch_rules.propose`); gdy tabela nie obejmuje zdarzenia
   (np. pożar budynku bez kodu obiektu) — najbliższe zastępy w liczbie z `data/pakiet_startowy.json` (założenie);
2. **strefa wstępna** (`strefa_wstepna`) — pożar lasu / traw: izochrona 1 h z modelu na siatce; substancja z opisu
   (UN, tablica ADR): okrąg + klin z wiatrem i rozpoznanie substancji (bez odległości normatywnych); pozostałe rodzaje:
   promień z pliku założeń. Zawsze z etykietą „wstępna — do weryfikacji KDR”;
3. **plan terenowy** (`routing.plan.observe(force=True)`) — trasy dojazdu, SD i PPS, plan ewakuacji (rysunek), terminy
   ewakuacji przy pożarze;
4. **lista działań** — przypomnienie z listy pkt 16 IzZ dla rodzaju zdarzenia.

Przy poziomie „auto” czynności odwracalne wykonuje sam (z rejestrem skutków, „Cofnij” i oknem potwierdzenia);
przy „propozycje” — wszystko czeka na dyżurnego. Polecenie ewakuacji ludności zawsze czeka na człowieka.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from ... import db, live
from .. import blackboard
from ..agent import Agent, register

log = logging.getLogger(__name__)
CFG = json.loads((Path(__file__).resolve().parents[2] / "data" / "pakiet_startowy.json").read_text(encoding="utf-8"))
UN_RE = re.compile(r"\bUN\s*[-:]?\s*(\d{4})\b", re.I)
ADR_RE = re.compile(r"\b(X?\d{2,3})\s*/\s*(\d{4})\b")        # tablica ADR: numer rozpoznawczy niebezpieczeństwa / UN
FACT = "pakiet"


def _text(inc: dict) -> str:
    r = db.query_rows("SELECT text FROM op_log WHERE incident_id = %s AND kind = 'zgloszenie' ORDER BY id LIMIT 1", (inc["id"],))
    return f"{inc['title']} {r[0]['text'] if r else ''}"


def substance(text: str) -> dict | None:
    """UN i numer Kemlera z opisu zgłoszenia (np. „cysterna 33/1203”, „UN 1965”)."""
    from ... import hazmat
    m = ADR_RE.search(text)
    un, kem = (m.group(2), m.group(1)) if m else (None, None)
    if not un:
        m = UN_RE.search(text)
        un = m.group(1) if m else None
    if not un:
        return None
    info = hazmat.un_info(un) or {}
    if kem and not hazmat.kemler(kem)["valid"]:
        kem = None
    return {"un": un, "kemler": kem or info.get("kemler"), "name": info.get("name"), "known": bool(info)}


def zones(inc: dict, subst: dict | None) -> tuple[list[dict], str]:
    """Strefy wstępne (geometria + etykieta) i podstawa ich wyznaczenia."""
    from ... import hazmat, tactical
    lat, lon = inc["lat"], inc["lon"]
    if subst:
        k = CFG["hazmat_klin"]
        cond = tactical.conditions(inc)
        toward = (float(cond["wind_from"]) + 180) % 360
        r0 = CFG["strefa_wstepna_m"].get("chemiczne", 100)
        return ([{"label": f"strefa wstępna {r0} m — do weryfikacji KDR", "geom": hazmat.circle(lat, lon, r0)},
                 {"label": f"klin z wiatrem {k['m']} m (wstępny) — do weryfikacji KDR",
                  "geom": hazmat.wedge(lat, lon, k["m"], toward, k["deg"])}],
                f"substancja z opisu zgłoszenia (UN {subst['un']}); wiatr z {cond['wind_from']:.0f}° ({cond['source']}); "
                f"promienie: założenie konfiguracyjne komendy, nie odległość normatywna")
    if inc["kind"] in tactical.SPREAD_KINDS:
        from ...analytics.spread import ellipse
        cond = tactical.conditions(inc)
        h = float(CFG.get("pozar_lasu_godz", 1))
        model = tactical.spread_model(inc, cond)
        f = model.feature(h) if model else None
        basis = "model rozprzestrzeniania na siatce (rzeźba, paliwo, wiatr)"
        if f is None:
            f = ellipse(lat, lon, float(cond["isi"]), float(cond["wind_kmh"]), float(cond["wind_from"]), h, cond["landcover"])
            basis = "model eliptyczny (bez danych o paliwie)"
        return ([{"label": f"zasięg ognia za {h:g} h (wstępny) — do weryfikacji KDR", "geom": f["geometry"]}],
                f"{basis}, bez działań gaśniczych — poglądowo")
    r = CFG["strefa_wstepna_m"].get(inc["kind"])
    if not r:
        return [], ""
    return ([{"label": f"strefa wstępna {r} m — do weryfikacji KDR", "geom": hazmat.circle(lat, lon, r)}],
            "promień z pliku założeń komendy (data/pakiet_startowy.json) — nie odległość normatywna")


def _checklist(inc: dict) -> str | None:
    from ... import actions, psp_dict
    codes = actions.CHECKLIST.get(inc["kind"], actions.CHECKLIST["inne"])[:int(CFG.get("lista_dzialan_max", 4))]
    names = psp_dict.D().get("dzialania", {})
    items = [names.get(c, c) for c in codes]
    return ("Pakiet startowy — kolejność pierwszych działań (podpowiedź z listy pkt 16 IzZ, nie norma): "
            + "; ".join(f"{i + 1}) {t}" for i, t in enumerate(items))) if items else None


def package(inc: dict, now: datetime | None = None) -> list[dict]:
    """Pakiet startowy dla zdarzenia (raz). Zwraca utworzone propozycje / czynności."""
    from ... import dispatch_rules
    from ...ai import proposals
    from ...routing import plan
    iid = inc["id"]
    if inc["status"] == "zakończone" or blackboard.get(FACT, incident_id=iid):
        return []
    blackboard.put("wstepny", FACT, {"text": "pakiet startowy w przygotowaniu", "at": datetime.now(timezone.utc).isoformat()},
                   incident_id=iid, ttl_min=24 * 60)
    out: list = []
    # 1. siły
    if not [d for d in live.dispatches(iid) if d["status"] != "zakończony"]:
        p = dispatch_rules.propose(iid, source="pakiet")
        if p:
            out.append(p)
        else:
            sb = CFG["sily_bez_wiersza"]
            n = int(sb.get(inc["kind"], sb["_inne"]))
            for u in live.nearest_units(inc["lat"], inc["lon"], limit=n, mode=inc["mode"]):
                out.append(proposals.create(
                    "dysponowanie", {"unit_id": u["id"], "minutes": u["minutes"]},
                    f"Pakiet startowy: ramowe wytyczne nie obejmują zdarzenia bez doprecyzowania (np. kod obiektu) — "
                    f"na start {n} najbliższe zastępy (założenie komendy); uzupełnij ewidencję, a Dysponent dobierze resztę.",
                    incident_id=iid, source="pakiet", dedup=f"pakiet:{iid}:{u['id']}", ttl_min=20))
    # 2. strefa wstępna (+ rozpoznanie substancji z opisu)
    subst = substance(_text(inc))
    zs, basis = zones(inc, subst)
    if zs:
        out.append(proposals.create(
            "strefa_wstepna", {"incident_id": iid, "zones": zs, "basis": basis, "substance": subst},
            f"Strefa wstępna od razu przy zgłoszeniu: {basis}. KDR weryfikuje ją po rozpoznaniu.",
            incident_id=iid, source="pakiet", dedup=f"strefa0:{iid}", ttl_min=30))
    # 3. plan terenowy: trasy, SD, PPS, plan ewakuacji
    try:
        out += plan.observe(live.get(iid), now=now, force=True)
    except Exception as e:  # noqa: BLE001 — bez grafu drogowego pakiet jest mniejszy, ale nie pada
        log.warning("pakiet #%s: plan terenowy: %s", iid, e)
    # 4. lista działań
    txt = _checklist(inc)
    if txt:
        out.append(proposals.create("przypomnienie", {"text": txt}, "Pakiet startowy: lista działań dla rodzaju zdarzenia.",
                                    incident_id=iid, source="pakiet", dedup=f"pakiet-lista:{iid}", ttl_min=60))
    made = [p for p in out if p]
    auto = [p for p in made if p.get("auto") and p["status"] == "przyjęta"]
    blackboard.put("wstepny", FACT, {"text": f"pakiet startowy: {len(made)} czynności, {len(auto)} wykonane samodzielnie",
                                     "ids": [p["id"] for p in made], "auto": len(auto),
                                     "at": datetime.now(timezone.utc).isoformat()}, incident_id=iid, ttl_min=24 * 60)
    if made:
        from ...ai.team_ai import ai_user
        live.add_log(iid, ai_user(), f"AI: pakiet startowy — {len(made)} czynności: {len(auto)} wykonane samodzielnie "
                     f"(do potwierdzenia, z „Cofnij”), {len(made) - len(auto)} czeka na decyzję.", "ai",
                     {"pakiet": [p["id"] for p in made]}, author_kind="ai", emit=False)
    return made


def run(ctx):
    return package(ctx.inc, ctx.now)


register(Agent("wstepny", "Dowodzący wstępny", "Pakiet startowy przy zgłoszeniu: siły wg wytycznych, strefa wstępna, trasy, "
               "SD/PPS, plan ewakuacji, lista działań — od razu, z „Cofnij”.", "list", "incident", 25, run,
               reads=("wiatr_za_60",), kinds=("dysponowanie_wg", "dysponowanie", "strefa_wstepna", "miejsce_sd",
                                              "miejsce_pps", "plan_ewakuacji", "przypomnienie")))


# ------------------------------------------------------------------ czynność „strefa wstępna”
def _p_check(p: dict) -> str | None:
    r = db.query_rows("SELECT status FROM op_incident WHERE id = %s", (p["incident_id"],))
    if not r or r[0]["status"] == "zakończone":
        return "zdarzenie zakończone"
    if db.query_rows("SELECT 1 FROM op_feature WHERE incident_id = %s AND kind = 'strefa' AND removed_at IS NULL",
                     (p["incident_id"],)):
        return "strefa już wyznaczona"
    return None


def _p_validate(p: dict) -> dict:
    if not p.get("incident_id") or not p.get("zones"):
        raise ValueError("strefa wstępna wymaga zdarzenia i geometrii")
    return p


def _p_title(p: dict) -> str:
    s = p.get("substance") or {}
    return (f"#{p['incident_id']} Strefa wstępna: " + "; ".join(z["label"].split(" — ")[0] for z in p["zones"])
            + (f" · UN {s['un']}" + (f" {s['name']}" if s.get("name") else "") if s else ""))


def _p_execute(p: dict, user, tag: str) -> None:
    from ... import hazmat, tactical
    iid = int(p["incident_id"])
    for z in p["zones"]:
        tactical.add_feature(iid, user, "strefa", z["geom"], z["label"][:80], {"wstepna": True, "basis": p.get("basis")})
    s = p.get("substance")
    if s and not hazmat.get(iid):
        hazmat.set_hazmat(iid, user, un=s["un"], kemler_code=s.get("kemler"), name=s.get("name"),
                          note="z opisu zgłoszenia — do potwierdzenia rozpoznaniem KDR")
    live.add_log(iid, user, f"Strefa wstępna: {p.get('basis')}{tag}", "uwaga", {"strefa_wstepna": True})


def _register() -> None:
    from ...ai import proposals
    proposals.register("strefa_wstepna", "strefa wstępna (do weryfikacji KDR)", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_execute)


_register()


def _on_create(iid: int) -> None:
    from .. import coordinator
    coordinator.on_new_incident(iid)


if _on_create not in live.CREATE_HOOKS:
    live.CREATE_HOOKS.append(_on_create)
