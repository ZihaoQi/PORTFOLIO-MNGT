"""
System 2: Signal Generator
==========================
Generates entry, exit, and stop-loss signals for statistical arbitrage pairs.
Uses rolling z-score of the spread with configurable thresholds.

Supports:
  - Standard pairs (log spread z-score)
  - AH Premium pairs (using absolute premium %)
  - Dollar-neutral position sizing
  - Kalman filter hedge ratio (optional, for adaptive pairs)

Requirements:
    pip install pandas numpy statsmodels pykalman
"""

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Dict, Optional, Tuple
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import ARBI_CONFIG, RESULTS_DIR
from data_layer.technical import compute_zscore, compute_half_life
from utils.logger import get_logger

log = get_logger(__name__)


@dataclass
class PairSignal:
    """Represents a trading signal for one pair."""
    stock1: str
    stock2: str
    signal: str          # "ENTER_LONG_SPREAD", "ENTER_SHORT_SPREAD", "EXIT", "STOP", "HOLD"
    zscore: float
    spread: float
    hedge_ratio: float
    direction: int       # +1 = long spread (long s1, short s2), -1 = short spread
    timestamp: datetime = field(default_factory=datetime.now)
    pair_type: str = "STAT_ARB"
    ah_premium_pct: Optional[float] = None
    confidence: float = 0.0

    def __str__(self):
        return (f"{self.signal}: {self.stock1}/{self.stock2} | "
                f"z={self.zscore:.2f} | hedge={self.hedge_ratio:.3f} | "
                f"confidence={self.confidence:.2f}")


class SignalGenerator:
    """
    Generates trading signals for a list of pairs based on spread z-scores.
    """

    def __init__(self, config: dict = None):
        self.config = config or ARBI_CONFIG
        self._active_positions: Dict[str, PairSignal] = {}  # key = "s1|s2"

    @property
    def entry_threshold(self) -> float:
        return self.config["zscore_entry"]

    @property
    def exit_threshold(self) -> float:
        return self.config["zscore_exit"]

    @property
    def stop_threshold(self) -> float:
        return self.config["zscore_stop"]

    # ─── Core Signal Logic ────────────────────────────────────────────────────

    def compute_spread(
        self,
        price1: pd.Series,
        price2: pd.Series,
        hedge_ratio: float,
        intercept: float = 0.0,
        use_log: bool = True
    ) -> pd.Series:
        """Compute the spread series for a pair."""
        if use_log:
            # Log spread is more stationary for multiplicative processes
            spread = np.log(price1) - hedge_ratio * np.log(price2)
        else:
            spread = price1 - hedge_ratio * price2 - intercept
        return spread

    def generate_signal(
        self,
        pair_row: pd.Series,
        price_matrix: pd.DataFrame,
        zscore_window: int = 60
    ) -> PairSignal:
        """
        Generate a trading signal for a single pair.
        
        Args:
            pair_row: Row from pairs DataFrame (output of PairFinder)
            price_matrix: Full price matrix
            zscore_window: Rolling window for z-score normalization
        
        Returns:
            PairSignal object
        """
        s1 = pair_row["stock1"]
        s2 = pair_row["stock2"]
        hedge_ratio = pair_row["hedge_ratio"]
        intercept = pair_row.get("intercept", 0.0)
        pair_type = pair_row.get("pair_type", "STAT_ARB")

        pair_key = f"{s1}|{s2}"

        # Get price series
        if s1 not in price_matrix.columns or s2 not in price_matrix.columns:
            return PairSignal(s1, s2, "NO_DATA", 0, 0, hedge_ratio, 0,
                              pair_type=pair_type)

        p1 = price_matrix[s1].dropna()
        p2 = price_matrix[s2].dropna()
        combined = pd.concat([p1, p2], axis=1).dropna()

        if len(combined) < zscore_window:
            return PairSignal(s1, s2, "INSUFFICIENT_DATA", 0, 0, hedge_ratio, 0,
                              pair_type=pair_type)

        p1_aligned = combined.iloc[:, 0]
        p2_aligned = combined.iloc[:, 1]

        # ── AH Premium pairs: use premium % instead of spread z-score ────────
        if pair_type == "AH_PREMIUM":
            return self._generate_ah_signal(s1, s2, p1_aligned, p2_aligned,
                                             hedge_ratio)

        # ── Standard stat-arb: z-score of spread ─────────────────────────────
        spread = self.compute_spread(p1_aligned, p2_aligned, hedge_ratio,
                                     intercept, use_log=True)
        zscore_series = compute_zscore(spread, window=zscore_window)
        current_zscore = zscore_series.iloc[-1]

        if np.isnan(current_zscore):
            return PairSignal(s1, s2, "HOLD", 0, spread.iloc[-1], hedge_ratio, 0,
                              pair_type=pair_type)

        current_spread = spread.iloc[-1]

        # Check if we're currently in a position
        in_position = pair_key in self._active_positions
        if in_position:
            existing = self._active_positions[pair_key]
            return self._generate_exit_signal(
                s1, s2, existing.direction, current_zscore, current_spread,
                hedge_ratio, pair_type
            )
        else:
            return self._generate_entry_signal(
                s1, s2, current_zscore, current_spread, hedge_ratio,
                pair_row, pair_type
            )

    def _generate_entry_signal(
        self, s1, s2, zscore, spread, hedge_ratio, pair_row, pair_type
    ) -> PairSignal:
        """Logic for entering a new pair position."""
        
        if zscore > self.entry_threshold:
            # Spread is too high → short spread: short s1, long s2
            signal = "ENTER_SHORT_SPREAD"
            direction = -1
        elif zscore < -self.entry_threshold:
            # Spread is too low → long spread: long s1, short s2
            signal = "ENTER_LONG_SPREAD"
            direction = 1
        else:
            return PairSignal(s1, s2, "HOLD", zscore, spread, hedge_ratio, 0,
                              pair_type=pair_type)

        # Confidence: how far beyond entry threshold
        margin = abs(zscore) - self.entry_threshold
        confidence = min(margin / (self.stop_threshold - self.entry_threshold), 1.0)

        sig = PairSignal(
            s1, s2, signal, zscore, spread, hedge_ratio, direction,
            pair_type=pair_type, confidence=confidence
        )
        self._active_positions[f"{s1}|{s2}"] = sig
        log.info(f"Entry signal: {sig}")
        return sig

    def _generate_exit_signal(
        self, s1, s2, entry_direction, zscore, spread, hedge_ratio, pair_type
    ) -> PairSignal:
        """Logic for managing an existing pair position."""

        # Stop loss: z-score moved against us and exceeded stop threshold
        if entry_direction == 1 and zscore > self.stop_threshold:
            signal = "STOP"
        elif entry_direction == -1 and zscore < -self.stop_threshold:
            signal = "STOP"
        # Take profit: spread has reverted to near zero
        elif abs(zscore) <= self.exit_threshold:
            signal = "EXIT"
        else:
            signal = "HOLD"

        if signal in ("EXIT", "STOP"):
            self._active_positions.pop(f"{s1}|{s2}", None)

        return PairSignal(
            s1, s2, signal, zscore, spread, hedge_ratio, entry_direction,
            pair_type=pair_type,
            confidence=1.0 if signal == "STOP" else max(0, 1 - abs(zscore))
        )

    def _generate_ah_signal(
        self, hk_ticker, a_ticker, p_hk, p_a, hedge_ratio
    ) -> PairSignal:
        """
        Special signal logic for AH Premium pairs.
        Uses absolute premium threshold rather than z-score.
        """
        entry_premium = self.config.get("ah_premium_entry", 0.15)  # 15%
        exit_premium = self.config.get("ah_premium_exit", 0.05)    # 5%

        pair_key = f"{hk_ticker}|{a_ticker}"

        # Get CNH/HKD rate via IBKR (cached 1 hour)
        from data_layer.fundamental import get_fx_rate
        cny_hkd = get_fx_rate("CNH", "HKD")

        current_hk = p_hk.iloc[-1]
        current_a_cny = p_a.iloc[-1]
        current_a_hkd = current_a_cny * cny_hkd
        premium = (current_a_hkd / current_hk) - 1  # positive = A premium

        in_position = pair_key in self._active_positions

        if not in_position:
            if premium > entry_premium:
                # A-share overpriced vs H → short A, long H
                sig = PairSignal(
                    hk_ticker, a_ticker, "ENTER_LONG_SPREAD",
                    premium, premium, hedge_ratio, 1,
                    pair_type="AH_PREMIUM",
                    ah_premium_pct=round(premium * 100, 2),
                    confidence=min((premium - entry_premium) / 0.10, 1.0)
                )
                self._active_positions[pair_key] = sig
                log.info(f"AH Entry: Long {hk_ticker} / Short {a_ticker} "
                         f"(premium={premium*100:.1f}%)")
                return sig
            else:
                return PairSignal(
                    hk_ticker, a_ticker, "HOLD", premium, premium,
                    hedge_ratio, 0, pair_type="AH_PREMIUM",
                    ah_premium_pct=round(premium * 100, 2)
                )
        else:
            if premium <= exit_premium:
                self._active_positions.pop(pair_key, None)
                return PairSignal(
                    hk_ticker, a_ticker, "EXIT", premium, premium,
                    hedge_ratio, 1, pair_type="AH_PREMIUM",
                    ah_premium_pct=round(premium * 100, 2)
                )
            return PairSignal(
                hk_ticker, a_ticker, "HOLD", premium, premium,
                hedge_ratio, 1, pair_type="AH_PREMIUM",
                ah_premium_pct=round(premium * 100, 2)
            )

    # ─── Batch Signal Generation ──────────────────────────────────────────────

    def generate_all_signals(
        self,
        pairs_df: pd.DataFrame,
        price_matrix: pd.DataFrame,
        max_pairs: int = None
    ) -> pd.DataFrame:
        """
        Generate signals for all pairs.
        
        Args:
            pairs_df: Output from PairFinder.find_pairs()
            price_matrix: Close price matrix
            max_pairs: Limit to top N pairs by quality score
        
        Returns:
            DataFrame of actionable signals.
        """
        if pairs_df.empty:
            return pd.DataFrame()

        max_pairs = max_pairs or self.config["max_pairs"]
        top_pairs = pairs_df.head(max_pairs)

        signals = []
        for _, row in top_pairs.iterrows():
            sig = self.generate_signal(row, price_matrix)
            signals.append({
                "stock1": sig.stock1,
                "stock2": sig.stock2,
                "signal": sig.signal,
                "direction": sig.direction,
                "zscore": round(sig.zscore, 3),
                "spread": round(sig.spread, 5),
                "hedge_ratio": round(sig.hedge_ratio, 4),
                "confidence": round(sig.confidence, 3),
                "pair_type": sig.pair_type,
                "ah_premium_pct": sig.ah_premium_pct,
                "timestamp": sig.timestamp,
            })

        df = pd.DataFrame(signals)
        
        # Filter to actionable signals only
        actionable = df[df["signal"].isin([
            "ENTER_LONG_SPREAD", "ENTER_SHORT_SPREAD", "EXIT", "STOP"
        ])].copy()

        if not actionable.empty:
            log.info(f"Actionable signals: {len(actionable)}")
            ts = datetime.now().strftime("%Y%m%d_%H%M")
            out_path = os.path.join(RESULTS_DIR, f"arb_signals_{ts}.csv")
            actionable.to_csv(out_path, index=False)
            log.info(f"Signals saved to: {out_path}")

        return df


# ─── Position Sizer ───────────────────────────────────────────────────────────

class ArbitragePositionSizer:
    """
    Computes dollar-neutral position sizes for each pair.
    """

    def __init__(self, config: dict = None):
        self.config = config or ARBI_CONFIG

    def compute_sizes(
        self,
        signal: PairSignal,
        price1: float,
        price2: float,
        total_capital: float
    ) -> Dict[str, float]:
        """
        Compute share quantities for a pair trade.
        
        Returns:
            Dict with keys: qty1, qty2, value1, value2, notional
            Positive qty = BUY, Negative qty = SELL
        """
        max_capital = self.config["max_capital_per_pair"]
        pair_budget = total_capital * max_capital

        # Dollar neutral: value of legs should be equal
        if self.config["dollar_neutral"]:
            # Leg 1 notional = pair_budget / 2
            value1 = pair_budget / 2
            value2 = pair_budget / 2
        else:
            # Hedge-ratio adjusted: qty2 = hedge_ratio * qty1
            value1 = pair_budget / (1 + signal.hedge_ratio)
            value2 = pair_budget - value1

        qty1 = int(value1 / price1) * signal.direction
        qty2 = int(value2 / price2) * (-signal.direction)  # Opposite leg

        # Edge case: ensure we're not creating unintended positions
        if abs(qty1) < 1 or abs(qty2) < 1:
            log.warning(f"Position size too small for {signal.stock1}/{signal.stock2} "
                       f"at capital={pair_budget:.0f}")
            return {}

        return {
            "symbol1": signal.stock1,
            "qty1": qty1,
            "value1": round(abs(qty1) * price1, 2),
            "action1": "BUY" if qty1 > 0 else "SELL",
            "symbol2": signal.stock2,
            "qty2": qty2,
            "value2": round(abs(qty2) * price2, 2),
            "action2": "BUY" if qty2 > 0 else "SELL",
            "notional": round(abs(qty1) * price1 + abs(qty2) * price2, 2),
        }


if __name__ == "__main__":
    from data_layer.ibkr_feed import fetch_price_matrix
    from system2_arbitrage.pair_finder import PairFinder

    symbols = ["XOM", "CVX", "COP", "BP", "SHEL"]
    print("Fetching price data via IBKR...")
    prices = fetch_price_matrix(symbols, lookback_days=2 * 252)

    if prices.empty:
        print("No data — check TWS connection")
    else:
        finder = PairFinder()
        pairs_df = finder.find_pairs(prices, use_cache=False)

        generator = SignalGenerator()
        signals_df = generator.generate_all_signals(pairs_df, prices)

        print("\n=== ARBITRAGE SIGNALS ===")
        if not signals_df.empty:
            print(signals_df[["stock1", "stock2", "signal", "zscore",
                               "hedge_ratio", "confidence"]].to_string())
