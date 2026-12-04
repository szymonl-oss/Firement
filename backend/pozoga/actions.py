"""Lista działań ratowniczych w zdarzeniu (pkt 16 IzZ) i podpowiedzi dla działań specjalistycznych.

* Lista kontrolna to podzbiór 44 rodzajów działań z pkt 16 „Zasad ewidencjonowania zdarzeń w SWD PSP” dobrany do
  rodzaju zdarzenia — podpowiedź kolejności pracy, nie norma. Można odhaczyć każde działanie ze słownika.
* Odhaczenie zapisuje się w osi czasu i wypełnia pkt 16 IzZ („z listy działań”).
* Podpowiedzi specjalistyczne: grupy SGR wg rodzaju (z wytycznych dysponowania), miejsce działań z pkt 18 i — przy
  powodzi / podtopieniu — pompy i agregaty w wolnych zastępach w pobliżu (z rejestru sił).
"""
from __future__ import annotations

from . import auth, db, live, psp_dict, team

CHECKLIST = {
    "pozar_budynku": ["10", "4", "6", "1", "2", "3", "18", "19", "31"],
    "pozar_lasu": ["10", "1", "2", "28", "29", "31", "30", "6"],
    "mz_drogowe": ["10", "4", "12", "15", "25", "22", "24", "36", "40", "42"],
    "podtopienie": ["10", "27", "8", "6", "32", "33"],
    "wichura": ["10", "29", "15", "14", "4", "6"],
    "chemiczne": ["10", "20", "21", "6", "25", "23", "22", "24", "26"],
    "co_gaz": ["10", "20", "21", "18", "19", "6", "37"],
    "budowlane": ["10", "21", "4", "16", "17", "14", "13", "6", "44"],
    "woda_lod": ["10", "4", "9", "40", "37", "44"],
    "poszukiwania": ["44", "10", "9", "42"],
    "medyczne": ["4", "34", "35", "36", "37", "38", "39", "40", "41", "42"],
    "cbrne": ["10", "20", "21", "6", "22", "24"],
    "inne": ["10"],
}
# rodzaj → (miejsce działań pkt 18, grupy specjalistyczne, podpowiedź)
SPECIAL = {
    "woda_lod": (["8"], ["SGRW-N"], "Działania na wodzie / lodzie: sprzęt pływający, asekuracja ratowników, SGRW-N przy nurkowaniu."),
    "budowlane": (["10"], ["SGPR"], "Katastrofa budowlana: rozpoznanie konstrukcji, SGPR (psy, sprzęt detekcyjny), podpory i stemple."),
    "poszukiwania": ([], ["SGPR"], "Poszukiwania: sektory wokół LKP na mapie taktycznej, przydział zastępów / psów / dronów."),
    "chemiczne": ([], ["SGRChem"], "Substancja niebezpieczna: rozpoznanie (UN, Kemler), strefy od KDR, SGRChem."),
    "cbrne": ([], ["SGRChem"], "CBRNE: nie dysponować OSP (wytyczne), strefy od KDR, dekontaminacja."),
    "co_gaz": ([], [], "Tlenek węgla / gaz: pomiary (UN 1016 tylko po potwierdzeniu), przewietrzanie, odcięcie mediów."),
    "podtopienie": ([], [], "Powódź / podtopienie: umacnianie wałów, wypompowywanie, woda dla ludności — pompy i agregaty poniżej."),
}
DDL = """
CREATE TABLE IF NOT EXISTS op_action (incident_id bigint NOT NULL REFERENCES op_incident(id), code text NOT NULL,
  done_at timestamptz NOT NULL DEFAULT now(), done_by int, PRIMARY KEY (incident_id, code));
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        db.execute(DDL)
        _DONE = True


def done(iid: int) -> list[dict]:
    ensure()
    rows = db.query_rows("""SELECT a.code, a.done_at, u.display_name author FROM op_action a LEFT JOIN app_user u ON u.id = a.done_by
                            WHERE a.incident_id = %s ORDER BY a.done_at""", (iid,))
    return [{"code": r["code"], "at": r["done_at"].isoformat(), "author": r["author"]} for r in rows]


def toggle(iid: int, user: dict | None, code: str, on: bool) -> list[dict]:
    ensure()
    inc = live.get(iid)
    names = psp_dict.D()["dzialania"]
    if code not in names:
        raise ValueError("nieznany kod działania (pkt 16)")
    if inc["status"] == "zakończone":
        raise ValueError("Zdarzenie jest zakończone")
    if on:
        r = db.query_rows("""INSERT INTO op_action (incident_id, code, done_by) VALUES (%s, %s, %s)
                             ON CONFLICT DO NOTHING RETURNING code""", (iid, code, (user or {}).get("id")))
    else:
        r = db.query_rows("DELETE FROM op_action WHERE incident_id = %s AND code = %s RETURNING code", (iid, code))
    if r:
        txt = f"Działanie (pkt 16) {code}. {names[code]}" + ("" if on else " — cofnięto")
        live.add_log(iid, user, txt, "uwaga", {"action": code, "on": on}, emit=False)
        team.emit("incident", f"#{iid} {inc['title']} — {txt}", inc["area_id"], "incident", str(iid), user)
        auth.audit("incident_action", "incident", str(iid), {"code": code, "on": on}, inc["area_id"], user=user)
    return done(iid)


def pumps(inc: dict) -> dict:
    """Pompy (PNP) i agregaty (AGR) w wolnych zastępach najbliżej zdarzenia — z rejestru sił."""
    units = live.nearest_units(inc["lat"], inc["lon"], limit=25, mode=inc.get("mode") or "real")
    items = []
    for u in units:
        eq = u.get("equipment") or {}
        p, a = int(eq.get("PNP") or 0), int(eq.get("AGR") or 0)
        if p or a:
            items.append({"id": u["id"], "name": u["name"], "minutes": u.get("minutes"), "PNP": p, "AGR": a})
    return {"PNP": sum(i["PNP"] for i in items), "AGR": sum(i["AGR"] for i in items), "units": items[:8],
            "note": "wolne zastępy z najkrótszym dojazdem (25 najbliższych), sprzęt wg rejestru"}


def block(inc: dict) -> dict:
    """Lista działań i podpowiedzi do karty zdarzenia."""
    sp = SPECIAL.get(inc["kind"])
    out = {"done": done(inc["id"]), "suggested": CHECKLIST.get(inc["kind"], CHECKLIST["inne"]),
           "special": None}
    if sp:
        out["special"] = {"p18": sp[0], "groups": sp[1], "hint": sp[2]}
        if inc["kind"] == "podtopienie" and inc["status"] != "zakończone":
            try:
                out["special"]["pumps"] = pumps(inc)
            except Exception:  # noqa: BLE001 — rejestr bez grafu dojazdów: bez zestawienia pomp
                pass
    return out
