"""Poszkodowani i KPP w zdarzeniu: segregacja START, medyczne działania ratownicze, przekazanie ZRM.

Bez danych osobowych: poszkodowany ma oznaczenie P1, P2… (jak w pkt 24 IzZ i karcie udzielonej KPP), wiek, płeć i rodzaj
osoby (inna / ratownik / strażak). Nazwiska zostają w dokumentacji medycznej poza systemem.

Z kart liczą się (wg „Zasad ewidencjonowania zdarzeń w SWD PSP” 2024):
* pkt 22 MDR — na terenie akcji, w tym przez strażaków, przekazano jednostkom ochrony zdrowia, ewakuowano ze strefy;
* pkt 23 wypadki z ludźmi — ranni (zabrani przez ZRM albo odmowa zabrania po MCR) i śmiertelni, w podziale
  ratownicy / w tym strażacy / inne osoby / w tym dzieci (< 18 lat);
* pkt 24 — lista P1… z wiekiem, płcią i rodzajem wypadku (R/Ś);
* klasa wielkości MZ (ofiary śmiertelne, osoby zabrane przez ZRM) i dobór wiersza wytycznych (liczba poszkodowanych).

Segregacja START (dorośli): chodzi → zielony; nie oddycha po udrożnieniu dróg oddechowych → czarny; oddech > 30/min,
nawrót kapilarny > 2 s (brak tętna na t. promieniowej) albo niespełnianie prostych poleceń → czerwony; pozostali → żółty.
"""
from __future__ import annotations

from . import auth, db, live, team

COLORS = {"czerwony": "natychmiast (T1)", "żółty": "pilny (T2)", "zielony": "odroczony (T3)", "czarny": "zmarły / bez szans (T4)"}
PERSON = {"inna": "inna osoba", "ratownik": "ratownik (inny niż strażak)", "strazak": "strażak"}
OUTCOME = {"na_miejscu": "pozostał na miejscu", "zrm": "zabrany przez ZRM", "odmowa": "odmowa zabrania po MCR",
           "smierc": "ofiara śmiertelna"}
DDL = """
CREATE TABLE IF NOT EXISTS op_casualty (id bigserial PRIMARY KEY, incident_id bigint NOT NULL REFERENCES op_incident(id),
  code text NOT NULL, color text, person text NOT NULL DEFAULT 'inna', child boolean NOT NULL DEFAULT false, age int, sex text,
  mdr boolean NOT NULL DEFAULT false, mdr_ff boolean NOT NULL DEFAULT false, evacuated boolean NOT NULL DEFAULT false,
  outcome text NOT NULL DEFAULT 'na_miejscu', handed_at timestamptz, note text, created_by int,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE (incident_id, code));
"""
_DONE = False
FIELDS = ("color", "person", "child", "age", "sex", "mdr", "mdr_ff", "evacuated", "outcome", "note")


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        db.execute(DDL)
        _DONE = True


def start(walks: bool, breathes: bool | None = None, breathes_after_airway: bool | None = None, rr_over_30: bool | None = None,
          perfusion_bad: bool | None = None, obeys: bool | None = None) -> dict:
    """Segregacja START: kolor i krok, który zdecydował."""
    if walks:
        return {"color": "zielony", "why": "chodzi samodzielnie"}
    if breathes is False:
        if breathes_after_airway:
            return {"color": "czerwony", "why": "oddycha dopiero po udrożnieniu dróg oddechowych"}
        return {"color": "czarny", "why": "nie oddycha mimo udrożnienia dróg oddechowych"}
    if rr_over_30:
        return {"color": "czerwony", "why": "oddech powyżej 30/min"}
    if perfusion_bad:
        return {"color": "czerwony", "why": "nawrót kapilarny > 2 s / brak tętna na t. promieniowej"}
    if obeys is False:
        return {"color": "czerwony", "why": "nie spełnia prostych poleceń"}
    if obeys is None or breathes is None or rr_over_30 is None or perfusion_bad is None:
        raise ValueError("START: odpowiedz na wszystkie pytania")
    return {"color": "żółty", "why": "nie chodzi, parametry oddechu i krążenia w normie, spełnia polecenia"}


def _row(r: dict) -> dict:
    out = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
    out["color_label"] = COLORS.get(r.get("color") or "", "")
    out["outcome_label"] = OUTCOME.get(r["outcome"], r["outcome"])
    return out


def list_(iid: int) -> list[dict]:
    ensure()
    rows = db.query_rows("SELECT * FROM op_casualty WHERE incident_id = %s ORDER BY id", (iid,))
    return [_row(r) for r in rows]


def _clean(b: dict) -> dict:
    out = {}
    for k, v in b.items():
        if k not in FIELDS:
            raise ValueError(f"nieznane pole: {k}")
        out[k] = v
    if "color" in out and out["color"] not in (None, *COLORS):
        raise ValueError(f"kolor: {', '.join(COLORS)}")
    if "person" in out and out["person"] not in PERSON:
        raise ValueError(f"rodzaj osoby: {', '.join(PERSON)}")
    if "outcome" in out and out["outcome"] not in OUTCOME:
        raise ValueError(f"wynik: {', '.join(OUTCOME)}")
    if "sex" in out and out["sex"] not in (None, "M", "K"):
        raise ValueError("płeć: M albo K")
    if out.get("age") is not None:
        out["age"] = int(out["age"])
        if not 0 <= out["age"] <= 120:
            raise ValueError("wiek 0–120")
        out.setdefault("child", out["age"] < 18)
    if out.get("note"):
        out["note"] = str(out["note"])[:300]
    if out.get("mdr_ff"):
        out["mdr"] = True
    return out


def _summary_text(c: dict) -> str:
    bits = [c["code"]]
    if c.get("color"):
        bits.append(c["color"])
    if c.get("person") != "inna":
        bits.append(PERSON[c["person"]])
    if c.get("child"):
        bits.append("dziecko")
    if c["outcome"] != "na_miejscu":
        bits.append(OUTCOME[c["outcome"]])
    return ", ".join(bits)


def add(iid: int, user: dict | None, body: dict) -> dict:
    """Nowa karta poszkodowanego (oznaczenie P1, P2… kolejno w zdarzeniu)."""
    ensure()
    inc = live.get(iid)
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    b = _clean(dict(body or {}))
    if b.get("color") == "czarny" and "outcome" not in b:
        b["outcome"] = "smierc"
    n = db.query_rows("SELECT count(*) n FROM op_casualty WHERE incident_id = %s", (iid,))[0]["n"] + 1
    cols = ["incident_id", "code", "created_by", *b.keys()]
    r = db.query_rows(f"INSERT INTO op_casualty ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING *",
                      (iid, f"P{n}", (user or {}).get("id"), *b.values()))[0]
    if r["outcome"] in ("zrm", "odmowa"):
        db.execute("UPDATE op_casualty SET handed_at = now() WHERE id = %s", (r["id"],))
    c = _row(r)
    live.add_log(iid, user, f"Poszkodowany {_summary_text(c)}", "uwaga", {"casualty": c["id"]}, emit=False)
    team.emit("incident", f"#{iid} {inc['title']} — poszkodowany {c['code']}" + (f" ({c['color']})" if c.get("color") else ""),
              inc["area_id"], "incident", str(iid), user)
    auth.audit("casualty_add", "incident", str(iid), {"code": c["code"], **b}, inc["area_id"], user=user)
    return c


def update(iid: int, cid: int, user: dict | None, body: dict) -> dict:
    ensure()
    inc = live.get(iid)
    cur = db.query_rows("SELECT * FROM op_casualty WHERE id = %s AND incident_id = %s", (cid, iid))
    if not cur:
        raise LookupError(f"Nie ma poszkodowanego #{cid} w zdarzeniu #{iid}")
    b = _clean(dict(body or {}))
    if not b:
        return _row(cur[0])
    sets = [f"{k} = %s" for k in b]
    if b.get("outcome") in ("zrm", "odmowa") and not cur[0]["handed_at"]:
        sets.append("handed_at = now()")
    r = db.query_rows(f"UPDATE op_casualty SET {', '.join(sets)}, updated_at = now() WHERE id = %s RETURNING *", (*b.values(), cid))[0]
    c = _row(r)
    changed = ", ".join(f"{k}: {v}" for k, v in b.items() if cur[0].get(k) != v)
    if changed:
        live.add_log(iid, user, f"Poszkodowany {c['code']}: {changed}", "uwaga", {"casualty": cid}, emit=False)
        team.emit("incident", f"#{iid} {inc['title']} — {c['code']}: {changed}", inc["area_id"], "incident", str(iid), user)
        auth.audit("casualty_update", "incident", str(iid), {"code": c["code"], **b}, inc["area_id"], user=user)
    return c


def stats(rows: list[dict]) -> dict:
    """Pkt 22–24 IzZ i liczniki segregacji z kart poszkodowanych."""
    dead = [r for r in rows if r["outcome"] == "smierc"]
    injured = [r for r in rows if r["outcome"] in ("zrm", "odmowa")]

    def split(xs):
        resc = [x for x in xs if x["person"] in ("ratownik", "strazak")]
        other = [x for x in xs if x["person"] == "inna"]
        return {"ratownicy": len(resc), "w_tym_strazacy": sum(x["person"] == "strazak" for x in resc),
                "inne": len(other), "w_tym_dzieci": sum(bool(x["child"]) for x in other)}
    return {
        "total": len(rows),
        "colors": {c: sum(r.get("color") == c for r in rows) for c in COLORS},
        "unsorted": sum(not r.get("color") for r in rows),
        "p22": {"na_terenie": sum(bool(r["mdr"]) for r in rows), "w_tym_strazacy": sum(bool(r["mdr_ff"]) for r in rows),
                "przekazano": sum(bool(r["mdr"]) and r["outcome"] in ("zrm", "odmowa") for r in rows),
                "ewakuowano": sum(bool(r["evacuated"]) for r in rows)},
        "p23": {"ranni": split(injured), "smiertelni": split(dead)},
        "p24": [{"code": r["code"], "age": r.get("age"), "sex": r.get("sex"), "rodzaj": "Ś" if r["outcome"] == "smierc" else "R",
                 "person": r["person"]} for r in rows if r["outcome"] in ("zrm", "odmowa", "smierc")],
        "to_hand": [r["code"] for r in rows if r.get("color") in ("czerwony", "żółty") and r["outcome"] == "na_miejscu"],
    }


def auto_params(iid: int, disp: list[dict]) -> dict:
    """Do ewidencji (klasa MZ) i wytycznych dysponowania: ofiary śmiertelne, osoby zabrane przez ZRM, poszkodowani."""
    ensure()
    rows = db.query_rows("SELECT outcome FROM op_casualty WHERE incident_id = %s", (iid,))
    if not rows:
        return {}
    return {"fatalities": sum(r["outcome"] == "smierc" for r in rows) or None,
            "zrm": sum(r["outcome"] in ("zrm", "odmowa") for r in rows) or None,
            "persons": len(rows)}


if auto_params not in live.PSP_AUTO:
    live.PSP_AUTO.append(auto_params)


def observe(inc: dict) -> list[dict]:
    """Obserwator: poszkodowani „czerwoni” nieprzekazani ZRM → przypomnienie (dyspozytor medyczny, liczba ZRM)."""
    from .ai import proposals
    rows = list_(inc["id"])
    red = [r["code"] for r in rows if r.get("color") == "czerwony" and r["outcome"] == "na_miejscu"]
    if not red:
        return []
    s = stats(rows)
    p = proposals.create(
        "przypomnienie", {"text": f"#{inc['id']}: poszkodowani w kolorze czerwonym nieprzekazani ZRM: {', '.join(red)} — potwierdź "
                                  f"z dyspozytorem medycznym liczbę ZRM i wyznaczenie koordynatora MDR (pkt 32 IzZ)."},
        f"Segregacja: czerwony {s['colors']['czerwony']}, żółty {s['colors']['żółty']}, zielony {s['colors']['zielony']}, "
        f"czarny {s['colors']['czarny']}.", incident_id=inc["id"], source="obserwator", evidence=s["colors"],
        dedup=f"red:{inc['id']}:{','.join(red)}", ttl_min=30)
    return [p] if p else []
