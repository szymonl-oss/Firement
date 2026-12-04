"""Prewencja: karty operacyjne obiektów i czynności kontrolno-rozpoznawcze.

* `op_object` — karta obiektu: kod obiektu (pkt 8 IzZ, 1xx–8xx), kondygnacje, wysokość, liczba osób, kategoria ZL / PM,
  drogi pożarowe, hydranty, przyłącza, wyłączniki prądu i gazu, substancje (nr UN), zagrożenia, telefony dyżurne
  (funkcja, nie osoba), notatki. Kandydaci z OSM (szkoły, szpitale, DPS, przedszkola) i z rejestru Seveso trafiają
  jako „do weryfikacji” — kartę potwierdza człowiek.
* `op_inspection` — czynności kontrolno-rozpoznawcze (rozporządzenie MSWiA z 24.10.2005, Dz.U. 2023 poz. 1493):
  plan, data, zakres, nieprawidłowości z terminem usunięcia, kontrola sprawdzająca; „terminy upływające”.
* Zdarzenie do 75 m od karty: karta w karcie zdarzenia (zagrożenia, hydranty, drogi), kod obiektu i kondygnacje
  zasilają wybór wiersza wytycznych dysponowania (PSP_AUTO) i pkt 8 IzZ.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from . import auth, db, live, psp_dict

STATUS = ("zweryfikowana", "do weryfikacji")
ZL = ("ZL I", "ZL II", "ZL III", "ZL IV", "ZL V")
INSP_KIND = ("planowa", "sprawdzająca", "doraźna")
INSP_STATUS = ("zaplanowana", "przeprowadzona", "zakończona")
NEAR_M = 75
DUE_DAYS = 30
CANDIDATES = {"szpital": "103", "dps": "103", "szkola": "102", "przedszkole": "102", "seveso_zdr": None, "seveso_zzr": None}
TEXT = ("name", "address", "access", "hydrants", "connections", "cutoffs", "hazards", "notes")
DDL = """
CREATE TABLE IF NOT EXISTS op_object (id bigserial PRIMARY KEY, name text NOT NULL, address text, lat double precision NOT NULL,
  lon double precision NOT NULL, area_id text, kppsp_id text, woj_id text, object_code text, floors int, height_m real, persons int,
  zl text, pm boolean NOT NULL DEFAULT false, access text, hydrants text, connections text, cutoffs text, substances text[] NOT NULL DEFAULT '{}',
  hazards text, phones jsonb NOT NULL DEFAULT '[]', notes text, status text NOT NULL DEFAULT 'zweryfikowana', source text,
  source_id text UNIQUE, created_by int, created_at timestamptz NOT NULL DEFAULT now(), updated_by int,
  updated_at timestamptz NOT NULL DEFAULT now(), removed_at timestamptz);
CREATE INDEX IF NOT EXISTS op_object_area ON op_object (kppsp_id, area_id);
CREATE TABLE IF NOT EXISTS op_inspection (id bigserial PRIMARY KEY, object_id bigint NOT NULL REFERENCES op_object(id),
  kind text NOT NULL DEFAULT 'planowa', planned date, done date, scope text, status text NOT NULL DEFAULT 'zaplanowana',
  findings jsonb NOT NULL DEFAULT '[]', parent_id bigint, created_by int, created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now());
"""
_DONE = False


def ensure() -> None:
    global _DONE
    if not _DONE:
        live.ensure()
        db.execute(DDL)
        _DONE = True


def _iso(r: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


def _scope(area_id: str | None, alias: str = "o") -> tuple[str, tuple]:
    if not area_id or area_id == "pl":
        return "", ()
    return f" AND (%s IN ({alias}.area_id, {alias}.kppsp_id, {alias}.woj_id))", (area_id,)


# ------------------------------------------------------------------ karty
def _clean(b: dict, partial: bool = False) -> dict:
    out = {}
    for k in TEXT:
        if k in b:
            v = (b[k] or "").strip()
            out[k] = v[:2000] or None
    if not partial and not out.get("name"):
        raise ValueError("nazwa obiektu jest wymagana")
    if "object_code" in b:
        c = (b["object_code"] or "").strip() or None
        if c and c not in psp_dict.D()["obiekty"]:
            raise ValueError("kod obiektu: wg słownika pkt 8 (np. 102 oświata, 103 służba zdrowia)")
        out["object_code"] = c
    for k, lo, hi in (("floors", 0, 200), ("persons", 0, 100000)):
        if k in b:
            v = b[k]
            if v not in (None, "") and not lo <= int(v) <= hi:
                raise ValueError(f"{k}: {lo}–{hi}")
            out[k] = int(v) if v not in (None, "") else None
    if "height_m" in b:
        v = b["height_m"]
        if v not in (None, "") and not 0 <= float(v) <= 1000:
            raise ValueError("wysokość 0–1000 m")
        out["height_m"] = float(v) if v not in (None, "") else None
    if "zl" in b:
        if b["zl"] and b["zl"] not in ZL:
            raise ValueError(f"kategoria ZL: {', '.join(ZL)}")
        out["zl"] = b["zl"] or None
    if "pm" in b:
        out["pm"] = bool(b["pm"])
    if "substances" in b:
        subs = [str(x).strip() for x in (b["substances"] or []) if str(x).strip()]
        bad = [x for x in subs if not re.fullmatch(r"\d{4}", x)]
        if bad:
            raise ValueError(f"nr UN: 4 cyfry ({', '.join(bad)})")
        out["substances"] = subs
    if "phones" in b:
        ph = []
        for x in b["phones"] or []:
            fn, num = (x.get("function") or "").strip()[:60], (x.get("phone") or "").strip()
            if not fn or not num:
                continue
            if not re.fullmatch(r"[+\d][\d \-]{5,18}", num):
                raise ValueError(f"telefon „{num}”: cyfry, spacje, myślniki, opcjonalnie +")
            ph.append({"function": fn, "phone": num})
        out["phones"] = ph
    if "status" in b:
        if b["status"] not in STATUS:
            raise ValueError(f"stan karty: {', '.join(STATUS)}")
        out["status"] = b["status"]
    return out


def create(user: dict | None, b: dict) -> dict:
    ensure()
    loc = live.locate(float(b["lat"]), float(b["lon"]))
    v = _clean(b)
    cols = ["lat", "lon", "area_id", "kppsp_id", "woj_id", *v.keys(), "source", "created_by", "updated_by"]
    vals = [float(b["lat"]), float(b["lon"]), loc["area_id"], loc["kppsp_id"], loc["woj_id"], *v.values(), "ręcznie",
            (user or {}).get("id"), (user or {}).get("id")]
    vals = [json.dumps(x, ensure_ascii=False) if isinstance(x, list) and cols[i] == "phones" else x for i, x in enumerate(vals)]
    r = db.query_rows(f"INSERT INTO op_object ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) RETURNING id", tuple(vals))[0]
    auth.audit("object_create", "object", str(r["id"]), {"name": v.get("name")}, loc["area_id"], user=user)
    return get(r["id"])


def update(oid: int, user: dict | None, b: dict) -> dict:
    ensure()
    cur = get(oid)
    v = _clean(b, partial=True)
    if not v:
        return cur
    sets = ", ".join(f"{k} = %s" for k in v)
    vals = [json.dumps(x, ensure_ascii=False) if k == "phones" else x for k, x in v.items()]
    db.execute(f"UPDATE op_object SET {sets}, updated_by = %s, updated_at = now() WHERE id = %s",
               (*vals, (user or {}).get("id"), oid))
    auth.audit("object_update", "object", str(oid), {"fields": list(v)}, cur["area_id"], user=user)
    return get(oid)


def remove(oid: int, user: dict | None) -> None:
    ensure()
    cur = get(oid)
    db.execute("UPDATE op_object SET removed_at = now(), updated_by = %s WHERE id = %s", ((user or {}).get("id"), oid))
    auth.audit("object_remove", "object", str(oid), {"name": cur["name"]}, cur["area_id"], user=user)


def get(oid: int) -> dict:
    ensure()
    r = db.query_rows("SELECT * FROM op_object WHERE id = %s AND removed_at IS NULL", (oid,))
    if not r:
        raise LookupError(f"Nie ma karty obiektu #{oid}")
    o = _iso(r[0])
    o["object_label"] = psp_dict.D()["obiekty"].get(o["object_code"] or "", None)
    o["inspections"] = inspections(oid)
    return o


def list_(area_id: str | None, q: str | None = None, status: str | None = None, limit: int = 500) -> list[dict]:
    ensure()
    f, p = _scope(area_id)
    if q:
        f += " AND (o.name ILIKE %s OR o.address ILIKE %s)"
        p += (f"%{q}%", f"%{q}%")
    if status:
        f += " AND o.status = %s"
        p += (status,)
    rows = db.query_rows(f"""
        SELECT o.id, o.name, o.address, o.lat, o.lon, o.object_code, o.floors, o.persons, o.zl, o.status, o.source, o.substances,
               o.updated_at, (SELECT min(i.planned) FROM op_inspection i WHERE i.object_id = o.id AND i.status = 'zaplanowana') next_planned,
               (SELECT count(*) FROM op_inspection i, jsonb_array_elements(i.findings) x
                WHERE i.object_id = o.id AND NOT coalesce((x->>'fixed')::boolean, false))::int open_findings
        FROM op_object o WHERE o.removed_at IS NULL {f} ORDER BY o.status DESC, o.name LIMIT %s""", (*p, limit))
    return [_iso(r) for r in rows]


def candidates(user: dict | None, area_id: str, limit: int = 200) -> dict:
    """Kandydaci z OSM i Seveso w obszarze → karty „do weryfikacji” (bez duplikatów)."""
    ensure()
    if not area_id or area_id == "pl":
        raise ValueError("wybierz gminę albo komendę — nie cały kraj")
    from .api import area as area_api
    cells = area_api.unit(area_id)["cells"]
    rows = db.query_rows("""SELECT i.id, i.kind, i.name, i.lat, i.lon FROM infra i
                            WHERE i.kind = ANY(%s) AND i.h3 = ANY(%s) AND i.lat IS NOT NULL
                              AND NOT EXISTS (SELECT 1 FROM op_object o WHERE o.source_id = i.id)
                            ORDER BY (i.kind LIKE 'seveso%%') DESC, i.kind, i.name LIMIT %s""", (list(CANDIDATES), cells, limit))
    n = 0
    for r in rows:
        try:
            loc = live.locate(r["lat"], r["lon"])
        except ValueError:
            continue
        label = {"seveso_zdr": "zakład dużego ryzyka (Seveso)", "seveso_zzr": "zakład zwiększonego ryzyka (Seveso)"}.get(r["kind"])
        db.execute("""INSERT INTO op_object (name, lat, lon, area_id, kppsp_id, woj_id, object_code, status, source, source_id,
                                             hazards, created_by) VALUES (%s, %s, %s, %s, %s, %s, %s, 'do weryfikacji', %s, %s, %s, %s)
                      ON CONFLICT (source_id) DO NOTHING""",
                   (r["name"] or label or r["kind"], r["lat"], r["lon"], loc["area_id"], loc["kppsp_id"], loc["woj_id"],
                    CANDIDATES[r["kind"]], "Seveso" if r["kind"].startswith("seveso") else "OSM", r["id"], label,
                    (user or {}).get("id")))
        n += 1
    auth.audit("object_candidates", "area", area_id, {"added": n}, area_id, user=user)
    return {"added": n}


def near(lat: float, lon: float, m: float = NEAR_M) -> dict | None:
    """Najbliższa karta (zweryfikowana albo nie) do `m` metrów od punktu."""
    ensure()
    r = db.query_rows("""SELECT id, ST_DistanceSphere(ST_MakePoint(lon, lat), ST_MakePoint(%s, %s)) m FROM op_object
                         WHERE removed_at IS NULL AND lat BETWEEN %s AND %s AND lon BETWEEN %s AND %s ORDER BY 2 LIMIT 1""",
                      (lon, lat, lat - 0.002, lat + 0.002, lon - 0.003, lon + 0.003))
    if not r or r[0]["m"] > m:
        return None
    o = get(r[0]["id"])
    o["distance_m"] = round(r[0]["m"])
    return o


def auto_params(iid: int, disp: list[dict]) -> dict:
    """Karta obiektu przy zdarzeniu → kod obiektu i kondygnacje (wiersz wytycznych, pkt 8 IzZ), liczba osób."""
    inc = db.query_rows("SELECT lat, lon FROM op_incident WHERE id = %s", (iid,))
    if not inc:
        return {}
    o = near(inc[0]["lat"], inc[0]["lon"])
    if not o or o["status"] != "zweryfikowana":
        return {}
    return {k: v for k, v in (("object_code", o["object_code"]), ("floors", o["floors"])) if v is not None}


# ------------------------------------------------------------------ czynności kontrolno-rozpoznawcze
def inspections(oid: int) -> list[dict]:
    rows = db.query_rows("SELECT * FROM op_inspection WHERE object_id = %s ORDER BY coalesce(done, planned) DESC NULLS LAST, id DESC",
                         (oid,))
    return [_iso(r) for r in rows]


def _findings(xs) -> list[dict]:
    out = []
    for x in xs or []:
        t = (x.get("text") or "").strip()[:400]
        if not t:
            continue
        due = x.get("due") or None
        if due:
            date.fromisoformat(due)
        out.append({"text": t, "due": due, "fixed": bool(x.get("fixed"))})
    return out


def save_inspection(user: dict | None, b: dict, iid: int | None = None) -> dict:
    ensure()
    if iid:
        cur = db.query_rows("SELECT * FROM op_inspection WHERE id = %s", (iid,))
        if not cur:
            raise LookupError(f"Nie ma czynności #{iid}")
        oid = cur[0]["object_id"]
    else:
        oid = int(b["object_id"])
    obj = get(oid)
    kind = b.get("kind", "planowa")
    if kind not in INSP_KIND:
        raise ValueError(f"rodzaj: {', '.join(INSP_KIND)}")
    status = b.get("status", "zaplanowana")
    if status not in INSP_STATUS:
        raise ValueError(f"stan: {', '.join(INSP_STATUS)}")
    planned = date.fromisoformat(b["planned"]) if b.get("planned") else None
    done = date.fromisoformat(b["done"]) if b.get("done") else None
    if status != "zaplanowana" and not done:
        raise ValueError("podaj datę przeprowadzenia")
    if not planned and not done:
        raise ValueError("podaj datę planowaną albo przeprowadzenia")
    findings = _findings(b.get("findings"))
    if status == "zakończona" and any(not f["fixed"] for f in findings):
        raise ValueError("zakończenie wymaga usunięcia wszystkich nieprawidłowości (albo kontroli sprawdzającej)")
    vals = (oid, kind, planned, done, (b.get("scope") or "").strip()[:1000] or None, status,
            json.dumps(findings, ensure_ascii=False), b.get("parent_id"))
    if iid:
        db.execute("""UPDATE op_inspection SET object_id = %s, kind = %s, planned = %s, done = %s, scope = %s, status = %s,
                      findings = %s::jsonb, parent_id = %s, updated_at = now() WHERE id = %s""", (*vals, iid))
    else:
        iid = db.query_rows("""INSERT INTO op_inspection (object_id, kind, planned, done, scope, status, findings, parent_id, created_by)
                               VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id""",
                            (*vals, (user or {}).get("id")))[0]["id"]
    auth.audit("inspection_save", "object", str(oid), {"inspection": iid, "kind": kind, "status": status,
                                                       "findings": len(findings)}, obj["area_id"], user=user)
    return get(oid)


def deadlines(area_id: str | None, today: date | None = None, days: int = DUE_DAYS) -> dict:
    """Terminy upływające: zaplanowane czynności i nieusunięte nieprawidłowości w ciągu `days` dni (oraz po terminie)."""
    ensure()
    today = today or date.today()
    f, p = _scope(area_id)
    planned = db.query_rows(f"""SELECT i.id, i.object_id, o.name, i.kind, i.planned FROM op_inspection i JOIN op_object o ON o.id = i.object_id
                                WHERE o.removed_at IS NULL AND i.status = 'zaplanowana' AND i.planned <= %s {f}
                                ORDER BY i.planned LIMIT 200""", (today + timedelta(days=days), *p))
    finds = db.query_rows(f"""SELECT i.id, i.object_id, o.name, x->>'text' text, (x->>'due')::date due
                              FROM op_inspection i JOIN op_object o ON o.id = i.object_id, jsonb_array_elements(i.findings) x
                              WHERE o.removed_at IS NULL AND NOT coalesce((x->>'fixed')::boolean, false) AND x->>'due' IS NOT NULL
                                AND (x->>'due')::date <= %s {f} ORDER BY 5 LIMIT 200""", (today + timedelta(days=days), *p))
    mk = lambda r, d: {**_iso(r), "overdue": r[d] < today}  # noqa: E731
    return {"days": days, "planned": [mk(r, "planned") for r in planned], "findings": [mk(r, "due") for r in finds]}


_REG = False


def register() -> None:
    global _REG
    if not _REG:
        live.PSP_AUTO.append(auto_params)
        _REG = True


register()
