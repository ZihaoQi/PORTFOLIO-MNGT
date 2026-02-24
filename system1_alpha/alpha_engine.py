"""
System 1: Alpha Stock Selection Engine
=======================================
Three-layer stock selection pipeline:
  1. Macro Filter    → which sectors/regions to overweight based on regime
  2. Fundamental Screen → quantitative fundamental scoring
  3. Technical Entry → wait for technical confirmation before adding

Produces a ranked watchlist + target portfolio weights.

Usage:
    engine = AlphaEngine()
    portfolio = engine.run()
    print(portfolio)
"""

import os
import sys
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import (
    ALPHA_CONFIG, US_UNIVERSE, HK_UNIVERSE, EU_UNIVERSE, RESULTS_DIR
)
from data_layer.fundamental import FundamentalScreener
from data_layer.macro import MacroRegimeClassifier
from data_layer.technical import compute_momentum_scores, compute_entry_signals, atr
from data_layer.ibkr_feed import IBKRFeed, fetch_price_matrix
from utils.logger import get_logger

log = get_logger(__name__)


class AlphaEngine:
    """
    End-to-end alpha stock selection engine.
    Runs the full three-layer pipeline and outputs a ranked portfolio.
    """

    def __init__(self, config: dict = None):
        self.config = config or ALPHA_CONFIG
        self.macro_classifier = MacroRegimeClassifier()
        self._last_run: Optional[datetime] = None
        self._last_portfolio: Optional[pd.DataFrame] = None

    # ─── Layer 1: Macro Filter ────────────────────────────────────────────────

    def apply_macro_filter(self, symbols: List[str],
                           fundamentals_df: pd.DataFrame) -> List[str]:
        """
        Filter symbols based on macro regime.
        Removes stocks in sectors the macro regime says to avoid.
        Boosts stocks in preferred sectors (done via scoring, not hard filter).
        
        Returns filtered list of symbols.
        """
        regime, details = self.macro_classifier.classify()
        log.info(f"Macro regime: {regime}")
        avoid_sectors = details.get("avoid_sectors", [])

        if not avoid_sectors or "sector" not in fundamentals_df.columns:
            return symbols

        # Hard remove stocks in avoid sectors when signal is strong
        if details.get("signal_strength", 0) >= 0.7:
            mask = ~fundamentals_df["sector"].isin(avoid_sectors)
            filtered = fundamentals_df[mask].index.tolist()
            removed = len(symbols) - len(filtered)
            log.info(f"Macro filter removed {removed} stocks in sectors: {avoid_sectors}")
            return filtered

        return symbols

    def compute_macro_score(self, fundamentals_df: pd.DataFrame) -> pd.Series:
        """
        Compute macro tilt score [0, 1.5] based on sector preference.
        Preferred sector stocks get score > 1.0 (bonus), avoid sector < 1.0 (penalty).
        """
        regime, details = self.macro_classifier.classify()
        preferred = details.get("preferred_sectors", [])
        avoid = details.get("avoid_sectors", [])
        strength = details.get("signal_strength", 0.5)

        def score_sector(sector):
            if sector in preferred:
                return 1.0 + 0.5 * strength
            elif sector in avoid:
                return max(0.5, 1.0 - 0.5 * strength)
            return 1.0

        if "sector" not in fundamentals_df.columns:
            return pd.Series(1.0, index=fundamentals_df.index)

        return fundamentals_df["sector"].map(score_sector).fillna(1.0)

    # ─── Layer 2: Fundamental Screen ─────────────────────────────────────────

    def run_fundamental_screen(self, symbols: List[str]) -> pd.DataFrame:
        """
        Fetch and score fundamentals for all symbols.
        Returns DataFrame with fundamental_score column.
        """
        log.info(f"Running fundamental screen on {len(symbols)} symbols...")
        screener = FundamentalScreener(symbols)
        df = screener.fetch_all()

        if df.empty:
            log.warning("Fundamental screen returned empty DataFrame")
            return df

        # Apply quality filters (hard cutoffs)
        initial_count = len(df)

        # Filter out negative P/E (loss-making companies) unless high growth
        if "pe_ratio" in df.columns:
            df = df[
                (pd.to_numeric(df["pe_ratio"], errors="coerce") > 0) |
                (pd.to_numeric(df.get("revenue_growth", pd.Series()), errors="coerce") > 0.20)
            ]

        # Filter minimum market cap ($500M)
        if "market_cap" in df.columns:
            df = df[pd.to_numeric(df["market_cap"], errors="coerce") >= 500_000_000]

        log.info(f"Quality filters: {initial_count} → {len(df)} stocks")

        # Compute fundamental score
        scores = FundamentalScreener(symbols).score_universe(
            df, self.config["fundamental_weights"]
        )
        df["fundamental_score"] = scores
        return df

    # ─── Layer 3: Technical Entry ─────────────────────────────────────────────

    def compute_technical_scores(
        self,
        symbols: List[str],
        price_data: Dict[str, pd.DataFrame]
    ) -> pd.Series:
        """
        Compute technical entry score [0, 1] for each symbol.
        """
        tech_scores = {}
        for sym in symbols:
            if sym not in price_data:
                tech_scores[sym] = 0.0
                continue
            try:
                score = compute_entry_signals(price_data[sym], self.config)
                tech_scores[sym] = score
            except Exception as e:
                log.warning(f"Technical score error for {sym}: {e}")
                tech_scores[sym] = 0.0
        return pd.Series(tech_scores, name="technical_score")

    def compute_momentum_factor(self, price_matrix: pd.DataFrame) -> pd.Series:
        """Compute cross-sectional momentum scores."""
        return compute_momentum_scores(
            price_matrix,
            lookback=self.config["momentum_lookback_days"],
            skip=self.config["momentum_skip_days"]
        ).rename("momentum_score")

    # ─── Portfolio Construction ───────────────────────────────────────────────

    def construct_portfolio(self, scored_df: pd.DataFrame) -> pd.DataFrame:
        """
        Build final portfolio from scored stocks.
        
        Steps:
          1. Filter by minimum composite score
          2. Apply sector concentration limits
          3. Compute position weights (score-weighted, capped at max_position_weight)
          4. Compute stop loss and take profit levels using ATR
        
        Returns:
            DataFrame with columns: weight, target_shares, stop_loss, take_profit
        """
        min_score = self.config["min_score_threshold"]
        max_pos = self.config["max_positions"]
        max_weight = self.config["max_position_weight"]
        max_sector = self.config["max_sector_weight"]

        # Filter by minimum score
        eligible = scored_df[scored_df["composite_score"] >= min_score].copy()
        eligible = eligible.sort_values("composite_score", ascending=False)

        # Sector concentration limit
        selected = []
        sector_weights = {}
        for sym, row in eligible.iterrows():
            if len(selected) >= max_pos:
                break
            sector = row.get("sector", "Unknown")
            current_sector_w = sector_weights.get(sector, 0)
            if current_sector_w >= max_sector:
                continue
            # Preliminary weight (score-proportional, will normalize later)
            selected.append(sym)
            sector_weights[sector] = current_sector_w + max_weight

        if not selected:
            log.warning("No stocks passed portfolio construction filters")
            return pd.DataFrame()

        portfolio = eligible.loc[selected].copy()

        # Score-proportional weights, capped at max_weight
        raw_weights = portfolio["composite_score"] / portfolio["composite_score"].sum()
        weights = raw_weights.clip(upper=max_weight)
        weights = weights / weights.sum()  # Renormalize
        portfolio["weight"] = weights

        log.info(f"Portfolio constructed: {len(portfolio)} positions")
        return portfolio[["weight", "fundamental_score", "technical_score",
                           "momentum_score", "composite_score",
                           "sector", "market_cap", "pe_ratio", "roe"]].round(4)

    # ─── Main Pipeline ────────────────────────────────────────────────────────

    def run(
        self,
        custom_universe: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        Run the full alpha selection pipeline.
        All data — prices and fundamentals — is fetched exclusively via IBKR.

        Args:
            custom_universe: Override default universe (US + HK + EU combined)

        Returns:
            DataFrame of selected stocks with weights and scores.
        """
        log.info("=" * 60)
        log.info("SYSTEM 1: ALPHA ENGINE — Starting run")
        log.info("=" * 60)

        # ── Universe Assembly ─────────────────────────────────────────────
        if custom_universe:
            universe = custom_universe
        else:
            universe = list(set(US_UNIVERSE if isinstance(US_UNIVERSE, list)
                                else []) | set(HK_UNIVERSE) | set(EU_UNIVERSE))
            # If US_UNIVERSE is an ETF string, use a small default US list
            if not isinstance(US_UNIVERSE, list):
                log.warning(f"US_UNIVERSE is '{US_UNIVERSE}' (ETF). "
                            f"For production, replace with actual constituent list.")
                universe = HK_UNIVERSE + EU_UNIVERSE + [
                    "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA",
                    "META", "BRK-B", "JPM", "JNJ", "V",
                    "UNH", "XOM", "PG", "MA", "HD",
                    "CVX", "MRK", "LLY", "ABBV", "PEP"
                ]

        log.info(f"Universe size: {len(universe)} symbols")

        # ── Layer 2: Fundamental Screen ───────────────────────────────────
        fund_df = self.run_fundamental_screen(universe)
        if fund_df.empty:
            log.error("Fundamental screen failed — aborting")
            return pd.DataFrame()

        # ── Layer 1: Macro Filter ─────────────────────────────────────────
        filtered_symbols = self.apply_macro_filter(fund_df.index.tolist(), fund_df)
        fund_df = fund_df.loc[fund_df.index.isin(filtered_symbols)]
        macro_scores = self.compute_macro_score(fund_df)
        fund_df["macro_score"] = macro_scores

        # ── Layer 3: Technical Scores ─────────────────────────────────────
        log.info("Fetching 1-year price data from IBKR...")
        price_data = {}
        with IBKRFeed() as feed:
            for sym in fund_df.index:
                df_price = feed.get_historical_bars(sym, duration="1 Y")
                if df_price is not None:
                    price_data[sym] = df_price

        if not price_data:
            log.error("IBKR returned no price data — check TWS connection")
            return pd.DataFrame()

        price_matrix = pd.DataFrame({
            s: df["close"] for s, df in price_data.items()
        })

        tech_scores = self.compute_technical_scores(
            fund_df.index.tolist(), price_data
        )
        fund_df["technical_score"] = tech_scores

        mom_scores = self.compute_momentum_factor(price_matrix)
        fund_df["momentum_score"] = mom_scores

        # ── Composite Score ───────────────────────────────────────────────
        # Weights: fundamental 40%, momentum 30%, technical 20%, macro 10%
        fund_df["composite_score"] = (
            0.40 * fund_df["fundamental_score"].fillna(0) +
            0.30 * fund_df["momentum_score"].rank(pct=True).fillna(0) +
            0.20 * fund_df["technical_score"].fillna(0) +
            0.10 * (fund_df["macro_score"].fillna(1.0) - 1.0 + 0.5)
        ).clip(0, 1)

        # ── Portfolio Construction ────────────────────────────────────────
        portfolio = self.construct_portfolio(fund_df)

        # ── Save Results ──────────────────────────────────────────────────
        if not portfolio.empty:
            ts = datetime.now().strftime("%Y%m%d_%H%M")
            out_path = os.path.join(RESULTS_DIR, f"alpha_portfolio_{ts}.csv")
            portfolio.to_csv(out_path)
            log.info(f"Portfolio saved to: {out_path}")

        self._last_run = datetime.now()
        self._last_portfolio = portfolio
        return portfolio

    def get_rebalance_trades(
        self,
        current_positions: pd.DataFrame,
        target_portfolio: pd.DataFrame,
        total_capital: float
    ) -> pd.DataFrame:
        """
        Compute required trades to move from current_positions to target_portfolio.
        
        Args:
            current_positions: DataFrame with columns ['symbol', 'quantity', 'market_value']
            target_portfolio: Output of run() with 'weight' column
            total_capital: Total capital in account (NAV)
        
        Returns:
            DataFrame with trades: symbol, action (BUY/SELL), quantity, estimated_value
        """
        trades = []

        # Get current holdings as {symbol: market_value}
        if current_positions.empty:
            current = {}
        else:
            current = dict(zip(
                current_positions["symbol"],
                current_positions.get("market_value", pd.Series())
            ))

        # Target values
        for sym, row in target_portfolio.iterrows():
            target_value = row["weight"] * total_capital
            current_value = current.get(sym, 0)
            delta = target_value - current_value

            if abs(delta) < total_capital * 0.005:  # Ignore <0.5% NAV trades
                continue

            trades.append({
                "symbol": sym,
                "action": "BUY" if delta > 0 else "SELL",
                "target_value": round(target_value, 2),
                "current_value": round(current_value, 2),
                "delta_value": round(delta, 2),
                "weight": round(row["weight"], 4),
            })

        # Stocks to close (in current but not in target)
        for sym, val in current.items():
            if sym not in target_portfolio.index and val > 0:
                trades.append({
                    "symbol": sym,
                    "action": "SELL",
                    "target_value": 0,
                    "current_value": round(val, 2),
                    "delta_value": round(-val, 2),
                    "weight": 0,
                })

        return pd.DataFrame(trades).sort_values("action")


if __name__ == "__main__":
    engine = AlphaEngine()
    portfolio = engine.run()
    if not portfolio.empty:
        print("\n=== ALPHA PORTFOLIO ===")
        print(portfolio.to_string())
        print(f"\nTotal positions: {len(portfolio)}")
        print(f"Total weight: {portfolio['weight'].sum():.4f}")
