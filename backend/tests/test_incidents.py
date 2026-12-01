"""Klasteryzacja czasoprzestrzenna hotspotów."""
import pandas as pd

from pozoga.analytics.incidents import cluster


def _df(rows):
    return pd.DataFrame(rows, columns=["lat", "lon", "acq_ts"])


def test_same_place_far_in_time_is_split():
    df = _df([(53.42, 15.79, "2020-04-06T10:00Z"), (53.42, 15.79, "2020-04-21T11:00Z")])
    labels = cluster(df)
    assert labels[0] != labels[1]


def test_chain_within_eps_is_joined():
    df = _df([(53.000, 22.000, "2020-04-19T10:00Z"),
              (53.010, 22.000, "2020-04-20T10:00Z"),   # ~1,1 km, 24 h
              (53.020, 22.000, "2020-04-21T12:00Z")])  # ~1,1 km, 26 h
    labels = cluster(df)
    assert len(set(labels)) == 1


def test_far_in_space_is_split():
    df = _df([(53.0, 22.0, "2020-04-19T10:00Z"), (53.0, 22.1, "2020-04-19T10:05Z")])  # ~6,7 km
    assert len(set(cluster(df))) == 2
