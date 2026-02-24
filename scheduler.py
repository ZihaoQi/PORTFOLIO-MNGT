"""
Main Scheduler / Orchestrator
==============================
Runs both trading systems on a schedule.
Can be run as a standalone script or via cron/Task Scheduler.

Schedule:
  - Alpha Engine: Monthly rebalance (first trading day of month)
  - Arbitrage Engine: Every 5 minutes during market hours
  - Pair refresh: Weekly (Sunday night)
  - Macro regime check: Daily pre-market

Usage:
    # Run both systems once (dry run)
    python scheduler.py --mode once --dry-run
    
    # Run live scheduler
    python scheduler.py --mode live
    
    # Run only alpha
    python scheduler.py --mode alpha --dry-run
    
    # Run only arb
    python scheduler.py --mode arb --dry-run
"""

import argparse
import time
import signal
import sys
from datetime import datetime, time as dt_time
import pytz

try:
    import schedule
except ImportError:
    print("Installing schedule library...")
    import subprocess
    subprocess.run([sys.executable, "-m", "pip", "install", "schedule"], check=True)
    import schedule

from system1_alpha.alpha_engine import AlphaEngine
from system2_arbitrage.arb_engine import ArbitrageEngine
from data_layer.macro import MacroRegimeClassifier
from utils.logger import get_logger

log = get_logger(__name__)

# ─── Market Hours ─────────────────────────────────────────────────────────────

US_TZ = pytz.timezone("America/New_York")
HK_TZ = pytz.timezone("Asia/Hong_Kong")
EU_TZ = pytz.timezone("Europe/London")

US_OPEN = dt_time(9, 30)
US_CLOSE = dt_time(16, 0)
HK_OPEN = dt_time(9, 30)
HK_CLOSE = dt_time(16, 0)
EU_OPEN = dt_time(8, 0)
EU_CLOSE = dt_time(16, 30)


def is_us_market_hours() -> bool:
    now_ny = datetime.now(US_TZ)
    if now_ny.weekday() >= 5:  # Weekend
        return False
    return US_OPEN <= now_ny.time() <= US_CLOSE


def is_any_market_open() -> bool:
    """True if any of US, HK, or EU markets are currently open."""
    now_ny = datetime.now(US_TZ)
    now_hk = datetime.now(HK_TZ)
    now_eu = datetime.now(EU_TZ)
    
    if now_ny.weekday() >= 5:
        return False  # All closed on weekends
    
    us_open = US_OPEN <= now_ny.time() <= US_CLOSE
    hk_open = HK_OPEN <= now_hk.time() <= HK_CLOSE
    eu_open = EU_OPEN <= now_eu.time() <= EU_CLOSE
    
    return us_open or hk_open or eu_open


def is_first_trading_day_of_month() -> bool:
    """Approximate: true on the first weekday of the month."""
    now = datetime.now()
    if now.weekday() >= 5:
        return False
    return now.day <= 3  # First 3 days of month (accounts for weekends)


# ─── Scheduled Jobs ───────────────────────────────────────────────────────────

alpha_engine = None
arb_engine = None


def init_engines(dry_run: bool):
    global alpha_engine, arb_engine
    alpha_engine = AlphaEngine()
    arb_engine = ArbitrageEngine()
    log.info(f"Engines initialized (dry_run={dry_run})")


def run_macro_check():
    """Daily macro regime check."""
    log.info("--- Daily Macro Check ---")
    try:
        classifier = MacroRegimeClassifier()
        regime, details = classifier.classify()
        log.info(f"Current regime: {regime}")
        log.info(f"Preferred sectors: {details.get('preferred_sectors')}")
        log.info(f"Avoid sectors: {details.get('avoid_sectors')}")
    except Exception as e:
        log.error(f"Macro check failed: {e}")


def run_alpha_rebalance(dry_run: bool = True):
    """Monthly alpha portfolio rebalance."""
    log.info("--- Alpha Engine: Monthly Rebalance ---")
    if not alpha_engine:
        log.error("Alpha engine not initialized")
        return
    try:
        portfolio = alpha_engine.run()
        log.info(f"Alpha rebalance complete. {len(portfolio)} positions selected.")
        
        if not dry_run and not portfolio.empty:
            # Get account and current positions
            from data_layer.ibkr_feed import IBKRFeed
            with IBKRFeed() as feed:
                account = feed.get_account_summary()
                positions = feed.get_positions()
                nav = account.get("net_liquidation", 0)
            
            if nav > 0:
                trades = alpha_engine.get_rebalance_trades(positions, portfolio, nav)
                log.info(f"Rebalance trades:\n{trades.to_string()}")
                # Execute trades via IBKR
                # TODO: Add execution logic here
            else:
                log.warning("NAV is 0 — skipping execution")
        elif dry_run:
            log.info("[DRY RUN] No trades executed")
    except Exception as e:
        log.error(f"Alpha rebalance failed: {e}", exc_info=True)


def run_arb_scan(dry_run: bool = True):
    """Regular arbitrage scan (runs every N minutes during market hours)."""
    if not is_any_market_open():
        log.debug("Markets closed — skipping arb scan")
        return
    
    log.info("--- Arbitrage Scan ---")
    if not arb_engine:
        log.error("Arbitrage engine not initialized")
        return
    try:
        signals = arb_engine.run_once(dry_run=dry_run)
        actionable = signals[signals["signal"] != "HOLD"] if not signals.empty else signals
        if not actionable.empty:
            log.info(f"Actionable signals: {len(actionable)}")
    except Exception as e:
        log.error(f"Arb scan failed: {e}", exc_info=True)


def run_pair_refresh():
    """Weekly pair universe refresh."""
    log.info("--- Weekly Pair Refresh ---")
    if arb_engine:
        arb_engine._pairs_df = None  # Force refresh
        log.info("Pair cache cleared — will refresh on next scan")


# ─── Graceful Shutdown ────────────────────────────────────────────────────────

_running = True


def shutdown_handler(signum, frame):
    global _running
    log.info("Shutdown signal received — stopping scheduler")
    _running = False


signal.signal(signal.SIGINT, shutdown_handler)
signal.signal(signal.SIGTERM, shutdown_handler)


# ─── Main Entry Point ─────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Trading System Scheduler")
    parser.add_argument("--mode", choices=["once", "live", "alpha", "arb", "backtest"],
                        default="once", help="Run mode")
    parser.add_argument("--dry-run", action="store_true", default=True,
                        help="Paper mode: generate signals but don't execute orders")
    parser.add_argument("--live-trading", action="store_true",
                        help="Enable real order execution (overrides --dry-run)")
    args = parser.parse_args()

    dry_run = not args.live_trading  # Default to paper trading

    if args.live_trading:
        log.warning("⚠️  LIVE TRADING ENABLED — real orders will be placed!")
        confirm = input("Type 'CONFIRM' to proceed with live trading: ")
        if confirm != "CONFIRM":
            log.info("Aborted")
            sys.exit(0)

    log.info(f"Starting trading system | mode={args.mode} | dry_run={dry_run}")
    init_engines(dry_run)

    if args.mode == "once":
        # Run everything once and exit
        log.info("=== Single Run Mode ===")
        run_macro_check()
        run_alpha_rebalance(dry_run)
        run_arb_scan(dry_run)
        log.info("=== Single run complete ===")

    elif args.mode == "alpha":
        log.info("=== Alpha Only Mode ===")
        run_alpha_rebalance(dry_run)

    elif args.mode == "arb":
        log.info("=== Arbitrage Only Mode ===")
        arb_engine.run_live(dry_run=dry_run, max_iterations=1)

    elif args.mode == "backtest":
        log.info("=== Backtest Mode ===")
        from data_layer.ibkr_feed import fetch_price_matrix
        from backtest.backtester import AlphaBacktester, print_stats
        from data_layer.technical import compute_momentum_scores

        symbols = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META",
                   "JPM", "BAC", "GS", "XOM", "CVX", "JNJ", "PFE",
                   "HD", "WMT", "SPY"]

        log.info("Fetching 5-year price data via IBKR...")
        prices = fetch_price_matrix(symbols, lookback_days=5 * 252)

        if prices.empty:
            log.error("No price data returned — check TWS connection")
            sys.exit(1)

        prices = prices.dropna(thresh=int(len(symbols) * 0.8), axis=0)

        def score_fn(price_slice):
            return compute_momentum_scores(
                price_slice.drop(columns=["SPY"], errors="ignore"),
                lookback=min(126, max(len(price_slice) - 5, 30)),
                skip=min(21, max(len(price_slice) // 6, 5))
            )

        bt = AlphaBacktester(prices)
        results = bt.run(score_fn, top_n=10, max_weight=0.15)
        print_stats(results["stats"], "Alpha Momentum — 5Y Backtest")

    elif args.mode == "live":
        log.info("=== Live Scheduler Mode ===")
        log.info("Schedule:")
        log.info("  - Macro check: Daily at 08:00 ET")
        log.info("  - Alpha rebalance: Monthly (1st trading day) at 09:35 ET")
        log.info("  - Arb scan: Every 5 minutes during market hours")
        log.info("  - Pair refresh: Weekly (Sunday 20:00)")

        # Set up schedule
        schedule.every().day.at("08:00").do(run_macro_check)
        schedule.every().day.at("09:35").do(
            lambda: run_alpha_rebalance(dry_run)
            if is_first_trading_day_of_month() else None
        )
        schedule.every(5).minutes.do(lambda: run_arb_scan(dry_run))
        schedule.every().sunday.at("20:00").do(run_pair_refresh)

        # Initial run
        run_macro_check()
        run_arb_scan(dry_run)

        log.info("Scheduler running. Press Ctrl+C to stop.")
        while _running:
            schedule.run_pending()
            time.sleep(30)  # Check every 30 seconds

        log.info("Scheduler stopped")


if __name__ == "__main__":
    main()
