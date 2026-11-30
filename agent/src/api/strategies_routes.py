"""Strategies page routes (under /api/desk/ so the hosted proxy forwards them).

    GET   /api/desk/strategies                     catalogue (owner: every profile; others: their own)
    POST  /api/desk/strategies                     {name, rules, notes?, source_url?} -> new lab strategy
    GET   /api/desk/strategies/{id}                detail: rules, tests, paper trades
    PATCH /api/desk/strategies/{id}                {name?, notes?, rules?, archived?}
    PUT   /api/desk/strategies/{id}/paper          {on: bool}
    PUT   /api/desk/strategies/{id}/live           always 409: trading is paper only
    POST  /api/desk/strategies/{id}/test           {years?, cost_pct?} -> job id
    POST  /api/desk/strategies/test                {rules, years?, cost_pct?} -> job id (try rules before saving)
    GET   /api/desk/strategies/jobs/{job_id}
    POST  /api/desk/strategies/{id}/scan-now       run today's paper scan for a lab strategy
    POST  /api/desk/strategies/import              {text?, url?} -> drafted rules to review (owner only: uses the AI model)
    GET   /api/desk/chart/strategies               strategies the chart can overlay (id, label, colour)
    GET   /api/desk/chart/signals?symbol=&ids=a,b  what each strategy predicted on that stock, and what happened
    GET   /api/desk/kronos/backfill                progress of the past-forecast backfill for the watchlist
    GET   /api/desk/tradingagents                  the TradingAgents indicator: service status and today's views
    POST  /api/desk/tradingagents/run              enrol and ask for the last closed session now (owner; window rules apply)
    GET   /api/desk/tradingagents/study            the pre-registered experiment's report (?fresh=1 skips the 1 h cache)
    GET   /api/desk/health                         the kill switch's verdict per strategy, live vs replay, Kronos split
    POST  /api/desk/health/check                   run the kill switch now (owner: every profile)
    GET   /api/desk/health/weekly                  the last weekly audit (?run=1 makes a fresh one)
    GET   /api/desk/strategy-rank/catalog          screener strategy picker: strategies with their research
    GET   /api/desk/strategy-rank?strategy=&universe=   a stock list ranked by one strategy (cached 30 min)

``?profile=<id>`` lets the owner act on another profile's strategy.
"""

from __future__ import annotations

import os
from typing import Any, Awaitable, Callable

from fastapi import Depends, FastAPI, HTTPException, Query

AuthDep = Callable[..., Awaitable[Any] | Any]


def _is_owner() -> bool:
    from src.alphadesk import profiles, users

    user = users.current_user()
    if user is not None:
        return user.role == "owner" and not user.must_change
    return profiles.current_id() is None


def _author() -> str:
    from src.alphadesk import profiles, users

    user = users.current_user()
    if user is not None:
        return user.username
    return profiles.current_id() or "owner"


def register_strategies_routes(app: FastAPI, require_auth: AuthDep) -> None:
    from src.alphadesk import profiles
    from src.alphadesk import strategies as S

    def bad(exc: Exception, code: int = 400) -> HTTPException:
        return HTTPException(status_code=code, detail=str(exc))

    def scoped(profile: str | None):
        """Run as another profile only for the owner; everyone else stays in their own."""
        if profile in (None, "", "owner"):
            if _is_owner():
                return profiles.use(None)
            return profiles.use(profiles.current_id())
        if not _is_owner():
            raise HTTPException(status_code=403, detail="Only the owner can change other people's strategies.")
        if profiles.get(profile) is None:
            raise HTTPException(status_code=404, detail="No such profile.")
        return profiles.use(profile)

    @app.get("/api/desk/strategy-rank/catalog", dependencies=[Depends(require_auth)])
    def strategy_rank_catalog() -> dict[str, Any]:
        from src.alphadesk import strategy_rank

        return {"ok": True, "data": {"strategies": strategy_rank.catalog(), "method": strategy_rank.RESEARCH["method"]}}

    @app.get("/api/desk/strategy-rank", dependencies=[Depends(require_auth)])
    def strategy_rank_list(
        strategy: str = Query(..., max_length=40), universe: str = Query("nifty100", max_length=32)
    ) -> dict[str, Any]:
        from src.alphadesk import strategy_rank
        from src.alphadesk.index_lists import UNIVERSES

        if strategy not in strategy_rank.STRATEGIES:
            raise HTTPException(status_code=404, detail=f"unknown strategy {strategy!r}")
        if universe not in UNIVERSES:
            raise HTTPException(status_code=400, detail=f"unknown universe {universe!r}")
        return {"ok": True, "data": strategy_rank.rank_universe(strategy, universe)}

    @app.get("/api/desk/strategies", dependencies=[Depends(require_auth)])
    def list_strategies() -> dict[str, Any]:
        return {"ok": True, "data": S.catalogue(include_all_profiles=_is_owner())}

    @app.post("/api/desk/strategies", dependencies=[Depends(require_auth)])
    def create(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return {"ok": True, "data": S.create_custom(body, author=_author())}
        except S.StrategyError as exc:
            raise bad(exc) from exc

    @app.post("/api/desk/strategies/test", dependencies=[Depends(require_auth)])
    def try_rules(body: dict[str, Any]) -> dict[str, Any]:
        try:
            jid = S.start_test(None, body.get("rules"), int(body.get("years") or 3),
                               float(body.get("cost_pct") if body.get("cost_pct") is not None else S.DEFAULT_COST_PCT))
        except (S.StrategyError, TypeError, ValueError) as exc:
            raise bad(exc) from exc
        return {"ok": True, "job_id": jid}

    @app.post("/api/desk/strategies/import", dependencies=[Depends(require_auth)])
    def import_strategy(body: dict[str, Any]) -> dict[str, Any]:
        if not _is_owner():
            raise HTTPException(status_code=403, detail="Importing with the AI model is for the owner. Build the rules by hand.")
        try:
            return {"ok": True, "data": S.draft_from_text(str(body.get("text") or ""),
                                                           url=(str(body.get("url")).strip() or None) if body.get("url") else None)}
        except S.StrategyError as exc:
            raise bad(exc) from exc

    @app.get("/api/desk/strategies/jobs/{job_id}", dependencies=[Depends(require_auth)])
    def get_job(job_id: str, profile: str | None = Query(None)) -> dict[str, Any]:
        # The owner can run a test in another profile; it's polled in that profile too.
        with scoped(profile):
            j = S.job(job_id)
        if j is None:
            raise HTTPException(status_code=404, detail="Test not found (the server may have restarted).")
        return {"ok": True, "data": j}

    @app.get("/api/desk/strategies/{sid}", dependencies=[Depends(require_auth)])
    def get_one(sid: str, profile: str | None = Query(None)) -> dict[str, Any]:
        with scoped(profile):
            return {"ok": True, "data": S.detail(sid)}

    @app.patch("/api/desk/strategies/{sid}", dependencies=[Depends(require_auth)])
    def edit(sid: str, body: dict[str, Any], profile: str | None = Query(None)) -> dict[str, Any]:
        with scoped(profile):
            try:
                return {"ok": True, "data": S.update_custom(sid, body)}
            except S.StrategyError as exc:
                raise bad(exc) from exc

    @app.put("/api/desk/strategies/{sid}/paper", dependencies=[Depends(require_auth)])
    def paper(sid: str, body: dict[str, Any], profile: str | None = Query(None)) -> dict[str, Any]:
        with scoped(profile):
            try:
                return {"ok": True, "data": S.set_paper(sid, bool(body.get("on")))}
            except S.StrategyError as exc:
                raise bad(exc) from exc

    @app.put("/api/desk/strategies/{sid}/live", dependencies=[Depends(require_auth)])
    def live(sid: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            S.set_live(sid, bool(body.get("on")))
        except S.StrategyError as exc:
            raise bad(exc, 409) from exc
        raise HTTPException(status_code=409, detail=S.LIVE_LOCKED_REASON)  # pragma: no cover

    @app.post("/api/desk/strategies/{sid}/test", dependencies=[Depends(require_auth)])
    def test(sid: str, body: dict[str, Any], profile: str | None = Query(None)) -> dict[str, Any]:
        with scoped(profile):
            from src.alphadesk import strategies_builtin as SB

            if sid in SB.TESTABLE:  # built-ins replay their own engines
                try:
                    jid = SB.start(sid, int(body.get("years") or 3), str(body.get("universe") or "nifty100"),
                                   int(body.get("sessions") or 40))
                except (S.StrategyError, TypeError, ValueError) as exc:
                    raise bad(exc) from exc
                return {"ok": True, "job_id": jid}
            rec = (S.detail(sid) or {}).get("strategy")
            if rec is None:
                raise HTTPException(status_code=404, detail="This strategy can't be tested on past prices.")
            try:
                jid = S.start_test(sid, rec["rules"], int(body.get("years") or 3),
                                   float(body.get("cost_pct") if body.get("cost_pct") is not None else S.DEFAULT_COST_PCT))
            except (S.StrategyError, TypeError, ValueError) as exc:
                raise bad(exc) from exc
        return {"ok": True, "job_id": jid}

    @app.post("/api/desk/strategies/{sid}/scan-now", dependencies=[Depends(require_auth)])
    def scan_now(sid: str, profile: str | None = Query(None)) -> dict[str, Any]:
        with scoped(profile):
            try:
                return {"ok": True, "data": S.paper_scan(sid)}
            except S.StrategyError as exc:
                raise bad(exc) from exc

    @app.get("/api/desk/chart/strategies", dependencies=[Depends(require_auth)])
    def chart_strategies() -> dict[str, Any]:
        from src.alphadesk import chart_signals

        return {"ok": True, "data": chart_signals.options()}

    @app.get("/api/desk/chart/signals", dependencies=[Depends(require_auth)])
    def chart_signal_lines(symbol: str = Query(..., min_length=1, max_length=20), ids: str = Query(""),
                           years: int = Query(3, ge=1, le=10)) -> dict[str, Any]:
        from src.alphadesk import chart_signals, profiles
        from src.alphadesk.cache import get_cached, set_cached

        wanted = [i.strip() for i in ids.split(",") if i.strip()][: chart_signals.MAX_STRATEGIES]
        key = {"ids": ",".join(sorted(wanted)), "years": years, "profile": profiles.current_id() or "owner"}
        try:
            # Replays only change once a day; live trades and Kronos forecasts are cheap to re-read.
            cached = get_cached("chart_signals", symbol, max_age_s=900, **key)
            if cached is not None:
                return {"ok": True, "data": cached, "cached": True}
            data = chart_signals.signals(symbol, wanted, years)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        set_cached("chart_signals", symbol, data, **key)
        return {"ok": True, "data": data, "cached": False}

    @app.get("/api/desk/kronos/backfill", dependencies=[Depends(require_auth)])
    def kronos_backfill_status() -> dict[str, Any]:
        from src.alphadesk import kronos_log

        return {"ok": True, "data": kronos_log.status()}

    @app.get("/api/desk/tradingagents", dependencies=[Depends(require_auth)])
    def tradingagents_status() -> dict[str, Any]:
        from src.alphadesk import ta_agents

        all_days = ta_agents.days()
        day = all_days[-1] if all_days else None
        data = ta_agents._load(day) if day else {}
        latest = {"day": day, "pool": data.get("pool") or [],
                  "answers": {k: {f: v.get(f) for f in ("verdict", "confidence", "reason", "leak_suspect", "error", "seconds")}
                              for k, v in (data.get("answers") or {}).items()}}
        return {"ok": True, "data": {**ta_agents.status(), "latest": latest, "days": len(all_days),
                                     "daily_max": ta_agents.DAILY_MAX, "prereg": ta_agents.PREREG}}

    @app.get("/api/desk/tradingagents/study", dependencies=[Depends(require_auth)])
    def tradingagents_study(fresh: int = Query(0)) -> dict[str, Any]:
        from src.alphadesk import ta_study

        try:
            return {"ok": True, "data": ta_study.report() if fresh else ta_study.cached_report()}
        except Exception as exc:  # noqa: BLE001 - e.g. no NSE store on this machine
            return {"ok": False, "error": f"study unavailable: {exc}"[:300]}

    @app.post("/api/desk/tradingagents/run", dependencies=[Depends(require_auth)])
    def tradingagents_run() -> dict[str, Any]:
        from src.alphadesk import ta_agents
        from src.alphadesk.board_jobs import load_last

        if not _is_owner():
            raise HTTPException(status_code=403, detail="Only the owner can start TradingAgents (it uses the AI budget).")
        from src.alphadesk.index_lists import UNIVERSES

        boards = [b for b in (load_last(u) for u in ["core", *UNIVERSES]) if b]
        board = max(boards, key=lambda b: str(b.get("scanned_at") or ""), default={})
        return {"ok": True, "data": ta_agents.run_daily(board.get("rows") or [])}

    @app.get("/api/desk/health", dependencies=[Depends(require_auth)])
    def get_health(profile: str | None = Query(None)) -> dict[str, Any]:
        from src.alphadesk import health

        with scoped(profile):
            rows = [{"id": sid, "paper": S.paper_on(sid),
                     "auto_paused": (S._load()["switches"].get(sid) or {}).get("auto_paused"),
                     **health.strategy_health(sid)}
                    for sid in list(S.BUILTINS) + [c["id"] for c in S._load()["custom"] if not c.get("archived")]]
            return {"ok": True, "data": {"strategies": rows, "kronos": health.kronos_split(), "rule": health.RULE_TEXT}}

    @app.post("/api/desk/health/check", dependencies=[Depends(require_auth)])
    def run_health() -> dict[str, Any]:
        from src.alphadesk import health

        if _is_owner():
            out = health.check_all_profiles()
        else:
            out = {"you": health.check()}
        return {"ok": True, "data": {k: [{x: r.get(x) for x in ("id", "paper", "action", "verdict", "auto_paused")}
                                         for r in v] for k, v in out.items()}}

    @app.get("/api/desk/health/weekly", dependencies=[Depends(require_auth)])
    def get_weekly(run: int = Query(0), profile: str | None = Query(None)) -> dict[str, Any]:
        from src.alphadesk import health

        with scoped(profile):
            return {"ok": True, "data": health.weekly() if run else health.last_weekly()}

    if os.environ.get("STRATEGY_SCHEDULER", os.environ.get("INTRADAY_SCHEDULER", "")) == "1":
        S.start_scheduler()
        import threading

        def first_check() -> None:  # apply the audit pauses and the kill switch at start-up, not only after 15:45
            try:
                from src.alphadesk import health

                health.check_all_profiles()
            except Exception:  # noqa: BLE001
                import logging

                logging.getLogger(__name__).warning("start-up health check failed", exc_info=True)

        threading.Thread(target=first_check, daemon=True, name="health-first-check").start()

    if os.environ.get("KRONOS_BACKFILL", os.environ.get("STRATEGY_SCHEDULER", os.environ.get("INTRADAY_SCHEDULER", ""))) == "1":
        from src.alphadesk import kronos_log

        kronos_log.start_backfill()  # past Kronos forecasts for the watchlist, outside market hours
