"""Godzinny pomiar jakości prognozy bez stałego serwera (GitHub Actions, potok `wx-hourly`).

Co godzinę:
1. obserwacje: IMGW synop i telemetria, DWD (Niemcy) i ČHMÚ (Czechy) przy granicy → `obs_value`;
2. gdy jest nowy kompletny bieg ICON-D2 / ICON-EU z terminu 00/06/12/18 UTC → pobranie i zapis prognozy
   w komórkach najbliższych stacjom (`wx_fc`);
3. weryfikacja doby wczorajszej i bieżącej → `wx_skill` (MAE i obciążenie per stacja, pole, przedział wyprzedzenia);
4. przycięcie surowych obserwacji do `POZOGA_WX_OBS_KEEP_DAYS` (stan trzymany w wydaniu GitHub musi być mały);
   `wx_skill` zostaje w całości — z niego liczy się „błąd z N dni”.

Telemetria IMGW podaje tylko bieżący pomiar, więc przy odpytywaniu raz na godzinę nie ma pełnej godziny porywu ani
opadu z tych posterunków — weryfikacja liczy poryw i opad tylko z godzin z ≥ 5 pomiarami 10-min (`verify_point.pairs`),
a z telemetrii IMGW bierzemy wtedy tylko wartości chwilowe (wiatr, kierunek, temperatura, wilgotność).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone

import httpx

from .. import db
from ..config import HTTP_HEADERS
from . import obs as OBS
from . import verify_point as V

log = logging.getLogger(__name__)
MAIN_HOURS = (0, 6, 12, 18)
OBS_KEEP_DAYS = int(os.environ.get("POZOGA_WX_OBS_KEEP_DAYS", "3"))


def observations() -> dict:
    from ..ingest import chmi_obs, dwd_obs, telemetry
    out = {}
    try:
        r = httpx.get("https://danepubliczne.imgw.pl/api/data/synop", headers=HTTP_HEADERS, timeout=30)
        r.raise_for_status()
        out["imgw_synop"] = OBS.store("imgw_synop", *OBS.from_synop(r.json()))
    except Exception as e:  # noqa: BLE001 — brak jednego źródła nie zatrzymuje pozostałych
        out["imgw_synop"] = f"błąd: {e}"
    try:
        out["imgw_tele"] = OBS.store("imgw_tele", *OBS.from_tele(telemetry.fetch()))
    except Exception as e:  # noqa: BLE001
        out["imgw_tele"] = f"błąd: {e}"
    for name, mod in (("dwd", dwd_obs), ("chmi", chmi_obs)):
        try:
            out[name] = mod.update()["new"]
        except Exception as e:  # noqa: BLE001
            out[name] = f"błąd: {e}"
    return out


def _done(model: str) -> datetime | None:
    try:
        r = db.query_rows("SELECT run FROM icon_run WHERE model = %s", (model,))
        return r[0]["run"] if r else None
    except Exception:  # noqa: BLE001 — tabela powstaje przy pierwszym biegu
        return None


def forecasts() -> dict:
    from ..ingest import dwd_icon as I
    out, new = {}, False
    with I._client() as c:
        for m in I.MODELS:
            try:
                cand = [r for r in I.runs(c, m) if r.hour in MAIN_HOURS]
                run = next((r for r in reversed(cand) if I.complete(c, m, r)), None)
            except Exception as e:  # noqa: BLE001
                out[m] = f"błąd: {e}"
                continue
            if run is None or (_done(m) and _done(m) >= run):
                out[m] = f"bez zmian ({run:%Y-%m-%d %H} UTC)" if run else "brak kompletnego biegu"
                continue
            try:
                p = I.fetch_run(m, run)
                out[m] = p.name if p else None
                new = new or bool(p)
            except Exception as e:  # noqa: BLE001
                out[m] = f"błąd: {e}"
    if new:
        I._load.cache_clear()
        out["wx_fc"] = V.store_station_forecasts(MAIN_HOURS)
    return out


def trim() -> None:
    db.execute("DELETE FROM obs_value WHERE ts < now() - %s::interval", (f"{OBS_KEEP_DAYS} days",))


def run() -> dict:
    OBS.ensure()
    db.execute(V.DDL)
    out = {"obs": observations(), "icon": forecasts()}
    today = datetime.now(timezone.utc).date()
    out["skill_rows"] = V.verify_day(today - timedelta(days=1)) + V.verify_day(today)
    trim()
    d = db.query_rows("SELECT count(DISTINCT day) n, min(day)::text d0, max(day)::text d1 FROM wx_skill")[0]
    out["skill_days"] = d
    log.info("wx-hourly: %s", out)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(run())
