"""Zestawienie dobowe i statystyka zdarzeń z dziennika akcji (dla stanowiska kierowania KP / KW).

* Doba (albo okres do 31 dni): P / MZ / AF wg klas wielkości i rodzajów MZ, poszkodowani i ofiary, czasy dojazdu.
* Zdarzenia do zameldowania wyżej: P/BD, MZ/GlK, ofiara śmiertelna, działania długotrwałe (> 6 h), ewakuacja,
  liczba zastępów co najmniej progu. Próg zastępów jest parametrem — w dokumentach nie ma jednej wartości dla kraju.
* Tło: średnia dobowa liczba pożarów i MZ z publicznych danych KSRG (`psp_daily`) w tym samym miesiącu poprzednich lat.
* Czas dojazdu: od zadysponowania do przybycia na miejsce, wg gmin, względem progu 15 min.
"""
from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from . import casualties, db, live, psp_dict

TZ = ZoneInfo("Europe/Warsaw")
LONG_H = 6
ARRIVAL_MIN = 15
FIRE_KINDS = ("fire", "forest_fire")


def _gminas(area_id: str | None) -> list[str] | None:
    from .api import area as area_api
    if not area_id or area_id == "pl":
        return None
    if area_id.startswith("gmi:"):
        return [area_id]
    return [g for g in area_api.hierarchy()["units"] if g.startswith("gmi:") and area_id in area_api.ancestors(g)]


def _baseline(area_id: str | None, start: date, days: int) -> dict | None:
    """Średnia dobowa liczba pożarów i MZ (KSRG, psp_daily) w tym samym miesiącu 3 poprzednich lat."""
    g = _gminas(area_id)
    t6 = [x.split(":")[1][:6] for x in g] if g is not None else None
    years = [start.year - k for k in (1, 2, 3)]
    f, p = ("AND teryt6 = ANY(%s)", (t6,)) if t6 is not None else ("", ())
    try:
        r = db.query_rows(f"""SELECT sum(n) FILTER (WHERE kind = ANY(%s))::float fire, sum(n) FILTER (WHERE kind = 'mz')::float mz,
                                     count(DISTINCT date) d
                              FROM psp_daily WHERE extract(month FROM date) = %s AND extract(year FROM date) = ANY(%s) {f}""",
                          (list(FIRE_KINDS), start.month, years, *p))
    except Exception:  # noqa: BLE001 — brak tabeli KSRG: bez tła
        return None
    if not r or not r[0]["d"]:
        return None
    nd = sum(calendar.monthrange(y, start.month)[1] for y in years)
    return {"P": round((r[0]["fire"] or 0) / nd * days, 1), "MZ": round((r[0]["mz"] or 0) / nd * days, 1),
            "years": f"{min(years)}–{max(years)}", "source": "KSRG (psp_daily), ten sam miesiąc"}


def _zastepy(n: int) -> str:
    """Odmiana: 1 zastęp, 2–4 zastępy, 5 zastępów (12–14 zastępów, 22 zastępy)."""
    if n == 1:
        return "zastęp"
    return "zastępy" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "zastępów"


def _to_dt(x) -> datetime | None:
    if x is None:
        return None
    return x if isinstance(x, datetime) else datetime.fromisoformat(str(x))


def summary(area_id: str | None, day: date | None = None, days: int = 1, mode: str = "real",
            zastepy_threshold: int | None = None) -> dict:
    live.ensure()
    day = day or datetime.now(TZ).date()
    if not 1 <= days <= 31:
        raise ValueError("okres: 1–31 dni")
    if mode not in live.MODES:
        raise ValueError(f"tryb: {', '.join(live.MODES)}")
    t0 = datetime.combine(day - timedelta(days=days - 1), datetime.min.time(), TZ)
    t1 = datetime.combine(day + timedelta(days=1), datetime.min.time(), TZ)
    f, p = "", ()
    if area_id and area_id != "pl":
        f, p = " AND %s IN (i.area_id, i.kppsp_id, i.woj_id)", (area_id,)
    rows = db.query_rows(f"""SELECT i.* FROM op_incident i WHERE i.mode = %s AND i.created_at >= %s AND i.created_at < %s {f}
                             ORDER BY i.created_at LIMIT 1000""", (mode, t0, t1, *p))
    from .api import area as area_api
    names = area_api.hierarchy()["units"]
    now = datetime.now(TZ)
    by_cat, by_size, by_mz, by_kind, by_hour, by_cause = Counter(), Counter(), Counter(), Counter(), Counter(), Counter()
    cas_tot = Counter()
    report_up, arrivals = [], defaultdict(list)
    mz_lbl = psp_dict.D()["rodzaje_mz"]
    for r in rows:
        inc = live._row(r)
        disp = live.dispatches(inc["id"])
        e = live.psp_block(inc, disp)
        cat = e["category"] or "?"
        by_cat[cat] += 1
        size = (e.get("size") or {}).get("class")
        if size:
            by_size[size] += 1
        for m in e["mz_types"] or []:
            by_mz[m] += 1
        by_kind[inc["kind"]] += 1
        by_hour[_to_dt(r["created_at"]).astimezone(TZ).hour] += 1
        cs = casualties.stats(casualties.list_(inc["id"]))
        for k in ("ranni", "smiertelni"):
            x = cs["p23"][k]
            cas_tot[k] += x["ratownicy"] + x["inne"]
            cas_tot[k + "_dzieci"] += x["w_tym_dzieci"]
        cas_tot["ewakuowani"] += cs["p22"]["ewakuowano"]
        rep = db.query_rows("SELECT fields->>'p29_przyczyna' c FROM op_report WHERE incident_id = %s", (inc["id"],)) \
            if db.query_rows("SELECT to_regclass('op_report') t")[0]["t"] else []
        if rep and rep[0]["c"]:
            by_cause[(cat, rep[0]["c"])] += 1
        # zameldowanie wyżej
        why = []
        if size in ("P/BD", "MZ/GlK"):
            why.append(size)
        if cs["p23"]["smiertelni"]["ratownicy"] + cs["p23"]["smiertelni"]["inne"]:
            why.append("ofiara śmiertelna")
        end = _to_dt(r["closed_at"]) or now
        hours = (end - _to_dt(r["created_at"])).total_seconds() / 3600
        if hours > LONG_H:
            why.append(f"długotrwałe ({hours:.0f} h)")
        hz = (r.get("tactical") or {}).get("hazmat") or {}
        if cs["p22"]["ewakuowano"] or hz.get("evac_ordered"):
            why.append("ewakuacja")
        zast = (e.get("auto") or {}).get("zastepy") or 0
        if zastepy_threshold and zast >= zastepy_threshold:
            why.append(f"{zast} {_zastepy(zast)} (próg {zastepy_threshold})")
        if why:
            report_up.append({"id": inc["id"], "title": inc["title"], "kind_label": inc["kind_label"], "size": size,
                              "status": inc["status"], "created_at": inc["created_at"], "why": why})
        for d in disp:
            if d.get("onscene_at") and d.get("dispatched_at"):
                m = (_to_dt(d["onscene_at"]) - _to_dt(d["dispatched_at"])).total_seconds() / 60
                arrivals[inc["area_id"]].append(m)
    arr = []
    for gid, ms in arrivals.items():
        arr.append({"area_id": gid, "name": (names.get(gid) or {}).get("name", gid), "n": len(ms), "median_min": round(median(ms), 1),
                    "max_min": round(max(ms), 1), "within": round(100 * sum(1 for m in ms if m <= ARRIVAL_MIN) / len(ms))})
    arr.sort(key=lambda x: -x["median_min"])
    order = {c: i for i, c in enumerate(("P/M", "P/Ś", "P/D", "P/BD", "MZ/M", "MZ/L", "MZ/Ś", "MZ/D", "MZ/GlK"))}
    przyczyny = psp_dict.D()["przyczyny"]
    return {
        "area_id": area_id or "pl", "day": day.isoformat(), "days": days, "mode": mode, "from": t0.isoformat(), "to": t1.isoformat(),
        "total": len(rows), "by_category": dict(by_cat), "by_size": dict(sorted(by_size.items(), key=lambda kv: order.get(kv[0], 99))),
        "by_mz": [{"code": k, "label": mz_lbl.get(k, k), "n": n} for k, n in by_mz.most_common()],
        "by_kind": [{"kind": k, "label": live.KINDS.get(k, k), "n": n} for k, n in by_kind.most_common()],
        "by_hour": [by_hour.get(h, 0) for h in range(24)],
        "by_cause": [{"category": c, "code": k, "label": przyczyny.get("P" if c == "P" else "MZ", {}).get(k, k), "n": n}
                     for (c, k), n in by_cause.most_common(12)],
        "casualties": dict(cas_tot), "report_up": report_up, "arrivals": arr, "arrival_min": ARRIVAL_MIN,
        "zastepy_threshold": zastepy_threshold, "long_h": LONG_H, "baseline": _baseline(area_id, day, days),
    }
