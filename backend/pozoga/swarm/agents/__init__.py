"""Rejestracja agentów roju (kolejność w takcie: `Agent.order`)."""
from . import legacy  # noqa: F401
from . import critic, forecast, initial, optimizer, water  # noqa: F401
from . import country, kw  # noqa: F401,E402 — szczeble KW i kraj (po agentach zdarzenia: kolejność importu)
