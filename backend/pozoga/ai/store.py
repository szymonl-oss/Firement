"""Tabele warstwy AI: rozmowy z asystentem, rejestr wywołań modelu (koszty, limit dobowy), propozycje do akceptacji."""
from __future__ import annotations

import json
import os

from .. import db

DDL = """
CREATE TABLE IF NOT EXISTS ai_conversation (id bigserial PRIMARY KEY, user_id int, incident_id bigint, area_id text,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS ai_message (id bigserial PRIMARY KEY, conversation_id bigint NOT NULL, role text NOT NULL,
  text text NOT NULL, data jsonb, at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ai_message_conv ON ai_message (conversation_id, id);
CREATE TABLE IF NOT EXISTS ai_call (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), user_id int,
  purpose text NOT NULL, provider text NOT NULL, model text, input_tokens int, output_tokens int, cache_read int,
  cache_write int, ms int, ok boolean NOT NULL DEFAULT true, error text);
CREATE INDEX IF NOT EXISTS ai_call_at ON ai_call (at);
CREATE TABLE IF NOT EXISTS ai_proposal (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), incident_id bigint,
  area_id text, kind text NOT NULL, title text NOT NULL, params jsonb NOT NULL DEFAULT '{}', reason text, evidence jsonb,
  source text NOT NULL DEFAULT 'chat', dedup text, provider text, status text NOT NULL DEFAULT 'oczekuje',
  decided_by int, decided_at timestamptz, decision_note text, expires_at timestamptz);
CREATE INDEX IF NOT EXISTS ai_proposal_open ON ai_proposal (status, incident_id);
CREATE UNIQUE INDEX IF NOT EXISTS ai_proposal_dedup ON ai_proposal (dedup) WHERE status = 'oczekuje';
-- rój agentów (H1): kto zaproponował, priorytet, czynność automatyczna, uwagi krytyka
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS agent text;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS priority int NOT NULL DEFAULT 30;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS auto boolean NOT NULL DEFAULT false;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS critique jsonb;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS superseded_by bigint;
-- etap I: autonomia czynności operacyjnych „z oknem Cofnij” — rejestr skutków i okno potwierdzenia
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS effects jsonb;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS confirm_by timestamptz;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS confirmed_at timestamptz;
ALTER TABLE ai_proposal ADD COLUMN IF NOT EXISTS confirmed_by int;
CREATE TABLE IF NOT EXISTS swarm_fact (incident_id bigint, area_id text, agent text NOT NULL, key text NOT NULL,
  value jsonb NOT NULL, at timestamptz NOT NULL DEFAULT now(), valid_to timestamptz);
CREATE UNIQUE INDEX IF NOT EXISTS swarm_fact_key ON swarm_fact (coalesce(incident_id, 0), coalesce(area_id, ''), key);
CREATE TABLE IF NOT EXISTS swarm_trace (id bigserial PRIMARY KEY, tick_at timestamptz NOT NULL, agent text NOT NULL,
  incident_id bigint, ms int, created int NOT NULL DEFAULT 0, facts int NOT NULL DEFAULT 0, skipped jsonb, error text);
CREATE INDEX IF NOT EXISTS swarm_trace_inc ON swarm_trace (incident_id, id);
CREATE INDEX IF NOT EXISTS swarm_trace_at ON swarm_trace (tick_at);
CREATE TABLE IF NOT EXISTS swarm_autonomy (scope text NOT NULL, agent text NOT NULL, level text NOT NULL,
  by_user int, at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (scope, agent));
ALTER TABLE op_log ADD COLUMN IF NOT EXISTS retracted_at timestamptz;
ALTER TABLE op_log ADD COLUMN IF NOT EXISTS retracted_by int;
"""
_DONE = False

# szacunkowe ceny (USD za 1 mln tokenów) — tylko do orientacyjnego kosztu w panelu; nadpisywalne zmiennymi
PRICE_IN = float(os.environ.get("POZOGA_AI_PRICE_IN", "5"))
PRICE_OUT = float(os.environ.get("POZOGA_AI_PRICE_OUT", "25"))


def ensure() -> None:
    global _DONE
    if not _DONE:
        from .. import live
        live.ensure()
        db.execute(DDL)
        from . import evidence
        evidence._DONE = False
        evidence.ensure()          # kolumny podstawy (basis, labels) i dziennik odrzuconych propozycji
        _DONE = True


def daily_limit() -> int:
    try:
        return int(os.environ.get("POZOGA_AI_DAILY_LIMIT", "300"))
    except ValueError:
        return 300


def used_today(provider: str = "anthropic") -> int:
    ensure()
    return db.query_rows("SELECT count(*) n FROM ai_call WHERE provider = %s AND at >= date_trunc('day', now())",
                         (provider,))[0]["n"]


def record_call(purpose: str, provider: str, model: str | None, usage: dict | None, ms: int, user: dict | None = None,
                ok: bool = True, error: str | None = None) -> None:
    ensure()
    u = usage or {}
    db.execute("""INSERT INTO ai_call (user_id, purpose, provider, model, input_tokens, output_tokens, cache_read, cache_write,
                                       ms, ok, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
               ((user or {}).get("id"), purpose, provider, model, u.get("input_tokens"), u.get("output_tokens"),
                u.get("cache_read"), u.get("cache_write"), ms, ok, (error or "")[:500] or None))


def stats(days: int = 1) -> dict:
    ensure()
    r = db.query_rows("""SELECT count(*) calls, coalesce(sum(input_tokens), 0) tin, coalesce(sum(output_tokens), 0) tout,
                                coalesce(sum(cache_read), 0) cr, count(*) FILTER (WHERE NOT ok) errors
                         FROM ai_call WHERE provider = 'anthropic' AND at >= date_trunc('day', now()) - %s * interval '1 day'""",
                      (days - 1,))[0]
    cost = (r["tin"] * PRICE_IN + r["cr"] * PRICE_IN * 0.1 + r["tout"] * PRICE_OUT) / 1e6
    return {"calls": r["calls"], "input_tokens": r["tin"], "output_tokens": r["tout"], "cache_read": r["cr"],
            "errors": r["errors"], "cost_usd_est": round(cost, 3)}


# ------------------------------------------------------------------ rozmowy
def conversation(user: dict | None, conv_id: int | None, incident_id: int | None, area_id: str | None) -> int:
    ensure()
    if conv_id:
        r = db.query_rows("SELECT id, user_id FROM ai_conversation WHERE id = %s", (conv_id,))
        if r and r[0]["user_id"] == (user or {}).get("id"):
            return r[0]["id"]
    return db.query_rows("INSERT INTO ai_conversation (user_id, incident_id, area_id) VALUES (%s, %s, %s) RETURNING id",
                         ((user or {}).get("id"), incident_id, area_id))[0]["id"]


def history(conv_id: int, limit: int = 12) -> list[dict]:
    rows = db.query_rows("""SELECT role, text, data, at FROM (SELECT * FROM ai_message WHERE conversation_id = %s
                            ORDER BY id DESC LIMIT %s) x ORDER BY at, role DESC""", (conv_id, limit))
    return [{"role": r["role"], "text": r["text"], "data": r["data"], "at": r["at"].isoformat()} for r in rows]


def add_message(conv_id: int, role: str, text: str, data: dict | None = None) -> None:
    db.execute("INSERT INTO ai_message (conversation_id, role, text, data) VALUES (%s, %s, %s, %s::jsonb)",
               (conv_id, role, text[:20000], json.dumps(data, ensure_ascii=False, default=str) if data else None))
    db.execute("UPDATE ai_conversation SET updated_at = now() WHERE id = %s", (conv_id,))
