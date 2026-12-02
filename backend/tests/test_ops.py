"""Nowe moduły: alerty (bez sieci), spalenizny, archiwum prognoz, kalibracja modelu."""
import json

import numpy as np
import pandas as pd
import pytest

from pozoga.analytics import burned_area as B
from pozoga.ingest import forecast_archive as FA
from pozoga.model.train import Calibrator, capture_at
from pozoga.ops import alerts


# ------------------------------------------------------------------ alerty
@pytest.mark.parametrize("url", ["http://example.com/hook", "https://127.0.0.1/hook", "https://10.1.2.3/x",
                                 "https://169.254.169.254/latest", "ftp://example.com"])
def test_webhook_rejects_insecure_and_private(url, monkeypatch):
    monkeypatch.delenv("POZOGA_ALLOW_PRIVATE_WEBHOOKS", raising=False)
    with pytest.raises(ValueError):
        alerts._check_webhook(url)


def test_mask_hides_targets():
    assert alerts._mask("email", "jan.kowalski@example.pl") == "ja…@example.pl"
    assert alerts._mask("webhook", "https://hooks.example.com/T000/B000/secret") == "https://hooks.example.com/…"


def _incident():
    return {"id": 7, "incident_key": "123", "start_ts": pd.Timestamp("2025-04-10T11:20Z"), "end_ts": pd.Timestamp("2025-04-10T13:00Z"),
            "landcover": "las", "severity": "wysoki", "area_ha": 42, "n_hotspots": 9, "buildings_2km": 310, "station_km": 4.2,
            "gmina": "Rudka", "nadl": "Nadl. Bielsk", "lat": 52.712345, "lon": 22.71234}


def test_payload_shape():
    p = alerts._payload({"name": "Alerty: test"}, _incident())
    assert p["type"] == "pozoga.incident"
    assert p["incident"]["url"].endswith("#/incident/7")
    assert "wysoki" in p["text"] and "42 ha" in p["text"]
    json.dumps(p)  # serializowalny


def test_deliver_webhook_mocked(monkeypatch):
    sent = {}

    class R:
        status_code = 204

    monkeypatch.setattr(alerts, "_check_webhook", lambda url: None)
    monkeypatch.setattr(alerts.httpx, "post", lambda url, json, **kw: sent.update(url=url, body=json) or R())
    status, detail = alerts.deliver({"channel": "webhook", "target": "https://hooks.example.com/x"},
                                    alerts._payload({"name": "t"}, _incident()))
    assert status == "ok" and detail == "HTTP 204"
    assert sent["body"]["incident"]["key"] == "123"


def test_email_without_smtp_is_skipped(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    assert alerts.deliver({"channel": "email", "target": "a@b.pl"}, alerts._payload({"name": "t"}, _incident()))[0] == "skipped_no_smtp"


def test_matching_filters_severity_and_buildings(monkeypatch):
    rows = [dict(_incident(), severity="niski", buildings_2km=500), dict(_incident(), severity="wysoki", buildings_2km=50),
            dict(_incident(), severity="bardzo wysoki", buildings_2km=900)]
    monkeypatch.setattr(alerts.db, "query_rows", lambda *a, **k: rows)
    out = alerts._matching({"area_id": "woj:20", "level": "woj", "min_severity": "średni", "near_buildings": True})
    assert [r["severity"] for r in out] == ["bardzo wysoki"]


# ------------------------------------------------------------------ Sentinel-2
def test_dnbr_severity_classes():
    assert B.severity(np.array([-0.2, 0.05, 0.1, 0.3, 0.5, 0.9])).tolist() == [0, 0, 1, 2, 3, 4]


def test_status_cloud_first():
    assert B.status(0.08, "uprawy") == "cloudy"
    assert B.status(0.9, "uprawy") == "uncertain_cropland"
    assert B.status(0.9, "las") == "ok"


def test_candidates_dedupe_and_group():
    sq = {"type": "Polygon", "coordinates": [[[20, 50], [23, 50], [23, 53], [20, 53], [20, 50]]]}
    far = {"type": "Polygon", "coordinates": [[[10, 40], [11, 40], [11, 41], [10, 41], [10, 40]]]}
    mk = lambda tile, d, cc, g=sq: {"geometry": g, "id": f"{tile}{d}{cc}",
                                    "properties": {"grid:code": tile, "datetime": f"{d}T10:00:00Z", "eo:cloud_cover": cc}}
    items = [mk("A", "2020-04-01", 30), mk("A", "2020-04-01", 5), mk("A", "2020-04-06", 10), mk("B", "2020-04-02", 1),
             mk("C", "2020-04-02", 0, far)]
    out = B._candidates(items, 22.0, 52.0)
    assert set(out) == {"A", "B"}
    assert sorted(i["properties"]["eo:cloud_cover"] for i in out["A"]) == [5, 10]


# ------------------------------------------------------------------ archiwum prognoz
def test_forecast_archive_daily_window():
    t = pd.date_range("2024-04-01T00:00", "2024-04-03T23:00", freq="h")
    h = pd.DataFrame({"time": t})
    for k in FA.LEADS:
        h[f"temperature_2m_previous_day{k}"] = 10.0 + k
        h[f"relative_humidity_2m_previous_day{k}"] = 50.0
        h[f"wind_speed_10m_previous_day{k}"] = 12.0
        h[f"precipitation_previous_day{k}"] = 0.5
    d = FA.to_daily(h)
    day2 = d[(d.date == "2024-04-02") & (d.lead == 3)].iloc[0]
    assert day2.t_noon == 13.0
    assert day2.precip == pytest.approx(12.0)  # 13 UTC D-1 .. 12 UTC D = 24 h × 0,5 mm


# ------------------------------------------------------------------ kalibracja i metryki
def test_calibrator_monotone_and_roundtrip(tmp_path):
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 5000)
    y = (rng.uniform(0, 1, 5000) < p / 2).astype(int)  # model przeszacowuje 2×
    c = Calibrator.fit(p, y, np.ones_like(p))
    q = c(np.linspace(0, 1, 50))
    assert np.all(np.diff(q) >= 0)
    assert abs(c(p).mean() - y.mean()) < 0.01
    c.save(tmp_path / "c.json")
    assert np.allclose(Calibrator.load(tmp_path / "c.json")(p), c(p))


def test_capture_at_perfect_ranking():
    y = np.array([1, 1, 0, 0, 0, 0, 0, 0, 0, 0])
    assert capture_at(y, np.arange(10)[::-1].astype(float), np.ones(10), 0.2) == 1.0
    assert capture_at(y, np.arange(10).astype(float), np.ones(10), 0.2) == 0.0
