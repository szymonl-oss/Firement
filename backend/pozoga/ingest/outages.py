"""Wyłączenia prądu operatorów dystrybucyjnych (etap Y5): awarie i wyłączenia planowane z obszarem.

Żaden OSD nie publikuje oficjalnego API. Używamy publicznych usług JSON, z których korzystają mapy wyłączeń na stronach
operatorów — **nieoficjalne, mogą się zmienić bez zapowiedzi**, w UI zawsze z tą etykietą:
- PGE Dystrybucja: `power-outage.gkpge.pl/api/power-outage` (type 1 = awaria, 2 = planowane; `revoked` = odwołane),
  obszar jako wielokąt, adresy z TERYT;
- Tauron Dystrybucja: `tauron-dystrybucja.pl/waapi/outages` (TypeId 1 = planowane, 2 = awaria — odwrotnie niż PGE;
  sprawdzone po dacie modyfikacji względem początku), obszar jako wielokąt stacji SN/nN albo sam punkt.
Enea, Energa i Stoen: brak otwartego źródła (wyszukiwarki adresów, błędny certyfikat) — status „brak danych”.

Nie zapisujemy numerów punktów poboru (`PpeNumbers`) ani identyfikatorów adresów — to dane odbiorców.
Wynik: `DATA_DIR/outages/latest.json` = {"zrodlo", "pobrano", "op": {operator: status}, "o": [wyłączenie, …]};
wyłączenie = {"src", "id", "k": "awaria"|"planowane", "s", "e" (ISO UTC), "d" (opis ≤ 200 znaków), "lat", "lon",
"poly" ([[lon, lat], …] albo null), "gm" (gmina/rejon)}. Okno: trwające teraz i zaczynające się w ciągu 48 h.
Ten sam kształt zwraca funkcja demo `web/api/osint/outages.js`.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from ..config import DATA_DIR, HTTP_HEADERS

log = logging.getLogger(__name__)
OUT = DATA_DIR / "outages"
TZ = ZoneInfo("Europe/Warsaw")
PGE_URL = "https://power-outage.gkpge.pl/api/power-outage"
TAURON_URL = "https://www.tauron-dystrybucja.pl/waapi/outages"
SOURCE = "mapy wyłączeń OSD (PGE Dystrybucja, Tauron Dystrybucja) — źródło nieoficjalne, może przestać działać"
NO_SOURCE = {"Enea": "brak otwartego źródła", "Energa": "brak otwartego źródła", "Stoen": "brak otwartego źródła"}
HORIZON_H = 48
DESC_MAX = 200


def _r(x: float) -> float:
    return round(float(x), 5)


def _clip(s: str) -> str:
    s = " ".join((s or "").split()).replace(" ,", ",").replace(" .", ".").strip(" ,;")
    return s if len(s) <= DESC_MAX else s[: DESC_MAX - 1].rstrip(" ,;:") + "…"


def _pl_utc(s: str | None) -> str | None:
    """'2026-12-07 09:15:52' (czas polski) → ISO UTC."""
    if not s:
        return None
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).astimezone(timezone.utc).isoformat(timespec="minutes")
    except ValueError:
        return None


def _z_utc(s: str | None) -> str | None:
    """'2026-12-07T05:04:47.117Z' → ISO UTC (minuty)."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat(timespec="minutes")
    except ValueError:
        return None


def _centroid(poly: list[list[float]]) -> tuple[float, float]:
    pts = poly[:-1] if len(poly) > 2 and poly[0] == poly[-1] else poly
    return _r(sum(p[1] for p in pts) / len(pts)), _r(sum(p[0] for p in pts) / len(pts))


def _pge_desc(x: dict) -> tuple[str, str]:
    """Opis z adresów PGE: „Miejscowość: ulica, ulica; …” (bez numerów domów), gmina pierwszego adresu."""
    by: dict[str, list[str]] = {}
    gm = ""
    for a in x.get("addresses") or []:
        t = a.get("teryt") or {}
        city = t.get("cityName") or ""
        gm = gm or (f"gm. {t['communeName']}" if t.get("communeName") else "")
        if city:
            st = by.setdefault(city, [])
            if t.get("streetName") and t["streetName"] not in st:
                st.append(t["streetName"])
    addr = "; ".join(f"{c}: {', '.join(s)}" if s else c for c, s in by.items())
    d = (x.get("description") or "").strip()
    return _clip(addr if not d or d in addr else f"{d} — {addr}" if addr else d), gm or (x.get("regionName") or "")


def parse_pge(items: list[dict]) -> list[dict]:
    out = []
    for x in items or []:
        if x.get("revoked"):
            continue
        k = {1: "awaria", 2: "planowane"}.get(x.get("type"))
        if not k:
            continue
        poly = [[_r(c["longitude"]), _r(c["latitude"])] for c in x.get("coordinates") or []
                if c.get("longitude") is not None and c.get("latitude") is not None]
        if not poly:
            continue
        lat, lon = _centroid(poly)
        d, gm = _pge_desc(x)
        out.append({"src": "PGE", "id": f"pge-{x.get('id')}", "k": k, "s": _pl_utc(x.get("startAt")), "e": _pl_utc(x.get("stopAt")),
                    "d": d, "lat": lat, "lon": lon, "poly": poly if len(poly) >= 3 else None,
                    "gm": f"{gm} (rejon {x['regionName']})" if x.get("regionName") and gm.startswith("gm.") else gm})
    return out


def parse_tauron(items: list[dict]) -> list[dict]:
    """Tauron: TypeId 1 = planowane, 2 = awaria. PpeNumbers / AddressPointIds celowo pomijane (dane odbiorców)."""
    out = []
    for x in items or []:
        if x.get("IsActive") is False:
            continue
        k = {1: "planowane", 2: "awaria"}.get(x.get("TypeId"))
        if not k:
            continue
        coords = [[_r(c["lng"]), _r(c["lat"])] for c in x.get("Coordinates") or [] if c.get("lat") is not None and c.get("lng") is not None]
        c = x.get("Center") or {}
        if c.get("lat") is not None:
            lat, lon = _r(c["lat"]), _r(c["lng"])
        elif coords:
            lat, lon = _centroid(coords)
        else:
            continue
        out.append({"src": "Tauron", "id": f"tauron-{x.get('OutageId')}", "k": k, "s": _z_utc(x.get("OutageStartDate")),
                    "e": _z_utc(x.get("OutageEndDate")), "d": _clip(x.get("Message") or ""), "lat": lat, "lon": lon,
                    "poly": coords if len(coords) >= 3 else None, "gm": ""})
    return out


def window(now: datetime | None = None, rows: list[dict] | None = None) -> list[dict]:
    """Trwające teraz i zaczynające się w ciągu HORIZON_H; zakończone odrzucone. Awarie przed planowanymi."""
    now = now or datetime.now(timezone.utc)
    hi = (now + timedelta(hours=HORIZON_H)).isoformat()
    lo = now.isoformat()
    keep = [r for r in rows or [] if (not r["e"] or r["e"] >= lo[:16]) and (not r["s"] or r["s"] <= hi[:16])]
    return sorted(keep, key=lambda r: (r["k"] != "awaria", r["s"] or ""))


def fetch(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    end = now + timedelta(hours=HORIZON_H)
    op: dict[str, str] = {}
    rows: list[dict] = []
    with httpx.Client(headers=HTTP_HEADERS, timeout=30, follow_redirects=True) as c:
        try:
            loc = lambda t: t.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            r = c.get(PGE_URL, params={"startAtTo": loc(end), "stopAtFrom": loc(now)})
            r.raise_for_status()
            p = parse_pge(r.json())
            rows += p
            op["PGE"] = f"ok ({len(p)})"
        except Exception as e:  # noqa: BLE001 — jeden operator nie zatrzymuje drugiego
            op["PGE"] = f"błąd: {str(e)[:120]}"
        try:
            z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
            r = c.get(TAURON_URL, params={"fromDate": z(now), "toDate": z(end)})
            r.raise_for_status()
            t = parse_tauron(r.json())
            rows += t
            op["Tauron"] = f"ok ({len(t)})"
        except Exception as e:  # noqa: BLE001
            op["Tauron"] = f"błąd: {str(e)[:120]}"
    op.update(NO_SOURCE)
    return {"zrodlo": SOURCE, "pobrano": now.isoformat(timespec="seconds"), "okno_h": HORIZON_H, "op": op,
            "o": window(now, rows)}


def update() -> dict:
    d = fetch()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "latest.json").write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")))
    log.info("OSD: %d wyłączeń (%s)", len(d["o"]), d["op"])
    return {"wylaczenia": len(d["o"]), **d["op"]}


def latest() -> dict | None:
    f = OUT / "latest.json"
    return json.loads(f.read_text()) if f.exists() else None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(update())
