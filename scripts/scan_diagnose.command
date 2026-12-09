#!/bin/bash
# Read-only timing check of the hosted scan: which price source serves, how fresh the NSE store is,
# seconds per stock for prices and for the AI forecast. Changes nothing on the server.
cd "$(dirname "$0")/.." || exit 1
H="$(cat scripts/.deploy_host 2>/dev/null)"; [ -n "$H" ] || { echo "no scripts/.deploy_host"; read -r; exit 1; }
OUT="logs/scan_diagnose.txt"; mkdir -p logs
ssh "$H" "cd /opt/vibe-trading/deploy/alphadesk && docker compose exec -T alphadesk-api python -" > "$OUT" 2>&1 <<'PY'
import time, logging, os, glob, json
logging.basicConfig(level=logging.INFO, format="%(message)s")
for n in ("httpx", "urllib3", "yfinance", "matplotlib"):
    logging.getLogger(n).setLevel(logging.WARNING)
from backtest.loaders import nse_store
from src.alphadesk import nse_daily
p = nse_store.store_dir() / "bars.parquet"
print("NSE store:", p, "exists:", p.exists(), "last day:", nse_daily.store_last_day())
from backtest.loaders.registry import fetch_chain
from src.alphadesk.analysis import period_to_dates, analyze_symbol
syms = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "BPCL", "IOC", "HYUNDAI", "BAJAJHLDNG"]
a, b = period_to_dates("6mo")
t = time.time(); fr, src = fetch_chain("india_equity", [s + ".NS" for s in syms[:3]], a, b, interval="1D")
print(f"chain served by: {src!r} in {time.time()-t:.2f}s for 3 symbols")
t = time.time(); ok = 0
for s in syms:
    try:
        analyze_symbol(s, period="6mo"); ok += 1
    except Exception as e:
        print("analysis fail", s, str(e)[:100])
print(f"analysis: {ok}/{len(syms)} in {time.time()-t:.1f}s")
from src.alphadesk import kronos_service as K
t = time.time()
try:
    K.get_predictor(); print(f"kronos load {time.time()-t:.1f}s")
    for s in ("RELIANCE", "TCS"):
        t = time.time(); K.forecast_symbol(s, lookback=400, pred_len=15, interval="1d", period="2y"); print(f"kronos forecast {s}: {time.time()-t:.1f}s")
except Exception as e:
    print("kronos error:", str(e)[:200])
import multiprocessing; print("cpus visible:", multiprocessing.cpu_count(), "torch threads:", __import__("torch").get_num_threads())
cache = os.path.expanduser("~/.vibe-trading/alphadesk/cache")
print("cache files today (kronos):", len([f for f in glob.glob(cache + "/**/*kronos*", recursive=True)]))
PY
echo "exit: $?" >> "$OUT"
ssh "$H" "cd /opt/vibe-trading/deploy/alphadesk && docker compose logs --tail 300 alphadesk-api 2>&1 | grep -iE 'data chain|yahoo|kronos|board|scan|nse' | tail -40" >> "$OUT" 2>&1
echo "Saved to $OUT"
