"""Live prices and server health for the desk. Read only; nothing here trades.

    GET /api/desk/ticks?symbols=A,B            latest price for each symbol (one call, shared with other viewers)
    POST /api/desk/ticks/ticket                single-use ticket for the stream
    GET /api/desk/ticks/stream?symbols=A,B     server-sent events: ``tick`` per price change, ``hello`` first
    GET /api/desk/health                       one place to see what is up: Kite login, price hub, jobs, scheduler

Prices come from Kite and only the owner's desk may show them, so others get an empty answer with a reason.
The stream authenticates with a single-use ticket (``POST /api/desk/ticks/ticket``) because a browser EventSource
cannot send a header.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Awaitable, Callable

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

AuthDep = Callable[..., Awaitable[Any] | Any]
KEEPALIVE_S = 15.0
NOT_OWNER = "Live prices are for the owner's account."


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def register_ticks_routes(app: FastAPI, require_auth: AuthDep, require_stream_auth: AuthDep) -> None:
    from src.alphadesk import tick_hub, wealth as W

    @app.get("/api/desk/ticks", dependencies=[Depends(require_auth)])
    def get_ticks(symbols: str = Query("", max_length=1200)) -> dict[str, Any]:
        syms = tick_hub.parse_symbols(symbols)
        if not W.is_owner():
            return {"ok": True, "data": {"ticks": {}, "reason": NOT_OWNER}}
        ticks = tick_hub.hub().snapshot(syms) if syms else {}
        return {"ok": True, "data": {"ticks": ticks, "reason": None if ticks or not syms else "No live prices right now."}}

    @app.post("/api/desk/ticks/ticket", dependencies=[Depends(require_auth)])
    def mint_ticket() -> dict[str, str]:
        """A single-use ticket for the stream below. Under /api/desk so the hosted proxy forwards it."""
        from src.api.security import _mint_sse_ticket

        if not W.is_owner():
            raise HTTPException(status_code=403, detail=NOT_OWNER)
        return {"ticket": _mint_sse_ticket()}

    @app.get("/api/desk/ticks/stream", dependencies=[Depends(require_stream_auth)])
    async def stream_ticks(request: Request, symbols: str = Query("", max_length=1200)) -> StreamingResponse:
        syms = tick_hub.parse_symbols(symbols)
        if not syms:
            raise HTTPException(status_code=400, detail="symbols required")
        if not W.is_owner():
            raise HTTPException(status_code=403, detail=NOT_OWNER)
        viewer = tick_hub.hub().add(syms, asyncio.get_running_loop())

        async def gen():
            try:
                yield _sse("hello", {"symbols": syms, "kite": W.kite_state().get("connected", False)})
                while True:
                    try:
                        tick = await asyncio.wait_for(viewer.queue.get(), timeout=KEEPALIVE_S)
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            return
                        yield ": keepalive\n\n"
                        continue
                    yield _sse("tick", tick)
            finally:
                viewer.close()

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/desk/health", dependencies=[Depends(require_auth)])
    def health() -> dict[str, Any]:
        from src.alphadesk import board_jobs

        owner = W.is_owner()
        running = [j for j in board_jobs._JOBS.values() if j["status"] == "running"]  # noqa: SLF001
        data: dict[str, Any] = {
            "time": time.time(),
            "jobs": {"running": len(running), "kinds": sorted({j["kind"] for j in running})},
            "scheduler": os.environ.get("INTRADAY_SCHEDULER", "") == "1",
        }
        if owner:
            data["kite"] = W.kite_state()
            data["ticks"] = tick_hub.hub().health()
        return {"ok": True, "data": data}
