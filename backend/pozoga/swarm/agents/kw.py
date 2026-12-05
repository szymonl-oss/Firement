"""Koordynator KW (szczebel SK KW PSP): obraz województwa i meldunek zbiorczy co godzinę — samodzielnie (czynność
niskiego ryzyka: wpis do strumienia zespołu obszaru, z „Cofnij”).

Plan sił MILP liczy Optymalizator osobno dla każdego województwa (odwody między KP w województwie, przy poziomie
„auto” wykonywany sam z oknem Cofnij); przesunięcia do pustych remiz proponuje agent Siły (`forces_live`) — spoza
województwa zawsze do decyzji człowieka (`agent.risk`). Koordynator KW składa z tego meldunek: zdarzenia, siły
w akcji, niepokryte potrzeby, komendy bez gotowego zastępu PSP, czynności AI czekające na potwierdzenie.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from ... import db, live
from .. import blackboard as B
from ..agent import Agent, register

log = logging.getLogger(__name__)
EVERY_MIN = 60


def _name(aid: str) -> str:
    from ...api.area import unit
    try:
        return unit(aid).get("short") or unit(aid)["name"]
    except Exception:  # noqa: BLE001
        return aid


def summary(woj: str, incs: list[dict], ctxs: dict, mode: str) -> dict:
    """Obraz województwa: zdarzenia wg statusu i rodzaju, zastępy w akcji, braki wg wytycznych, puste komendy."""
    from ...ai import autonomy
    from .optimizer import _kp_name, _ready_psp, needs
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    units = 0
    short = 0
    for i in incs:
        by_status[i["status"]] = by_status.get(i["status"], 0) + 1
        by_kind[i["kind_label"]] = by_kind.get(i["kind_label"], 0) + 1
        c = ctxs.get(i["id"])
        if c is not None:
            units += len(c.active)
            short += sum(needs(c).values())
    kps = sorted({i["kppsp_id"] for i in incs if i.get("kppsp_id")})
    ready = _ready_psp(kps, mode)
    empty = [_kp_name(k) for k in kps if ready.get(k, 0) == 0]
    un = [r for r in autonomy.unconfirmed(None) if r["incident_id"] in {i["id"] for i in incs}]
    return {"woj": woj, "incidents": len(incs), "by_status": by_status, "by_kind": by_kind, "units": units,
            "short": short, "empty_kp": empty, "unconfirmed": len(un), "mode": mode}


def text(s: dict) -> str:
    kinds = ", ".join(f"{k} {n}" for k, n in sorted(s["by_kind"].items(), key=lambda x: -x[1])[:4])
    st = ", ".join(f"{k} {n}" for k, n in s["by_status"].items())
    return (f"Meldunek zbiorczy SK KW {_name(s['woj'])} (AI{', ćwiczenie' if s['mode'] == 'exercise' else ''}): "
            f"zdarzenia {s['incidents']} ({st}; {kinds}); zastępy w akcji {s['units']}"
            + (f"; niepokryte potrzeby wg wytycznych: {s['short']} poj." if s["short"] else "; potrzeby pokryte")
            + (f"; bez gotowego zastępu PSP: {', '.join(s['empty_kp'])}" if s["empty_kp"] else "")
            + (f"; czynności AI do potwierdzenia: {s['unconfirmed']}" if s["unconfirmed"] else "") + ".")


def observe(tick: dict) -> int:
    from ...ai import proposals
    now = tick.get("now") or datetime.now(timezone.utc)
    incs = [i for i in tick["incidents"] if i["status"] != "zakończone" and i.get("woj_id")]
    made = 0
    for mode, woj in sorted({(i["mode"], i["woj_id"]) for i in incs}):
        group = [i for i in incs if i["mode"] == mode and i["woj_id"] == woj]
        key = f"meldunek_kw_{mode}"
        if B.get(key, area_id=woj):
            continue                        # meldunek z ostatniej godziny jest aktualny
        s = summary(woj, group, tick["ctxs"], mode)
        slot = now.strftime("%Y%m%d%H")
        p = proposals.create("meldunek_zbiorczy", {"area_id": woj, "text": text(s), "summary": s},
                             f"Meldunek co {EVERY_MIN} min z obrazu województwa (zdarzenia, siły, braki, rezerwa KP).",
                             area_id=woj, source="rój", evidence={"summary": s},
                             dedup=f"mkw:{mode}:{woj}:{slot}", ttl_min=EVERY_MIN)
        B.put("kw", key, {"text": s and text(s), "proposal": p and p["id"], "at": now.isoformat()}, area_id=woj,
              ttl_min=EVERY_MIN)
        made += bool(p)
    return made


# ------------------------------------------------------------------ czynność „meldunek zbiorczy” (niskie ryzyko)
def _p_check(p: dict) -> str | None:
    return None


def _p_validate(p: dict) -> dict:
    if not p.get("area_id") or not p.get("text"):
        raise ValueError("meldunek zbiorczy wymaga obszaru i treści")
    return p


def _p_title(p: dict) -> str:
    return p["text"][:160]


def _p_execute(p: dict, user, tag: str) -> None:
    from ... import team
    team.emit("meldunek", p["text"] + tag, p["area_id"], "area", p["area_id"], user)


def _register() -> None:
    from ...ai import proposals
    proposals.register("meldunek_zbiorczy", "meldunek zbiorczy (KW / kraj)", check=_p_check, title=_p_title,
                       validate=_p_validate, execute=_p_execute)


_register()
register(Agent("kw", "Koordynator KW", "Obraz województwa i meldunek zbiorczy SK KW co godzinę; plan sił MILP "
               "województwa (Optymalizator) i odwody między KP (Siły).", "flag", "area", 80, observe,
               reads=("plan_sil",), kinds=("meldunek_zbiorczy",)))
