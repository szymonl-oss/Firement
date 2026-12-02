"""Odtworzenie zdarzenia (replay) i ocena: ile dni wcześniej Delta podniosłaby zagrożenie powodziowe.

Dla każdego dnia wydania d0 silnik liczy obraz sytuacji tak, jak rano w dniu d0 (prognozy z archiwum przebiegów,
stany wód z d0-1, bez ostrzeżeń IMGW) — wyniki w hazard_cell / delta_reco ze scenariuszem „powodz2024@d0”.

Ocena na poziomie komend powiatowych PSP (obszar odpowiedzialności = komórki r6 z danym kppsp_id):
* obserwacja: pierwszy dzień, w którym średni dobowy stan któregokolwiek wodowskazu w obszarze ≥ alarmowy
  (pomocniczo: ≥ ostrzegawczy); tylko wodowskazy z ustalonymi stanami;
* sygnał: pierwszy dzień wydania, w którym silnik dał w obszarze poziom powodziowy ≥ wysokie (3) w horyzoncie 72 h;
* wyprzedzenie = obserwacja − sygnał [dni]; trafienie: sygnał nie później niż obserwacja;
  spóźnienie: sygnał po obserwacji; chybienie: brak sygnału; fałszywy alarm: sygnał bez przekroczenia nawet
  stanu ostrzegawczego (tylko komendy z wodowskazami — inne są nieweryfikowalne).
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta

import h3
import pandas as pd

from .. import db
from . import engine
from . import scenarios as sc

log = logging.getLogger(__name__)

DDL = """
CREATE TABLE IF NOT EXISTS delta_eval (
  scenario text, area_id text, area_name text, stations jsonb, obs_warn date, obs_alarm date, first_signal date,
  first_signal_level int, lead_days int, outcome text, PRIMARY KEY (scenario, area_id));
"""
OBS_END = timedelta(days=5)    # obserwacje do 5 dni po ostatnim wydaniu (kulminacje w dole rzeki)
SIGNAL_LEVEL = 3


def run(sid: str = "powodz2024") -> dict:
    s = sc.REPLAYS[sid]
    out = {}
    for d in s.days:
        out[d] = engine.run(date.fromisoformat(d), sc.replay_id(sid, d))
    return out


def classify(obs_alarm: date | None, obs_warn: date | None, signal: date | None) -> tuple[str, int | None]:
    """Wynik dla jednej komendy i wyprzedzenie [dni] (dodatnie = sygnał przed obserwacją)."""
    target = obs_alarm or obs_warn
    if target is None:
        return ("fałszywy alarm" if signal else "brak zdarzenia"), None
    if signal is None:
        return "chybienie", None
    lead = (target - signal).days
    return ("trafienie" if lead >= 0 else "spóźnienie"), lead


def evaluate(sid: str = "powodz2024") -> dict:
    db.execute(DDL)
    s = sc.REPLAYS[sid]
    d_first, d_last = date.fromisoformat(s.days[0]), date.fromisoformat(s.days[-1])
    names = {r["id"]: r["name"] for r in db.query_rows("SELECT id, name FROM admin_unit WHERE level = 'kppsp'")}
    cell_kp = db.query_df("SELECT h3, kppsp_id FROM grid_cell").set_index("h3").kppsp_id.to_dict()

    # obserwacje: wodowskazy z ustalonymi stanami
    st = db.query_df("SELECT id, name, river, warn_cm, alarm_cm, ST_Y(geom) lat, ST_X(geom) lon FROM hydro_station "
                     "WHERE warn_cm IS NOT NULL OR alarm_cm IS NOT NULL")
    st["kp"] = [cell_kp.get(h3.latlng_to_cell(a, b, engine.H3_GRID)) for a, b in zip(st.lat, st.lon)]
    obs = db.query_df("SELECT station_id, date, level_cm FROM hydro_obs_daily WHERE date BETWEEN %s AND %s",
                      (d_first - timedelta(days=1), d_last + OBS_END)).merge(st, left_on="station_id", right_on="id")
    obs["alarm"] = obs.alarm_cm.notna() & (obs.level_cm >= obs.alarm_cm)
    obs["warn"] = obs.warn_cm.notna() & (obs.level_cm >= obs.warn_cm) | obs.alarm
    # stan w dniu przed pierwszym wydaniem: komendy już „w wezbraniu” odnotowujemy osobno
    first = {}
    for kp, g in obs.groupby("kp"):
        a, w = g[g.alarm].date.min(), g[g.warn].date.min()
        top = g.sort_values("level_cm", ascending=False).drop_duplicates("station_id").head(3)
        first[kp] = {"alarm": None if pd.isna(a) else a, "warn": None if pd.isna(w) else w,
                     "stations": [{"id": r.station_id, "name": r.name, "river": r.river, "max_cm": r.level_cm,
                                   "warn_cm": None if pd.isna(r.warn_cm) else r.warn_cm,
                                   "alarm_cm": None if pd.isna(r.alarm_cm) else r.alarm_cm} for r in top.itertuples()]}

    # sygnały: pierwszy dzień wydania z poziomem powodziowym ≥ 3 w obszarze komendy
    sig = db.query_df("""SELECT h.scenario, h.h3, max(h.level) level FROM hazard_cell h
                         WHERE h.scenario LIKE %s AND h.hazard = 'flood' AND h.level >= %s GROUP BY 1, 2""",
                      (sid + sc.SEP + "%", SIGNAL_LEVEL))
    sig["d0"] = [date.fromisoformat(x.partition(sc.SEP)[2]) for x in sig.scenario]
    sig["kp"] = sig.h3.map(cell_kp)
    signal = sig.groupby("kp").agg(first=("d0", "min"), level=("level", "max")) if len(sig) else pd.DataFrame()

    rows = []
    for kp in sorted(set(first) | set(signal.index if len(signal) else [])):
        if kp is None or kp not in first:
            continue                               # bez wodowskazów z progami — nieweryfikowalne
        o = first[kp]
        sg = signal.loc[kp, "first"] if len(signal) and kp in signal.index else None
        outcome, lead = classify(o["alarm"], o["warn"], sg)
        if outcome == "brak zdarzenia":
            continue
        rows.append({"scenario": sid, "area_id": kp, "area_name": names.get(kp, kp), "stations": json.dumps(o["stations"], ensure_ascii=False),
                     "obs_warn": o["warn"], "obs_alarm": o["alarm"], "first_signal": sg,
                     "first_signal_level": int(signal.loc[kp, "level"]) if sg else None, "lead_days": lead, "outcome": outcome})
    db.execute("DELETE FROM delta_eval WHERE scenario = %s", (sid,))
    if rows:
        db.upsert_df(pd.DataFrame(rows), "delta_eval", key=["scenario", "area_id"])
    df = pd.DataFrame(rows)
    summary = summarize(df)
    log.info("Odtworzenie %s: %s", sid, summary)
    return summary


def summarize(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"komendy": 0}
    c = df.outcome.value_counts().to_dict()
    hit = df[df.outcome == "trafienie"]
    alarm = df[df.obs_alarm.notna()]
    return {"komendy": len(df), **{k: int(v) for k, v in c.items()},
            "komendy_z_alarmem": len(alarm),
            "trafienia_przy_alarmie": int((alarm.outcome == "trafienie").sum()),
            "mediana_wyprzedzenia_dni": float(hit.lead_days.median()) if len(hit) else None}


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if "eval" not in sys.argv[1:]:
        run()
    print(evaluate())
