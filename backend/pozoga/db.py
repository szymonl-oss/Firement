"""Dostęp do PostGIS."""
from __future__ import annotations

import io
from contextlib import contextmanager
from typing import Iterable, Sequence

import pandas as pd
import psycopg
import psycopg.adapt
from psycopg_pool import ConnectionPool

from .config import DATABASE_URL

_pool: ConnectionPool | None = None


class _FloatLoader(psycopg.adapt.Loader):
    """numeric -> float (wyniki ROUND(...::numeric) trafiają do JSON-a bez Decimal)."""

    def load(self, data):
        return float(bytes(data).decode()) if data is not None else None


psycopg.adapters.register_loader("numeric", _FloatLoader)


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=8, open=True)
    return _pool


@contextmanager
def conn():
    with pool().connection() as c:
        yield c


def execute(sql: str, params: Sequence | dict | None = None) -> None:
    with conn() as c:
        c.execute(sql, params)


def query_df(sql: str, params: Sequence | dict | None = None) -> pd.DataFrame:
    with conn() as c:
        cur = c.execute(sql, params)
        cols = [d.name for d in cur.description] if cur.description else []
        return pd.DataFrame(cur.fetchall(), columns=cols)


def query_rows(sql: str, params: Sequence | dict | None = None) -> list[dict]:
    with conn() as c:
        cur = c.cursor(row_factory=psycopg.rows.dict_row)
        cur.execute(sql, params)
        return cur.fetchall()


def copy_df(df: pd.DataFrame, table: str, columns: Iterable[str] | None = None) -> int:
    """Szybkie wstawienie DataFrame przez COPY (do tabeli tymczasowej lub docelowej)."""
    cols = list(columns or df.columns)
    buf = io.StringIO()
    df[cols].to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    with conn() as c:
        with c.cursor() as cur:
            with cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
                while data := buf.read(1 << 20):
                    cp.write(data)
    return len(df)


def upsert_df(df: pd.DataFrame, table: str, key: Sequence[str], columns: Sequence[str] | None = None,
              geom_sql: dict[str, str] | None = None, do_update: bool = True) -> int:
    """Wstawia przez tabelę tymczasową + INSERT ... ON CONFLICT.

    geom_sql: mapa kolumna_docelowa -> wyrażenie SQL na kolumnach tymczasowych (np. ST_GeomFromText(wkt, 4326)).
    """
    if df.empty:
        return 0
    cols = list(columns or df.columns)
    geom_sql = geom_sql or {}
    tmp = f"tmp_{table}"
    with conn() as c:
        with c.cursor() as cur:
            cur.execute(f"CREATE TEMP TABLE {tmp} ({', '.join(f'{col} text' for col in cols)}) ON COMMIT DROP")
            buf = io.StringIO()
            df[cols].to_csv(buf, index=False, header=False, na_rep="\\N")
            buf.seek(0)
            with cur.copy(f"COPY {tmp} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
                while data := buf.read(1 << 20):
                    cp.write(data)
            types = {r[0]: r[1] for r in cur.execute(
                "SELECT column_name, format_type(a.atttypid, a.atttypmod) FROM information_schema.columns ic "
                "JOIN pg_attribute a ON a.attrelid = %s::regclass AND a.attname = ic.column_name "
                "WHERE ic.table_name = %s", (table, table)).fetchall()}
            target_cols = [col for col in cols if col in types and col not in geom_sql]
            def cast(col: str) -> str:
                t = types[col]
                if t.startswith("text"):
                    return col
                if t in ("integer", "bigint", "smallint"):
                    return f"round(NULLIF({col}, '')::numeric)::{t}"
                if t == "boolean":
                    return f"(NULLIF({col}, '') IN ('True', 'true', 't', '1'))"
                return f"NULLIF({col}, '')::{t}"
            select_exprs = [cast(col) for col in target_cols]
            target_cols += list(geom_sql.keys())
            select_exprs += list(geom_sql.values())
            update_cols = [col for col in target_cols if col not in key]
            conflict = (f"DO UPDATE SET {', '.join(f'{col}=EXCLUDED.{col}' for col in update_cols)}"
                        if do_update and update_cols else "DO NOTHING")
            cur.execute(f"INSERT INTO {table} ({', '.join(target_cols)}) SELECT {', '.join(select_exprs)} FROM {tmp} "
                        f"ON CONFLICT ({', '.join(key)}) {conflict}")
            n = cur.rowcount
    return n


def log_job(job: str, rows: int | None, status: str = "ok", message: str | None = None) -> None:
    execute("INSERT INTO ingest_log (job, finished_at, rows, status, message) VALUES (%s, now(), %s, %s, %s)",
            (job, rows, status, message))


def update_df(df: pd.DataFrame, table: str, key: str, columns: Sequence[str]) -> int:
    """UPDATE istniejących wierszy z DataFrame (przez tabelę tymczasową)."""
    if df.empty:
        return 0
    cols = [key, *[c for c in columns if c != key]]
    tmp = f"tmpu_{table}"
    with conn() as c:
        with c.cursor() as cur:
            types = {r[0]: r[1] for r in cur.execute(
                "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = %s::regclass AND attnum > 0", (table,)).fetchall()}
            cur.execute(f"CREATE TEMP TABLE {tmp} ({', '.join(f'{col} {types[col]}' for col in cols)}) ON COMMIT DROP")
            buf = io.StringIO()
            df[cols].to_csv(buf, index=False, header=False, na_rep="\\N")
            buf.seek(0)
            with cur.copy(f"COPY {tmp} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')") as cp:
                while data := buf.read(1 << 20):
                    cp.write(data)
            sets = ", ".join(f"{col} = s.{col}" for col in cols if col != key)
            cur.execute(f"UPDATE {table} t SET {sets} FROM {tmp} s WHERE t.{key} = s.{key}")
            return cur.rowcount
