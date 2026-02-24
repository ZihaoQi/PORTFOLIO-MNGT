"""
System 2: Pair Finder
=====================
Finds statistically valid pairs for statistical arbitrage using:
  1. Correlation filter (preliminary screening)
  2. Cointegration test (Engle-Granger)
  3. Half-life filter (mean reversion speed validation)
  4. AH Premium pairs (H-share vs A-share dual listings)

Requirements:
    pip install statsmodels pandas numpy
"""

import os
import sys
import itertools
import pickle
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
import pandas as pd
import numpy as np
from statsmodels.tsa.stattools import coint, adfuller
from statsmodels.regression.linear_model import OLS
from statsmodels.tools import add_constant

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import ARBI_CONFIG, DATA_DIR, HK_UNIVERSE, EU_UNIVERSE
from data_layer.technical import compute_half_life
from utils.logger import get_logger

log = get_logger(__name__)

CACHE_DIR = os.path.join(DATA_DIR, "pairs_cache")
os.makedirs(CACHE_DIR, exist_ok=True)


class PairFinder:
    """
    Finds cointegrated pairs from a price matrix.
    """

    def __init__(self, config: dict = None):
        self.config = config or ARBI_CONFIG

    def filter_by_correlation(
        self,
        price_matrix: pd.DataFrame,
        min_corr: float = None
    ) -> List[Tuple[str, str]]:
        """
        Fast pre-filter: only keep pairs with correlation above threshold.
        Reduces the search space before expensive cointegration tests.
        """
        min_corr = min_corr or self.config["min_correlation"]
        returns = price_matrix.pct_change().dropna()
        corr_matrix = returns.corr()

        pairs = []
        symbols = price_matrix.columns.tolist()
        for i, s1 in enumerate(symbols):
            for s2 in symbols[i+1:]:
                if abs(corr_matrix.loc[s1, s2]) >= min_corr:
                    pairs.append((s1, s2))

        log.info(f"Correlation filter: {len(pairs)} candidate pairs "
                 f"from {len(symbols)} symbols (min_corr={min_corr})")
        return pairs

    def test_cointegration(
        self,
        price_matrix: pd.DataFrame,
        candidate_pairs: List[Tuple[str, str]]
    ) -> pd.DataFrame:
        """
        Run Engle-Granger cointegration test on candidate pairs.
        
        Returns:
            DataFrame of valid pairs with hedge ratios and statistics.
        """
        pvalue_threshold = self.config["cointegration_pvalue"]
        hl_min = self.config["half_life_min"]
        hl_max = self.config["half_life_max"]

        results = []
        total = len(candidate_pairs)

        for i, (s1, s2) in enumerate(candidate_pairs):
            if i % 50 == 0:
                log.info(f"Cointegration test: {i}/{total} pairs...")

            try:
                p1 = price_matrix[s1].dropna()
                p2 = price_matrix[s2].dropna()

                # Align series
                combined = pd.concat([p1, p2], axis=1).dropna()
                if len(combined) < 126:  # Need at least 6 months
                    continue
                p1_aligned = combined.iloc[:, 0]
                p2_aligned = combined.iloc[:, 1]

                # Engle-Granger cointegration test
                score, pvalue, _ = coint(p1_aligned, p2_aligned)
                if pvalue > pvalue_threshold:
                    continue

                # Compute hedge ratio via OLS regression
                X = add_constant(p2_aligned.values)
                model = OLS(p1_aligned.values, X).fit()
                hedge_ratio = model.params[1]
                intercept = model.params[0]

                # Compute spread
                spread = p1_aligned - hedge_ratio * p2_aligned - intercept

                # Check stationarity of spread (ADF test)
                adf_stat, adf_pvalue, *_ = adfuller(spread.dropna(), maxlag=5)
                if adf_pvalue > 0.05:
                    continue

                # Compute half-life
                half_life = compute_half_life(spread)
                if not (hl_min <= half_life <= hl_max):
                    continue

                # Compute spread volatility and z-score
                spread_std = spread.std()
                spread_mean = spread.mean()
                current_zscore = (spread.iloc[-1] - spread_mean) / spread_std if spread_std > 0 else 0

                # Compute correlation of the pair
                corr = p1_aligned.corr(p2_aligned)

                results.append({
                    "stock1": s1,
                    "stock2": s2,
                    "hedge_ratio": round(hedge_ratio, 4),
                    "intercept": round(intercept, 4),
                    "coint_pvalue": round(pvalue, 4),
                    "adf_pvalue": round(adf_pvalue, 4),
                    "half_life_days": round(half_life, 1),
                    "correlation": round(corr, 3),
                    "spread_mean": round(spread_mean, 4),
                    "spread_std": round(spread_std, 4),
                    "current_zscore": round(current_zscore, 3),
                    "r_squared": round(model.rsquared, 3),
                    "n_observations": len(combined),
                })

            except Exception as e:
                log.debug(f"Error testing pair ({s1}, {s2}): {e}")
                continue

        if not results:
            log.warning("No cointegrated pairs found")
            return pd.DataFrame()

        df = pd.DataFrame(results)
        df = df.sort_values("coint_pvalue")
        log.info(f"Found {len(df)} cointegrated pairs")
        return df

    def score_pairs(self, pairs_df: pd.DataFrame) -> pd.DataFrame:
        """
        Score pairs by quality. Higher score = better pair.
        Factors: short half-life, low p-value, high R², current z-score near 0.
        """
        if pairs_df.empty:
            return pairs_df

        df = pairs_df.copy()

        # Normalize each factor to [0, 1]
        def normalize(series, lower_better=False):
            s = series.rank(pct=True)
            return 1 - s if lower_better else s

        df["score_pvalue"] = normalize(df["coint_pvalue"], lower_better=True)
        df["score_halflife"] = normalize(df["half_life_days"], lower_better=True)
        df["score_rsquared"] = normalize(df["r_squared"])
        df["score_correlation"] = normalize(df["correlation"])
        # Prefer pairs near z=0 (neutral) for fresh entry opportunity assessment
        df["score_zscore_neutral"] = 1 - normalize(df["current_zscore"].abs())

        df["pair_quality_score"] = (
            0.30 * df["score_pvalue"] +
            0.25 * df["score_halflife"] +
            0.20 * df["score_rsquared"] +
            0.15 * df["score_correlation"] +
            0.10 * df["score_zscore_neutral"]
        )

        return df.sort_values("pair_quality_score", ascending=False).drop(
            columns=["score_pvalue", "score_halflife", "score_rsquared",
                     "score_correlation", "score_zscore_neutral"]
        )

    def find_pairs(
        self,
        price_matrix: pd.DataFrame,
        use_cache: bool = True,
        cache_ttl_days: int = 7
    ) -> pd.DataFrame:
        """
        Full pair-finding pipeline.
        
        Args:
            price_matrix: Close prices, symbols as columns, dates as index
            use_cache: Cache results to avoid recomputing (cointegration is slow)
            cache_ttl_days: How many days before cache expires
        
        Returns:
            Scored DataFrame of cointegrated pairs.
        """
        # Cache check
        cache_path = os.path.join(CACHE_DIR, "cointegrated_pairs.pkl")
        if use_cache and os.path.exists(cache_path):
            mtime = datetime.fromtimestamp(os.path.getmtime(cache_path))
            if datetime.now() - mtime < timedelta(days=cache_ttl_days):
                log.info("Loading pairs from cache...")
                with open(cache_path, "rb") as f:
                    return pickle.load(f)

        log.info(f"Finding pairs in universe of {price_matrix.shape[1]} symbols")

        # Step 1: Correlation filter
        candidates = self.filter_by_correlation(price_matrix)

        # Step 2: Cointegration test
        pairs_df = self.test_cointegration(price_matrix, candidates)

        # Step 3: Score and rank
        if not pairs_df.empty:
            pairs_df = self.score_pairs(pairs_df)

        # Cache results
        if use_cache and not pairs_df.empty:
            with open(cache_path, "wb") as f:
                pickle.dump(pairs_df, f)

        return pairs_df

    def add_ah_pairs(self, pairs_df: pd.DataFrame,
                     price_matrix: pd.DataFrame) -> pd.DataFrame:
        """
        Add H-share / A-share pairs (AH arbitrage).
        These are pre-defined fundamental pairs — no cointegration needed.
        """
        from data_layer.fundamental import AH_PAIRS
        
        ah_rows = []
        for hk_ticker, a_ticker in AH_PAIRS.items():
            if hk_ticker in price_matrix.columns and a_ticker in price_matrix.columns:
                p_hk = price_matrix[hk_ticker].dropna()
                p_a = price_matrix[a_ticker].dropna()
                combined = pd.concat([p_hk, p_a], axis=1).dropna()
                if len(combined) < 60:
                    continue
                corr = p_hk.corr(p_a)
                ah_rows.append({
                    "stock1": hk_ticker,
                    "stock2": a_ticker,
                    "hedge_ratio": 1.0,
                    "intercept": 0.0,
                    "coint_pvalue": 0.0,
                    "adf_pvalue": 0.01,
                    "half_life_days": 15.0,
                    "correlation": round(corr, 3),
                    "spread_mean": 0,
                    "spread_std": 0,
                    "current_zscore": 0,
                    "r_squared": 0.9,
                    "n_observations": len(combined),
                    "pair_quality_score": 0.95,
                    "pair_type": "AH_PREMIUM",
                })

        if ah_rows:
            ah_df = pd.DataFrame(ah_rows)
            pairs_df = pd.concat([pairs_df, ah_df], ignore_index=True)
            log.info(f"Added {len(ah_rows)} AH premium pairs")

        return pairs_df


if __name__ == "__main__":
    from data_layer.ibkr_feed import fetch_price_matrix

    test_symbols = [
        "XOM", "CVX", "COP", "SLB", "HAL",      # Energy
        "JPM", "BAC", "WFC", "GS", "MS",          # Financials
        "JNJ", "PFE", "MRK", "ABBV", "BMY",      # Healthcare
    ]
    print("Fetching price data via IBKR...")
    prices = fetch_price_matrix(test_symbols, lookback_days=2 * 252)

    if prices.empty:
        print("No data — check TWS connection")
    else:
        finder = PairFinder()
        pairs = finder.find_pairs(prices)

        if not pairs.empty:
            print(f"\nFound {len(pairs)} pairs. Top 10:")
            print(pairs.head(10)[["stock1", "stock2", "hedge_ratio",
                                   "half_life_days", "current_zscore",
                                   "pair_quality_score"]].to_string())
