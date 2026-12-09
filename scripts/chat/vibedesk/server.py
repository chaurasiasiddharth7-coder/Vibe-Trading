"""VibeDesk MCP: read-only tools that let the chat (chat.fairscoreguide.com) see Sid's paper-trading desk.

Two sources:
  * AlphaDesk API (desk.fairscoreguide.com backend, reached inside Docker at DESK_URL) - GET routes only, from a fixed list.
  * The VT engine's published report data (/opt/vt_engine/www/api, mounted read-only at VT_DIR).

Paper only. There is no tool that places, changes or cancels anything, and no tool reads holdings, wealth, tax,
users or the live-trading screens: those stay out of a chat that runs on outside models.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

DESK_URL = os.environ.get("DESK_URL", "http://alphadesk-api:8899").rstrip("/")
DESK_KEY = os.environ.get("DESK_KEY", "")
VT_DIR = Path(os.environ.get("VT_DIR", "/vt/api"))
VT_LOG = Path(os.environ.get("VT_LOG", "/vt/daily.log"))
MAX_CHARS = 14000

INSTRUCTIONS = (
    "Sid's paper-trading desk (NSE, India). Two systems: AlphaDesk (signal board, strategies, intraday, BTST, "
    "Kronos and TradingAgents indicators) and the VT engine (STRAT_01..16 swing/ORB paper strategies). "
    "Everything is PAPER trading; never suggest placing real orders. Prefer these tools over memory for anything "
    "about today's board, suggestions, positions or strategy health, and say which tool a number came from. "
    "A strategy that hasn't passed its test (fewer than 100 trades, or not beating random entries) is unproven: say so."
)

mcp = FastMCP("vibedesk", instructions=INSTRUCTIONS, host="0.0.0.0", port=8002, stateless_http=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


def _trim(obj: Any) -> str:
    s = json.dumps(obj, default=str, ensure_ascii=False, separators=(",", ":"))
    return s if len(s) <= MAX_CHARS else s[:MAX_CHARS] + f'..."[truncated, {len(s)} chars total]"'


import re

_ID = re.compile(r"^[A-Za-z0-9_&.\-]{1,40}$")


def _safe(x: str) -> str:
    """Ids and symbols go into URL paths: letters, digits and _ & . - only, so nothing can reach another route."""
    if not _ID.match(x or "") or ".." in x:
        raise ValueError(f"not a valid id or symbol: {x!r}")
    return x


def _desk(path: str, **params: Any) -> Any:
    params = {k: v for k, v in params.items() if v not in (None, "")}
    h = {"Authorization": f"Bearer {DESK_KEY}"} if DESK_KEY else {}
    r = httpx.get(f"{DESK_URL}{path}", params=params, headers=h, timeout=60)
    if r.status_code != 200:
        return {"error": f"desk answered {r.status_code}", "detail": r.text[:300]}
    return r.json()


BOARD_FIELDS = ("symbol", "name", "side", "score", "verdict", "votes", "price", "entry", "stop", "target", "rr",
                "kronos_change_pct", "ta", "reasons", "cautions", "sector", "as_of", "asset_class")


@mcp.tool()
def signal_board(universe: str = "core", side: str = "", limit: int = 25) -> str:
    """Today's AlphaDesk signal board (the last scan) for a universe ('core' or one from list_universes).
    Optional side='LONG' or 'SHORT'. Rows are sorted by score, best first."""
    d = _desk("/api/desk/board/last", universe=universe)
    data = d.get("data", d) if isinstance(d, dict) else d
    rows = (data or {}).get("rows") or []
    if side:
        rows = [r for r in rows if str(r.get("side", "")).upper() == side.upper()]
    rows = sorted(rows, key=lambda r: -(r.get("score") or 0))[: max(1, min(limit, 60))]
    slim = [{k: r.get(k) for k in BOARD_FIELDS if k in r} for r in rows]
    return _trim({"universe": universe, "scanned_at": (data or {}).get("scanned_at"), "as_of": (data or {}).get("as_of"),
                  "rows": slim})


@mcp.tool()
def find_on_board(symbol: str, universe: str = "core") -> str:
    """Look up one stock (NSE symbol, e.g. RELIANCE) on the last signal board: its score, votes, entry, stop, target."""
    d = _desk("/api/desk/board/last", universe=universe)
    data = d.get("data", d) if isinstance(d, dict) else d
    hit = [r for r in (data or {}).get("rows") or [] if str(r.get("symbol", "")).upper() == symbol.upper()]
    return _trim(hit[0] if hit else {"symbol": symbol.upper(), "found": False, "universe": universe,
                                     "hint": "not on this board; try another universe from list_universes"})


@mcp.tool()
def list_universes() -> str:
    """The stock lists the desk can scan (core, Nifty 50, sector lists ...)."""
    return _trim(_desk("/api/desk/universes"))


@mcp.tool()
def desk_suggestions() -> str:
    """The desk's current suggestions (ideas it flags for attention)."""
    return _trim(_desk("/api/desk/suggestions"))


@mcp.tool()
def desk_brief() -> str:
    """The desk's daily brief: market context and what changed."""
    return _trim(_desk("/api/desk/brief"))


@mcp.tool()
def paper_trades() -> str:
    """Signal-board paper trades: open and recent closed, with P&L (paper only)."""
    return _trim(_desk("/api/desk/board/paper"))


@mcp.tool()
def strategies() -> str:
    """Every AlphaDesk strategy: paper on/off, test results, health and kill-switch status."""
    return _trim(_desk("/api/desk/strategies"))


@mcp.tool()
def strategy_detail(strategy_id: str) -> str:
    """One AlphaDesk strategy in detail (rules, tests, live record). Use ids from strategies()."""
    return _trim(_desk(f"/api/desk/strategies/{_safe(strategy_id)}"))


@mcp.tool()
def strategy_health() -> str:
    """Kill-switch view: which strategies are losing beyond chance and are paused."""
    return _trim(_desk("/api/desk/health"))


@mcp.tool()
def scorecard() -> str:
    """The desk's scorecard of how its calls have done."""
    return _trim(_desk("/api/desk/scorecard"))


@mcp.tool()
def chart_signals(symbol: str, strategy_ids: str = "") -> str:
    """Past signals for one stock (entries, stops, targets, outcomes), optionally only some strategies (comma-separated ids)."""
    return _trim(_desk("/api/desk/chart/signals", symbol=symbol.upper(), ids=strategy_ids))


@mcp.tool()
def quotes(symbols: str) -> str:
    """Latest prices for comma-separated NSE symbols, plus the main indices."""
    return _trim(_desk("/api/desk/quotes", symbols=symbols.upper(), indices=1))


@mcp.tool()
def sentiment(symbol: str) -> str:
    """News sentiment the desk has for one stock."""
    return _trim(_desk(f"/api/desk/sentiment/{_safe(symbol.upper())}"))


@mcp.tool()
def intraday_watchlist() -> str:
    """Today's intraday (opening-range) watchlist and its paper status."""
    return _trim(_desk("/api/desk/intraday/watchlist"))


@mcp.tool()
def btst_today() -> str:
    """Today's BTST (buy today, sell tomorrow) paper picks."""
    return _trim(_desk("/api/desk/btst/today"))


@mcp.tool()
def tradingagents_experiment() -> str:
    """The TradingAgents experiment: latest views and the pre-registered study's verdict so far."""
    return _trim({"latest": _desk("/api/desk/tradingagents"), "study": _desk("/api/desk/tradingagents/study")})


# --------------------------------------------------------------------------- VT engine (read-only files)
def _vt_files() -> list[str]:
    if not VT_DIR.is_dir():
        return []
    return sorted(str(p.relative_to(VT_DIR)) for p in VT_DIR.rglob("*.json"))


@mcp.tool()
def vt_files() -> str:
    """The VT engine's published data files (positions, per-strategy rankings, ORB ...). Read one with vt_read."""
    return _trim(_vt_files())


@mcp.tool()
def vt_read(name: str) -> str:
    """Read one VT engine data file by the name vt_files lists (e.g. positions.json, rank/STRAT_05_BREAKOUT52.json)."""
    if name not in _vt_files():
        return _trim({"error": "unknown file", "files": _vt_files()})
    return _trim(json.loads((VT_DIR / name).read_text()))


@mcp.tool()
def vt_positions() -> str:
    """VT engine's open paper positions and pending orders (positions.json)."""
    p = VT_DIR / "positions.json"
    return _trim(json.loads(p.read_text()) if p.exists() else {"error": "positions.json not found"})


@mcp.tool()
def vt_run_log(lines: int = 40) -> str:
    """Tail of the VT engine's daily run log: did today's run work, data source, errors."""
    if not VT_LOG.exists():
        return "no log"
    t = VT_LOG.read_text(errors="ignore").splitlines()[-max(5, min(lines, 200)):]
    return "\n".join(t)[-MAX_CHARS:]


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
