"""Routes for the order block suggestion page (Suggestions > Order blocks > full page).

    GET  /api/desk/orderblock/desk?universe=fno     market tiles, Liquidity Board, Setups, Market X-Ray rows
    GET  /api/desk/orderblock/chart/{symbol}?interval=1d|5m   candles with blocks, liquidity, gaps and the plan
    GET  /api/desk/orderblock/options/{symbol}      option walls, PCR and max pain (owner's Kite login)

Read-only suggestions. Nothing here places an order.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Awaitable, Callable

from fastapi import Depends, FastAPI, HTTPException, Query

logger = logging.getLogger(__name__)
_SYMBOL = re.compile(r"[A-Z0-9&_-]{1,20}")


def _symbol(raw: str) -> str:
    s = (raw or "").upper().strip().replace(".NS", "")
    if not _SYMBOL.fullmatch(s):
        raise HTTPException(status_code=400, detail="Pick an NSE symbol like RELIANCE.")
    return s


def register_order_block_routes(app: FastAPI, require_auth: Callable[..., Awaitable[Any] | Any]) -> None:
    from src.alphadesk import order_block_desk as D

    @app.get("/api/desk/orderblock/desk", dependencies=[Depends(require_auth)])
    def orderblock_desk(universe: str = Query("fno", max_length=24)) -> dict[str, Any]:
        from src.alphadesk.index_lists import UNIVERSES

        if universe != "fno" and universe not in UNIVERSES:
            raise HTTPException(status_code=400, detail="Pick fno or a stock list such as nifty200.")
        try:
            return {"ok": True, "data": D.desk(universe)}
        except Exception as exc:
            logger.exception("order block desk failed for %s", universe)
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/desk/orderblock/chart/{symbol}", dependencies=[Depends(require_auth)])
    def orderblock_chart(symbol: str, interval: str = Query("1d", pattern="^(1d|5m)$")) -> dict[str, Any]:
        sym = _symbol(symbol)
        try:
            return {"ok": True, "data": D.chart(sym, interval)}
        except Exception as exc:
            logger.exception("order block chart failed for %s", sym)
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/api/desk/orderblock/options/{symbol}", dependencies=[Depends(require_auth)])
    def orderblock_options(symbol: str) -> dict[str, Any]:
        sym = _symbol(symbol)
        try:
            return {"ok": True, "data": D.options(sym)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("order block options failed for %s", sym)
            raise HTTPException(status_code=503, detail=str(exc)) from exc
