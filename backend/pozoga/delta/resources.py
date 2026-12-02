"""Rejestr sił i środków: jednostki (PSP/OSP), pojazdy i sprzęt, gotowość.

Dane PSP o etatach i sprzęcie nie są publiczne, dlatego:
* rejestr jest edytowalny (API + import CSV) — docelowo zasilany z systemów KW/KM PSP;
* demo zawiera **dane przykładowe** (`sample = true`), wygenerowane deterministycznie z lokalizacji
  remiz OSM i typowych wyposażeń (JRG: GBA/GCBA, drabina w miastach, SLRt; OSP w KSRG: GBA/GCBA).
  Wszystko oznaczone jako przykładowe w API, eksporcie i UI.

Typy sprzętu (oznaczenia wg PSP): GBA/GCBA — gaśnicze (ciężki z dużym zbiornikiem przydatny w lasach),
SCD/SH — drabina/podnośnik, SLRt — ratownictwo techniczne, SRw — wodne (łódź), PNP — pompa
dużej wydajności (powodzie), PIL — piła/zestaw do usuwania powalonych drzew, AGR — agregat prądotwórczy.
"""
from __future__ import annotations

import csv
import hashlib
import io
import logging

import pandas as pd

from .. import db

log = logging.getLogger(__name__)

EQUIPMENT = {
    "GBA": "samochód gaśniczy (ok. 2,5 t wody)",
    "GCBA": "ciężki samochód gaśniczy (5+ t wody)",
    "SCD": "drabina / podnośnik",
    "SLRt": "ratownictwo techniczne",
    "SRw": "łódź / ratownictwo wodne",
    "PNP": "pompa dużej wydajności",
    "PIL": "piły i sprzęt do wiatrołomów",
    "AGR": "agregat prądotwórczy",
    "ZBW": "zbiornik / beczka wody",
}
# zagrożenie → sprzęt, który jest kluczowy
NEEDS = {
    "wildfire": ["GCBA", "GBA", "ZBW"],
    "flood": ["PNP", "SRw", "AGR"],
    "wind": ["PIL", "SLRt", "SCD", "AGR"],
    "heat": ["GBA", "ZBW"],
    "cold": ["SLRt", "AGR"],
}
STATUS = ("gotowa", "w akcji", "ograniczona", "wyłączona")

DDL = """
CREATE TABLE IF NOT EXISTS ops_unit (
  id text PRIMARY KEY, station_id bigint, name text, kind text, ksrg boolean, staff_ready int,
  status text DEFAULT 'gotowa', status_note text, sample boolean DEFAULT false, updated_at timestamptz DEFAULT now(),
  geom geometry(Point, 4326));
CREATE INDEX IF NOT EXISTS ops_unit_geom ON ops_unit USING gist (geom);
CREATE TABLE IF NOT EXISTS ops_equipment (
  unit_id text REFERENCES ops_unit(id) ON DELETE CASCADE, type text, count int, sample boolean DEFAULT false,
  PRIMARY KEY (unit_id, type));
"""


def _rnd(key: str) -> float:
    """Deterministyczna liczba [0, 1) z identyfikatora — dane przykładowe są powtarzalne."""
    return int(hashlib.sha1(key.encode()).hexdigest()[:8], 16) / 2**32


def sample_units() -> tuple[pd.DataFrame, pd.DataFrame]:
    st = _stations_py()
    units, eq = [], []
    for r in st.itertuples():
        uid = f"{r.kind.lower()}-{r.id}"
        u = _rnd(uid)
        urban = (r.lc_urban or 0) > 0.15
        if r.kind == "PSP":
            name = display_name(r.name, "PSP", r.gmina)
            if any(w in name.lower() for w in ("szkoła", "szkoł", "ośrodek szkolenia", "komenda wojewódzka", "akademia")):
                continue
            units.append(dict(id=uid, station_id=r.id, name=name, kind="PSP", ksrg=True, staff_ready=int(8 + 8 * u),
                              lat=r.lat, lon=r.lon))
            base = {"GBA": 2 + (u > 0.5), "GCBA": 1 + (u > 0.7), "SLRt": 1, "SCD": 1 if urban or u > 0.6 else 0,
                    "SRw": 1 if (r.lc_water or 0) > 0.02 or u > 0.8 else 0, "PNP": 1 if u > 0.55 else 0,
                    "PIL": 2, "AGR": 1, "ZBW": 1 if (r.lc_forest or 0) > 0.3 else 0}
        else:
            ksrg = u < 0.42  # ~4,5 tys. z ~10,7 tys. OSP należy do KSRG
            if not ksrg and u > 0.75:
                continue  # część małych OSP bez sprzętu bojowego
            units.append(dict(id=uid, station_id=r.id, name=display_name(r.name, "OSP", r.gmina), kind="OSP", ksrg=ksrg,
                              staff_ready=int((4 if ksrg else 2) + 4 * _rnd(uid + "s")), lat=r.lat, lon=r.lon))
            v = _rnd(uid + "v")
            base = {"GBA": 1 if ksrg or v < 0.5 else 0, "GCBA": 1 if (ksrg and v > 0.55) else 0,
                    "PIL": 1 if v > 0.3 else 0, "PNP": 1 if v > 0.8 else 0, "AGR": 1 if v > 0.6 else 0,
                    "SLRt": 1 if ksrg and v > 0.85 else 0}
            if not any(base.values()):
                base["PIL"] = 1
        for t, n in base.items():
            if n:
                eq.append(dict(unit_id=uid, type=t, count=int(n)))
    U, E = pd.DataFrame(units), pd.DataFrame(eq)
    # gotowość: większość gotowa, kilka % w akcji / ograniczonych (przykład)
    s = [_rnd(i + "st") for i in U.id]
    U["status"] = ["w akcji" if x < 0.03 else "ograniczona" if x < 0.07 else "gotowa" for x in s]
    return U, E


def _stations_py() -> pd.DataFrame:
    import h3
    st = db.query_df("SELECT id, kind, name, ST_Y(geom) lat, ST_X(geom) lon FROM fire_station WHERE kind IN ('PSP', 'OSP')")
    st["h3"] = [h3.latlng_to_cell(a, b, 6) for a, b in zip(st.lat, st.lon)]
    g = db.query_df("""SELECT g.h3, g.lc_urban, g.lc_forest, g.lc_water, g.buildings, a.name gmina
                       FROM grid_cell g LEFT JOIN admin_unit a ON a.id = g.gmi_id""")
    return st.merge(g, on="h3", how="left")


def display_name(name, kind: str, gmina) -> str:
    """Nazwy z OSM bywają ogólne („Jednostka Ratowniczo-Gaśnicza”) — dopisz gminę, jeśli brak miejscowości."""
    base = name if isinstance(name, str) and name.strip() else ("Jednostka PSP" if kind == "PSP" else "OSP")
    if isinstance(gmina, str) and not any(w in base for w in (" w ", " we ", " im. ")) and gmina not in base:
        g = gmina.removeprefix("gmina ").removeprefix("Gmina ")
        return f"{base} ({g})"
    return base


def load_sample(replace: bool = False) -> dict:
    db.execute(DDL)
    if replace:
        db.execute("DELETE FROM ops_unit WHERE sample")
    U, E = sample_units()
    db.upsert_df(U.assign(sample=True), "ops_unit", key=["id"],
                 columns=["id", "station_id", "name", "kind", "ksrg", "staff_ready", "status", "sample", "lat", "lon"],
                 geom_sql={"geom": "ST_SetSRID(ST_MakePoint(lon::float8, lat::float8), 4326)"}, do_update=False)
    db.upsert_df(E.assign(sample=True), "ops_equipment", key=["unit_id", "type"], do_update=False)
    return {"units": len(U), "equipment_rows": len(E), "vehicles": int(E["count"].sum())}


# ------------------------------------------------------------------ CRUD i import
def list_units(bbox: tuple[float, float, float, float] | None = None, kind: str | None = None) -> list[dict]:
    where, p = ["true"], []
    if bbox:
        where.append("u.geom && ST_MakeEnvelope(%s, %s, %s, %s, 4326)")
        p += list(bbox)
    if kind:
        where.append("u.kind = %s")
        p.append(kind)
    return db.query_rows(f"""
        SELECT u.id, u.name, u.kind, u.ksrg, u.staff_ready, u.status, u.status_note, u.sample,
               round(ST_Y(u.geom)::numeric, 5) lat, round(ST_X(u.geom)::numeric, 5) lon,
               coalesce(jsonb_object_agg(e.type, e.count) FILTER (WHERE e.type IS NOT NULL), '{{}}') equipment
        FROM ops_unit u LEFT JOIN ops_equipment e ON e.unit_id = u.id
        WHERE {' AND '.join(where)} GROUP BY u.id ORDER BY u.kind DESC, u.name""", p)


def upsert_unit(u: dict) -> dict:
    db.execute(DDL)
    db.execute("""INSERT INTO ops_unit (id, station_id, name, kind, ksrg, staff_ready, status, status_note, sample, geom)
                  VALUES (%(id)s, %(station_id)s, %(name)s, %(kind)s, %(ksrg)s, %(staff_ready)s, %(status)s, %(status_note)s,
                          false, ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326))
                  ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, kind = EXCLUDED.kind, ksrg = EXCLUDED.ksrg,
                    staff_ready = EXCLUDED.staff_ready, status = EXCLUDED.status, status_note = EXCLUDED.status_note,
                    sample = false, geom = EXCLUDED.geom, updated_at = now()""",
               {"station_id": None, "status_note": None, "ksrg": True, "staff_ready": None, "status": "gotowa", **u})
    if "equipment" in u:
        db.execute("DELETE FROM ops_equipment WHERE unit_id = %s", (u["id"],))
        for t, n in u["equipment"].items():
            if int(n) > 0:
                db.execute("INSERT INTO ops_equipment (unit_id, type, count) VALUES (%s, %s, %s)", (u["id"], t, int(n)))
    return list_units_by_id(u["id"])


def list_units_by_id(uid: str) -> dict:
    rows = db.query_rows("""SELECT u.id, u.name, u.kind, u.ksrg, u.staff_ready, u.status, u.status_note, u.sample,
                                   ST_Y(u.geom) lat, ST_X(u.geom) lon,
                                   coalesce(jsonb_object_agg(e.type, e.count) FILTER (WHERE e.type IS NOT NULL), '{}') equipment
                            FROM ops_unit u LEFT JOIN ops_equipment e ON e.unit_id = u.id WHERE u.id = %s GROUP BY u.id""",
                         (uid,))
    return rows[0] if rows else {}


def set_status(uid: str, status: str, note: str | None = None) -> None:
    if status not in STATUS:
        raise ValueError(f"status musi być jednym z: {', '.join(STATUS)}")
    db.execute("UPDATE ops_unit SET status = %s, status_note = %s, updated_at = now() WHERE id = %s", (status, note, uid))


def delete_unit(uid: str) -> None:
    db.execute("DELETE FROM ops_unit WHERE id = %s", (uid,))


CSV_COLUMNS = ["id", "name", "kind", "lat", "lon", "ksrg", "staff_ready", "status"] + list(EQUIPMENT)


def import_csv(text: str) -> dict:
    """CSV (separator , lub ;): id,name,kind,lat,lon[,ksrg,staff_ready,status,GBA,GCBA,...]."""
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;")
    rd = csv.DictReader(io.StringIO(text), dialect=dialect)
    ok, errors = 0, []
    for i, row in enumerate(rd, start=2):
        try:
            row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            u = {"id": row["id"], "name": row.get("name") or row["id"], "kind": (row.get("kind") or "PSP").upper(),
                 "lat": float(row["lat"].replace(",", ".")), "lon": float(row["lon"].replace(",", ".")),
                 "ksrg": row.get("ksrg", "1").lower() in ("1", "true", "tak", "t", "yes"),
                 "staff_ready": int(row["staff_ready"]) if row.get("staff_ready") else None,
                 "status": row.get("status") or "gotowa",
                 "equipment": {t: int(row[t]) for t in EQUIPMENT if row.get(t)}}
            if not (48.9 < u["lat"] < 55 and 14 < u["lon"] < 24.3):
                raise ValueError("współrzędne poza Polską")
            if u["status"] not in STATUS:
                raise ValueError(f"nieznany status {u['status']}")
            upsert_unit(u)
            ok += 1
        except (KeyError, ValueError) as e:
            errors.append({"line": i, "error": str(e)})
    return {"imported": ok, "errors": errors[:50]}


def summary() -> dict:
    r = db.query_rows("""SELECT u.kind, count(DISTINCT u.id) units, count(DISTINCT u.id) FILTER (WHERE u.status = 'gotowa') ready,
                                bool_or(u.sample) sample FROM ops_unit u GROUP BY u.kind""")
    e = db.query_rows("""SELECT e.type, sum(e.count)::int n, sum(e.count) FILTER (WHERE u.status = 'gotowa')::int ready
                         FROM ops_equipment e JOIN ops_unit u ON u.id = e.unit_id GROUP BY e.type ORDER BY 2 DESC""")
    return {"units": r, "equipment": e, "labels": EQUIPMENT, "status": STATUS, "csv_columns": CSV_COLUMNS}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    print(load_sample(replace=True))
