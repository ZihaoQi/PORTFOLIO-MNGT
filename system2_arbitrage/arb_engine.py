"""
System 2: Arbitrage Engine
==========================
Main orchestrator for the statistical arbitrage and AH premium system.
Runs pair finding, signal generation, position sizing, and execution.

Features:
  - Automated pair discovery (weekly refresh)
  - Real-time signal monitoring (5-min loop)
  - IBKR integration for execution
  - Risk limits enforcement
  - P&L tracking

Usage:
    engine = ArbitrageEngine()
    engine.run_once()      # Single scan and signal generation
    engine.run_live()      # Continuous monitoring loop
"""

import os
import sys
import time
from datetime import datetime
from typing import Optional, Dict, List
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import ARBI_CONFIG, HK_UNIVERSE, EU_UNIVERSE, RESULTS_DIR
from system2_arbitrage.pair_finder import PairFinder
from system2_arbitrage.signal_gen import SignalGenerator, ArbitragePositionSizer
from data_layer.ibkr_feed import IBKRFeed
from utils.logger import get_logger

log = get_logger(__name__)

# Universe for arbitrage - same-sector groups maximize cointegration probability
ARBI_UNIVERSE_US = [
    # US Financials
    "JPM", "BAC", "WFC", "GS", "MS", "C", "BLK", "AXP",
    # US Energy
    "XOM", "CVX", "COP", "EOG", "SLB", "HAL", "MPC", "PSX",
    # US Tech
    "AAPL", "MSFT", "GOOGL", "META", "AMZN", "NVDA", "AMD", "QCOM",
    # US Healthcare
    "JNJ", "PFE", "MRK", "ABBV", "BMY", "LLY", "AMGN", "GILD",
    # US Pharma/Biotech
    "UNH", "CVS", "HUM", "CI", "AET",
    # US Consumer
    "MCD", "SBUX", "NKE", "HD", "LOW", "TGT", "WMT", "COST",
]

# ADR pairs (US-listed ADRs vs European equivalents)
ADR_PAIRS_UNIVERSE = [
    "SHEL", "BP",          # Shell vs BP
    "UL", "PG",            # Unilever vs P&G
    "NSRGY", "CPB",        # Nestle vs Campbell
    "SAP", "ORCL",         # SAP vs Oracle
    "NVS", "LLY",          # Novartis vs Eli Lilly
    "ASML", "LRCX",        # ASML vs Lam Research
]


class ArbitrageEngine:
    """
    Full arbitrage trading system orchestrator.
    """

    def __init__(self, config: dict = None):
        self.config = config or ARBI_CONFIG
        self.pair_finder = PairFinder(config)
        self.signal_generator = SignalGenerator(config)
        self.position_sizer = ArbitragePositionSizer(config)
        self._pairs_df: Optional[pd.DataFrame] = None
        self._last_pair_refresh: Optional[datetime] = None
        self._pair_refresh_days = 7

    # ─── Universe & Price Data ────────────────────────────────────────────────

    def build_universe(self) -> List[str]:
        """Combine all universes for pair finding."""
        universe = (
            ARBI_UNIVERSE_US +
            ADR_PAIRS_UNIVERSE +
            HK_UNIVERSE[:20] +  # Top 20 HK stocks
            EU_UNIVERSE[:15]    # Top 15 EU stocks
        )
        return list(set(universe))  # Deduplicate

    def fetch_price_matrix(
        self,
        symbols: List[str],
        lookback_days: int = None
    ) -> pd.DataFrame:
        """
        Fetch close price matrix for all symbols via IBKR.
        All data goes through TWS — no external HTTP calls.
        """
        lookback_days = lookback_days or self.config["lookback_days"]
        duration = f"{max(lookback_days // 252 + 1, 1)} Y"

        log.info(f"Fetching {lookback_days}-day price matrix for "
                 f"{len(symbols)} symbols via IBKR...")

        with IBKRFeed() as feed:
            raw_data = feed.get_bulk_historical(symbols, duration=duration)

        if not raw_data:
            log.error("IBKR returned no price data — check TWS connection")
            return pd.DataFrame()

        price_matrix = pd.DataFrame({
            s: df["close"] for s, df in raw_data.items()
        })
        log.info(f"IBKR: fetched {price_matrix.shape[1]}/{len(symbols)} symbols")

        # Forward-fill gaps, drop symbols with > 20% missing data
        min_valid = int(lookback_days * 0.8)
        price_matrix = price_matrix.ffill().dropna(thresh=min_valid, axis=1)
        price_matrix = price_matrix.iloc[-lookback_days:]

        log.info(f"Price matrix shape after cleaning: {price_matrix.shape}")
        return price_matrix

    # ─── Pair Refresh ─────────────────────────────────────────────────────────

    def should_refresh_pairs(self) -> bool:
        """Check if pairs need to be recalculated."""
        if self._pairs_df is None:
            return True
        if self._last_pair_refresh is None:
            return True
        days_since = (datetime.now() - self._last_pair_refresh).days
        return days_since >= self._pair_refresh_days

    def refresh_pairs(self, price_matrix: pd.DataFrame):
        """Find/refresh cointegrated pairs."""
        log.info("Refreshing pair universe...")
        pairs = self.pair_finder.find_pairs(price_matrix, use_cache=False)

        # Add AH premium pairs if HK stocks available
        hk_in_matrix = [s for s in HK_UNIVERSE if s in price_matrix.columns]
        if hk_in_matrix:
            pairs = self.pair_finder.add_ah_pairs(pairs, price_matrix)

        self._pairs_df = pairs
        self._last_pair_refresh = datetime.now()

        out_path = os.path.join(RESULTS_DIR, "cointegrated_pairs.csv")
        pairs.to_csv(out_path, index=False)
        log.info(f"Pairs saved to: {out_path} ({len(pairs)} pairs)")
        return pairs

    # ─── Risk Management ──────────────────────────────────────────────────────

    def check_risk_limits(
        self,
        positions_df: pd.DataFrame,
        account: Dict
    ) -> bool:
        """
        Check if we're within risk limits before executing.
        
        Returns True if safe to trade, False if limits breached.
        """
        nav = account.get("net_liquidation", 0)
        if nav <= 0:
            log.error("Cannot determine NAV — blocking execution")
            return False

        gross_exposure = positions_df.get("market_value", pd.Series()).abs().sum()
        gross_leverage = gross_exposure / nav

        if gross_leverage > 2.0:
            log.warning(f"Gross leverage {gross_leverage:.2f}x exceeds 2x limit — "
                        f"blocking new entries")
            return False

        # Check number of open pairs
        open_pairs = len([p for p in self.signal_generator._active_positions.values()])
        if open_pairs >= self.config["max_pairs"]:
            log.warning(f"Max pairs ({self.config['max_pairs']}) reached — no new entries")
            return False

        return True

    # ─── Execution ────────────────────────────────────────────────────────────

    def execute_signal(
        self,
        signal,
        price1: float,
        price2: float,
        total_capital: float,
        feed: IBKRFeed,
        dry_run: bool = True
    ):
        """Execute a pair trade signal via IBKR."""
        if signal.signal not in ("ENTER_LONG_SPREAD", "ENTER_SHORT_SPREAD"):
            # Exits and stops are handled separately
            if signal.signal in ("EXIT", "STOP"):
                self._execute_exit(signal, feed, dry_run)
            return

        # Compute sizes
        sizes = self.position_sizer.compute_sizes(
            signal, price1, price2, total_capital
        )
        if not sizes:
            log.warning(f"Skipping {signal.stock1}/{signal.stock2}: size too small")
            return

        log.info(f"Executing: {signal.signal}")
        log.info(f"  Leg 1: {sizes['action1']} {abs(sizes['qty1'])} {sizes['symbol1']} "
                 f"@ ~{price1:.2f} = ${sizes['value1']:,.0f}")
        log.info(f"  Leg 2: {sizes['action2']} {abs(sizes['qty2'])} {sizes['symbol2']} "
                 f"@ ~{price2:.2f} = ${sizes['value2']:,.0f}")

        if dry_run:
            log.info("  [DRY RUN — no orders placed]")
            return

        try:
            feed.place_market_order(
                sizes["symbol1"], abs(sizes["qty1"]), sizes["action1"]
            )
            time.sleep(0.5)  # Small delay between legs
            feed.place_market_order(
                sizes["symbol2"], abs(sizes["qty2"]), sizes["action2"]
            )
            log.info(f"Orders placed successfully for {signal.stock1}/{signal.stock2}")
        except Exception as e:
            log.error(f"Order execution failed: {e}")

    def _execute_exit(self, signal, feed: IBKRFeed, dry_run: bool):
        """Close an existing pair position."""
        pair_key = f"{signal.stock1}|{signal.stock2}"
        entry_signal = self.signal_generator._active_positions.get(pair_key)
        if not entry_signal:
            log.warning(f"No active position found for {pair_key}")
            return

        reason = "TAKE PROFIT" if signal.signal == "EXIT" else "STOP LOSS"
        log.info(f"Closing pair {pair_key} — {reason} (z={signal.zscore:.2f})")

        if dry_run:
            log.info("  [DRY RUN — no orders placed]")
            return

        # Close by reversing entry directions
        # TODO: In production, use actual position quantities from IBKR
        log.warning("Exit execution: fetch actual position quantities from IBKR "
                    "positions before closing")

    # ─── Main Run Methods ─────────────────────────────────────────────────────

    def run_once(self, dry_run: bool = True) -> pd.DataFrame:
        """
        Single scan: refresh pairs if needed, generate signals, optionally execute.
        
        Args:
            dry_run: If True, log trades but don't execute
        
        Returns:
            DataFrame of all current signals
        """
        log.info("=" * 60)
        log.info("SYSTEM 2: ARBITRAGE ENGINE — Single scan")
        log.info("=" * 60)

        universe = self.build_universe()
        price_matrix = self.fetch_price_matrix(universe)

        if price_matrix.empty:
            log.error("Price matrix empty — aborting")
            return pd.DataFrame()

        # Refresh pairs if needed
        if self.should_refresh_pairs():
            self.refresh_pairs(price_matrix)

        if self._pairs_df is None or self._pairs_df.empty:
            log.warning("No pairs available")
            return pd.DataFrame()

        # Generate signals
        signals_df = self.signal_generator.generate_all_signals(
            self._pairs_df, price_matrix
        )

        # Print summary
        actionable = signals_df[signals_df["signal"].isin([
            "ENTER_LONG_SPREAD", "ENTER_SHORT_SPREAD", "EXIT", "STOP"
        ])]

        log.info(f"\n{'='*50}")
        log.info(f"Signal Summary: {len(actionable)} actionable signals")
        log.info(f"{'='*50}")
        for _, row in actionable.iterrows():
            log.info(f"  {row['signal']}: {row['stock1']}/{row['stock2']} "
                     f"z={row['zscore']:.2f} conf={row['confidence']:.2f}")

        return signals_df

    def run_live(
        self,
        interval_minutes: int = None,
        dry_run: bool = True,
        max_iterations: int = None
    ):
        """
        Continuous monitoring loop.
        
        Args:
            interval_minutes: Seconds between scans (default from config)
            dry_run: Paper mode (no real orders)
            max_iterations: Stop after N iterations (None = run forever)
        """
        interval = (interval_minutes or self.config["signal_check_interval_minutes"]) * 60
        iteration = 0

        log.info(f"Starting live arbitrage monitor | interval={interval//60}min | "
                 f"dry_run={dry_run}")

        while True:
            try:
                iteration += 1
                log.info(f"\n--- Scan #{iteration} at {datetime.now()} ---")
                self.run_once(dry_run=dry_run)

                if max_iterations and iteration >= max_iterations:
                    log.info(f"Reached max iterations ({max_iterations}) — stopping")
                    break

                log.info(f"Sleeping {interval//60} minutes until next scan...")
                time.sleep(interval)

            except KeyboardInterrupt:
                log.info("Stopped by user (KeyboardInterrupt)")
                break
            except Exception as e:
                log.error(f"Error in live loop: {e}", exc_info=True)
                log.info("Sleeping 60 seconds before retry...")
                time.sleep(60)


if __name__ == "__main__":
    engine = ArbitrageEngine()

    # Single scan in dry-run mode
    signals = engine.run_once(dry_run=True)
    
    if not signals.empty:
        print("\n=== ALL SIGNALS ===")
        print(signals[["stock1", "stock2", "signal", "zscore",
                        "hedge_ratio", "confidence"]].to_string())
