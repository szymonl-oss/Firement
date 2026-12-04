"""Informacja ze zdarzenia (IzZ) — pola zgodne z „Zasadami ewidencjonowania zdarzeń w SWD PSP” (2024), pkt 1–36.

To nie jest integracja z SWD-ST: Pożoga przygotowuje szkic IzZ z tego, co już wiadomo o akcji, a człowiek go
uzupełnia i zatwierdza. Każde pole ma pochodzenie:
* „z akcji” — wyliczone z karty zdarzenia: współrzędne, adres, rodzaj i wielkość (ewidencja), czasy (zgłoszenie,
  przybycie pierwszego zastępu, lokalizacja = status „opanowane”, zakończenie), siły (zastępy JRG/OSP, obsada),
  poszkodowani (pkt 22–24 z kart), kod obiektu, powierzchnia;
* „z meldunku (AI)” — odczytane z meldunków na osi czasu (powierzchnia, prądy, woda, straty, KDR) — propozycja;
* „ręcznie” — wpisane przez człowieka (ma pierwszeństwo).

Walidacja: błędy blokują zatwierdzenie (brak rodzaju, kodu obiektu, przyczyny z właściwej listy P/MZ, sposobu zgłoszenia,
czasu zakończenia; UN 1016 w pożarze; przesyłka → przyczyna 33; podejrzenie ładunku ≠ przesyłka UN 0000), ostrzeżenia
nie blokują. Zamknięcie zdarzenia bez zatwierdzonej IzZ zostawia wpis na osi czasu, ale go nie blokuje.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import auth, casualties, db, live, psp_dict, team

DDL = """
CREATE TABLE IF NOT EXISTS op_report (incident_id bigint PRIMARY KEY REFERENCES op_incident(id), fields jsonb NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'szkic', updated_by int, updated_at timestamptz NOT NULL DEFAULT now(),
  approved_by int, approved_at timestamptz, approved_name text);
"""
_DONE = False
PATH = Path(__file__).parent / "data" / "izz_pola.json"        # wspólne z przeglądarką (web/src/live/data)
SPEC = json.loads(PATH.read_text(encoding="utf-8"))
# klucz → (punkt IzZ, etykieta, typ, słownik opcji: nazwa słownika PSP albo słownik wprost | None)
FIELDS: list[tuple] = [(f["k"], f["pkt"], f["label"], f["type"], f.get("opts")) for f in SPEC["pola"]]
KEYS = {f[0]: f for f in FIELDS}
NUM_RX = r"(\d+(?:[.,]\d+)?)"


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        casualties.ensure()
        db.execute(DDL)
        _DONE = True


def _f(x: str) -> float:
    return float(x.replace(",", "."))


def _kdr(seg: str) -> str | None:
    """„kpt. Jan Kowalski. Podano…” → „kpt. Jan Kowalski”: stopnie (mł. bryg., kpt.) i inicjały nie kończą nazwiska."""
    out = []
    for tok in seg.split():
        out.append(tok)
        core = tok.rstrip(".")
        if tok.endswith(".") and len(core) >= 3 and core[:1].isupper():
            break
    s = " ".join(out).rstrip(".").strip()
    if len(s) < 3:
        return None
    # „KDR: autobus na boku…” to treść meldunku, nie kierujący — nazwisko: stopień albo dwa wyrazy wielką literą
    words = [w for w in s.split() if not RANK_RX.fullmatch(w)]
    if RANK_RX.match(s.split()[0]) or (len(words) >= 2 and all(w[:1].isupper() for w in words[:2])):
        return s
    return None


RANK_RX = re.compile(r"(?:st\.|mł\.|sekc\.|str\.|ogn\.|asp\.|sztab\.|kpt\.|bryg\.|nadbryg\.|gen\.|dh\.?|druh)", re.I)


def parse_reports(texts: list[str]) -> dict:
    """Odczyt pól IzZ z meldunków (offline, wyrażenia regularne). Ostatnia wzmianka wygrywa."""
    out: dict = {}
    for t in texts:
        for m in re.finditer(NUM_RX + r"\s*(?:m2|m²|mkw|metr\w* kw\w*)", t, re.I):
            out["p25_m2"] = _f(m.group(1))
        for m in re.finditer(NUM_RX + r"\s*(?:ha|hektar\w*)\b", t, re.I):
            out["p25_ha"] = _f(m.group(1))
        for m in re.finditer(r"(\d+)\s*prąd\w*\s*(wody|piany|proszku|gaśnicz\w*)?", t, re.I):
            kind = (m.group(2) or "wody").lower()
            key = {"piany": "p19_prady_piany", "proszku": "p19_prady_proszku"}.get(kind, "p19_prady_wody")
            out[key] = int(m.group(1))
        for m in re.finditer(r"(?:zużyto|podano)?\s*" + NUM_RX + r"\s*(?:m3|m³)\s*wody", t, re.I):
            out["p19_woda_m3"] = _f(m.group(1))
        for m in re.finditer(r"strat\w*\D{0,25}?" + NUM_RX + r"\s*(tys|mln)", t, re.I):
            out["p27_straty"] = _f(m.group(1)) * (1000 if m.group(2).lower() == "mln" else 1)
        for m in re.finditer(r"uratowan\w*\s*mieni\w*\D{0,25}?" + NUM_RX + r"\s*(tys|mln)", t, re.I):
            out["p28_uratowane"] = _f(m.group(1)) * (1000 if m.group(2).lower() == "mln" else 1)
        for m in re.finditer(r"\bKDR\b\s*[:\-–]?\s*([^,;\n]{3,80})", t):
            kdr = _kdr(m.group(1))
            if kdr:
                out["p31_kdr"] = kdr
        if re.search(r"hydrant", t, re.I):
            out["p19_hydranty"] = True
        if re.search(r"\bwybuch|eksplozj", t, re.I):
            out["p21_wybuchy"] = True
    return out


def _forces(disp: list[dict]) -> dict:
    """Pkt 14: zastępy (1 pojazd na zastęp — uproszczenie) i obsada wg rejestru."""
    ids = [d["unit_id"] for d in disp]
    ksrg = {r["id"]: bool(r["ksrg"]) for r in db.query_rows("SELECT id, ksrg FROM ops_unit WHERE id = ANY(%s)", (ids,))} if ids else {}
    out = {k: 0 for k in ("p14_jrg_poj", "p14_jrg_os", "p14_ospk_poj", "p14_ospk_os", "p14_ospi_poj", "p14_ospi_os")}
    for d in disp:
        g = "jrg" if d.get("unit_kind") == "PSP" else "ospk" if ksrg.get(d["unit_id"]) else "ospi"
        out[f"p14_{g}_poj"] += 1
        out[f"p14_{g}_os"] += int(d.get("staff") or 0)
    return out


def auto(iid: int) -> tuple[dict, dict]:
    """Wartości wyliczone (z akcji i z meldunków) oraz ich pochodzenie."""
    d = live.detail(iid)
    e = d.get("ewid") or {}
    p = {**(e.get("auto") or {}), **(e.get("params") or {})}
    disp = d["dispatches"]
    log = d["log"]
    val, org = {}, {}

    def put(k, v, o="z akcji"):
        if v not in (None, "", [], {}):
            val[k], org[k] = v, o
    put("p2_coords", f"{d['lat']:.5f}, {d['lon']:.5f}")
    put("p4_rodzaj", e.get("label"))
    put("p4_wielkosc", (e.get("size") or {}).get("class") and f"{e['size']['class']} — {e['size']['why']}")
    put("p5_miejsce", d.get("address") or d.get("title"))
    put("p8_kod", p.get("object_code") and f"{p['object_code']} — {psp_dict.D()['obiekty'].get(p['object_code'], '')}")
    put("p10_zgloszono", d["created_at"])
    put("p10_przybycie", min((x["onscene_at"] for x in disp if x.get("onscene_at")), default=None))
    put("p10_lokalizacja", next((l["at"] for l in log if l["kind"] == "status" and "→ opanowane" in l["text"]), None))
    put("p10_zakonczenie", d.get("closed_at"))
    if disp:
        for k, v in _forces(disp).items():
            put(k, v)
    cas = casualties.list_(iid)
    if cas:
        s = casualties.stats(cas)
        put("p22", s["p22"])
        put("p23", s["p23"])
        put("p24", s["p24"])
    from . import actions, hazmat
    put("p16_dzialania", sorted((a["code"] for a in actions.done(iid)), key=int), "z listy działań")
    sp = actions.SPECIAL.get(d["kind"])
    put("p18_miejsce", sp and sp[0], "z rodzaju zdarzenia")
    hz = hazmat.get(iid) or {}
    put("p20_un", hz.get("un"), "z rozpoznania (hazmat)")
    put("p25_m2", p.get("area_m2"))
    put("p25_ha", p.get("area_ha"))
    put("p19_prady_wody", p.get("streams"))
    for k, v in parse_reports([l["text"] for l in log if l["author_kind"] == "human" and l["kind"] in ("meldunek", "zgloszenie")]).items():
        if k not in val:
            put(k, v, "z meldunku (AI)")
    notes = [f"{l['at'][11:16]} {l['text']}" for l in log if l["kind"] in ("meldunek",) and l["author_kind"] == "human"]
    put("p33_opis", "\n".join(notes[:40]), "z osi czasu")
    return val, org


def _report_row(iid: int) -> dict:
    r = db.query_rows("SELECT * FROM op_report WHERE incident_id = %s", (iid,))
    return r[0] if r else {"incident_id": iid, "fields": {}, "status": "szkic", "approved_at": None, "approved_name": None,
                           "updated_at": None}


def validate(inc: dict, ewid: dict, wym: dict | None, values: dict) -> tuple[list[str], list[str]]:
    cat = ewid.get("category")
    err, warn = [], []
    if not cat:
        err.append("pkt 4: brak rodzaju zdarzenia")
    if cat in ("P", "MZ"):
        if not values.get("p8_kod"):
            err.append("pkt 8: brak kodu obiektu (ustaw w „Rodzaj i wielkość”)")
        code = values.get("p29_przyczyna")
        if not code:
            err.append("pkt 29: brak kodu przypuszczalnej przyczyny")
        elif code not in psp_dict.D()["przyczyny"][cat]:
            err.append(f"pkt 29: kod {code} nie jest na liście przyczyn dla {'pożarów' if cat == 'P' else 'miejscowych zagrożeń'}")
        if not values.get("p29_opis"):
            warn.append("pkt 29: opis przyczyny musi być spójny z kodem — uzupełnij")
    if cat == "AF" and values.get("p16_dzialania"):
        warn.append("AF: alarm fałszywy z zasady nie wymaga działań ratowniczych — sprawdź pkt 16 i rodzaj zdarzenia")
    if not values.get("p13_zgloszono"):
        err.append("pkt 13: zaznacz sposób zgłoszenia")
    if not values.get("p10_zakonczenie"):
        err.append("pkt 10: brak czasu zakończenia działań (zakończ zdarzenie albo wpisz czas)")
    un = str(values.get("p20_un") or "").strip()
    if un:
        if not re.fullmatch(r"\d{4}", un):
            err.append("pkt 20: numer UN to 4 cyfry")
        if cat == "P" and un == "1016":
            err.append("pkt 20: w pożarach nie oznacza się tlenku węgla (UN 1016) — tylko w MZ")
    row = ((wym or {}).get("row") or {}).get("id")
    if row == "MZ-5.2" and values.get("p29_przyczyna") not in (None, "33"):
        err.append("pkt 29: niezidentyfikowana przesyłka → przyczyna 33")
    if row == "MZ-5.2" and not un:
        warn.append("pkt 20: przesyłka — do czasu wyników analizy wpisz 0000")
    if row == "MZ-5.3" and un == "0000":
        err.append("pkt 20: podejrzenie podłożenia ładunku nie jest przesyłką — bez UN 0000")
    if inc.get("dispatches_n") and not values.get("p31_kdr"):
        warn.append("pkt 31: wpisz kierującego działaniami")
    if values.get("p23") and any(x.get("age") is None for x in values.get("p24") or []):
        warn.append("pkt 24: uzupełnij wiek i płeć poszkodowanych (karty P1…)")
    if cat == "P" and not (values.get("p25_m2") or values.get("p25_ha")):
        warn.append("pkt 25: podaj powierzchnię spaloną (m² albo ha)")
    if not values.get("p33_opis"):
        warn.append("pkt 33: brak danych opisowych")
    return err, warn


def get(iid: int) -> dict:
    """IzZ: pola (ręczne > z meldunku > z akcji), pochodzenie, walidacja, stan."""
    ensure()
    d = live.detail(iid)
    rep = _report_row(iid)
    manual = dict(rep["fields"] or {})
    a, org = auto(iid)
    values = {**a, **{k: v for k, v in manual.items() if v not in (None, "", [])}}
    origin = {**org, **{k: "ręcznie" for k, v in manual.items() if v not in (None, "", [])}}
    if rep.get("approved_name"):
        values["p36_sporzadzil"], origin["p36_sporzadzil"] = rep["approved_name"], "zatwierdzenie"
    err, warn = validate({**d, "dispatches_n": len(d["dispatches"])}, d.get("ewid") or {}, d.get("wym"), values)
    return {"incident_id": iid, "status": rep["status"], "values": values, "origin": origin, "manual": manual,
            "errors": err, "warnings": warn, "category": (d.get("ewid") or {}).get("category"),
            "approved_at": rep["approved_at"].isoformat() if hasattr(rep.get("approved_at"), "isoformat") else rep.get("approved_at"),
            "updated_at": rep["updated_at"].isoformat() if hasattr(rep.get("updated_at"), "isoformat") else rep.get("updated_at"),
            "title": d["title"], "kind_label": d["kind_label"]}


def _coerce(k: str, v):
    if k not in KEYS:
        raise ValueError(f"nieznane pole IzZ: {k}")
    typ, opts = KEYS[k][3], KEYS[k][4]
    if v in (None, ""):
        return None
    if typ == "auto":
        raise ValueError(f"pole {k} wylicza się z akcji (pkt {KEYS[k][1]})")
    if typ == "num":
        x = float(str(v).replace(",", "."))
        if x < 0:
            raise ValueError(f"{KEYS[k][2]}: wartość ujemna")
        return x
    if typ == "bool":
        return bool(v)
    if typ == "multi":
        vals = [str(x) for x in (v if isinstance(v, list) else [v])]
        bad = [x for x in vals if x not in psp_dict.D()[opts]]
        if bad:
            raise ValueError(f"{KEYS[k][2]}: nieznane kody {', '.join(bad)}")
        return vals
    if typ == "select" and isinstance(opts, dict) and str(v) not in opts:
        raise ValueError(f"{KEYS[k][2]}: {', '.join(opts)}")
    return str(v)[:4000]


def save(iid: int, user: dict | None, fields: dict) -> dict:
    """Zmiana pól ręcznych (szkic). Zmiana zatwierdzonej IzZ cofa ją do szkicu."""
    ensure()
    inc = live.get(iid)
    rep = _report_row(iid)
    cur = dict(rep["fields"] or {})
    for k, v in (fields or {}).items():
        x = _coerce(k, v)
        if x is None:
            cur.pop(k, None)
        else:
            cur[k] = x
    was = rep["status"]
    db.execute("""INSERT INTO op_report (incident_id, fields, status, updated_by) VALUES (%s, %s::jsonb, 'szkic', %s)
                  ON CONFLICT (incident_id) DO UPDATE SET fields = EXCLUDED.fields, status = 'szkic', updated_by = EXCLUDED.updated_by,
                    updated_at = now(), approved_by = NULL, approved_at = NULL, approved_name = NULL""",
               (iid, json.dumps(cur, ensure_ascii=False), (user or {}).get("id")))
    if was == "zatwierdzona":
        live.add_log(iid, user, "IzZ: zmieniono zatwierdzoną informację — wraca do szkicu", "uwaga", emit=False)
    auth.audit("report_save", "incident", str(iid), {"fields": list((fields or {}).keys())}, inc["area_id"], user=user)
    return get(iid)


def approve(iid: int, user: dict | None) -> dict:
    ensure()
    inc = live.get(iid)
    r = get(iid)
    if r["errors"]:
        raise ValueError("IzZ ma błędy: " + "; ".join(r["errors"]))
    who = auth.signature(user) or "system"
    db.execute("""INSERT INTO op_report (incident_id, fields, status, updated_by, approved_by, approved_at, approved_name)
                  VALUES (%s, '{}'::jsonb, 'zatwierdzona', %s, %s, now(), %s)
                  ON CONFLICT (incident_id) DO UPDATE SET status = 'zatwierdzona', approved_by = EXCLUDED.approved_by,
                    approved_at = now(), approved_name = EXCLUDED.approved_name""",
               (iid, (user or {}).get("id"), (user or {}).get("id"), who))
    live.add_log(iid, user, f"IzZ zatwierdzona ({who})" + (f"; ostrzeżenia: {len(r['warnings'])}" if r["warnings"] else ""),
                 "uwaga", emit=False)
    team.emit("incident", f"#{iid} {inc['title']} — IzZ zatwierdzona ({who})", inc["area_id"], "incident", str(iid), user)
    auth.audit("report_approve", "incident", str(iid), {"warnings": r["warnings"], "values": r["values"]}, inc["area_id"], user=user)
    return get(iid)


def export_rows(r: dict) -> list[dict]:
    """IzZ jako wiersze (pkt, pole, wartość, pochodzenie) — do CSV i wydruku."""
    out = []
    D = psp_dict.D()
    for k, pkt, label, typ, opts in FIELDS:
        v = r["values"].get(k)
        if v in (None, "", []):
            continue
        if typ == "multi":
            v = "; ".join(f"{x} {D[opts].get(x, '')}" for x in v)
        elif typ == "select" and opts == "przyczyny":
            v = f"{v} {D['przyczyny'].get(r['category'] or '', {}).get(v, '')}"
        elif typ == "select":
            v = opts.get(v, v)
        elif isinstance(v, (dict, list)):
            v = json.dumps(v, ensure_ascii=False)
        elif typ == "bool":
            v = "tak" if v else "nie"
        out.append({"pkt": pkt, "pole": label, "wartosc": str(v), "pochodzenie": r["origin"].get(k, "")})
    return out


def on_close(iid: int, user: dict | None) -> None:
    """Zamknięcie zdarzenia bez zatwierdzonej IzZ — przypomnienie na osi czasu (nie blokuje)."""
    try:
        ensure()
        if _report_row(iid)["status"] != "zatwierdzona":
            live.add_log(iid, None, "Przypomnienie: Informacja ze zdarzenia nie jest zatwierdzona — uzupełnij i zatwierdź IzZ.",
                         "uwaga", author_kind="system", emit=False)
    except Exception:  # noqa: BLE001 — przypomnienie nie może zablokować zamknięcia
        pass


if on_close not in live.CLOSE_HOOKS:
    live.CLOSE_HOOKS.append(on_close)
