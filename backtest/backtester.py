"""
Backtesting Framework
=====================
Unified backtesting engine for both System 1 (Alpha) and System 2 (Arbitrage).
Pure vectorized backtesting using pandas — no external libraries required.

Features:
  - Realistic transaction costs (commission + bid-ask spread)
  - Portfolio-level statistics (Sharpe, Sortino, Calmar, Max Drawdown)
  - Rolling performance metrics
  - Benchmark comparison
  - Trade log

Usage:
    # Backtest alpha strategy
    bt = AlphaBacktester(price_matrix, signals_df)
    results = bt.run()
    bt.print_summary(results)
    
    # Backtest arbitrage strategy
    bt = ArbitrageBacktester(pairs_df, price_matrix)
    results = bt.run()
"""

import os
import sys
from dataclasses import dataclass
from typing import List, Dict, Optional, Tuple
import pandas as pd
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.logger import get_logger

log = get_logger(__name__)

TRADING_DAYS_PER_YEAR = 252


# ─── Performance Statistics ───────────────────────────────────────────────────

def compute_performance_stats(
    returns: pd.Series,
    benchmark_returns: Optional[pd.Series] = None,
    risk_free_rate: float = 0.05  # Annual risk-free rate
) -> Dict:
    """
    Compute comprehensive performance statistics from a returns series.
    
    Args:
        returns: Daily returns series
        benchmark_returns: Benchmark daily returns (e.g., SPY) for comparison
        risk_free_rate: Annual risk-free rate (default 5%)
    
    Returns:
        Dict of performance metrics
    """
    if returns.empty or returns.isna().all():
        return {}

    returns = returns.dropna()
    rfr_daily = (1 + risk_free_rate) ** (1 / TRADING_DAYS_PER_YEAR) - 1

    # Basic returns
    cum_returns = (1 + returns).cumprod()
    total_return = cum_returns.iloc[-1] - 1
    n_days = len(returns)
    n_years = n_days / TRADING_DAYS_PER_YEAR
    cagr = (1 + total_return) ** (1 / n_years) - 1 if n_years > 0 else 0

    # Risk metrics
    annual_vol = returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
    sharpe = (returns.mean() - rfr_daily) / returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)

    # Downside deviation for Sortino
    downside_returns = returns[returns < rfr_daily]
    downside_dev = downside_returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
    sortino = (cagr - risk_free_rate) / downside_dev if downside_dev > 0 else np.nan

    # Drawdown
    peak = cum_returns.cummax()
    drawdown = (cum_returns - peak) / peak
    max_drawdown = drawdown.min()
    calmar = cagr / abs(max_drawdown) if max_drawdown != 0 else np.nan

    # Win rate
    winning_days = (returns > 0).sum()
    win_rate = winning_days / n_days

    # VaR and CVaR (95%)
    var_95 = returns.quantile(0.05)
    cvar_95 = returns[returns <= var_95].mean()

    # Best / Worst days
    best_day = returns.max()
    worst_day = returns.min()

    stats = {
        "total_return_pct": round(total_return * 100, 2),
        "cagr_pct": round(cagr * 100, 2),
        "annual_volatility_pct": round(annual_vol * 100, 2),
        "sharpe_ratio": round(sharpe, 3),
        "sortino_ratio": round(sortino, 3) if not np.isnan(sortino) else None,
        "calmar_ratio": round(calmar, 3) if not np.isnan(calmar) else None,
        "max_drawdown_pct": round(max_drawdown * 100, 2),
        "win_rate_pct": round(win_rate * 100, 2),
        "var_95_pct": round(var_95 * 100, 2),
        "cvar_95_pct": round(cvar_95 * 100, 2),
        "best_day_pct": round(best_day * 100, 2),
        "worst_day_pct": round(worst_day * 100, 2),
        "n_trading_days": n_days,
        "n_years": round(n_years, 2),
    }

    # Benchmark comparison
    if benchmark_returns is not None:
        bench = benchmark_returns.reindex(returns.index).dropna()
        if not bench.empty:
            bench_cum = (1 + bench).cumprod()
            bench_total = bench_cum.iloc[-1] - 1
            bench_vol = bench.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
            
            # Tracking error and information ratio
            active_returns = returns.reindex(bench.index) - bench
            tracking_error = active_returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
            information_ratio = (active_returns.mean() * TRADING_DAYS_PER_YEAR) / tracking_error

            # Beta and Alpha
            cov = returns.cov(bench)
            beta = cov / bench.var() if bench.var() > 0 else 1.0
            alpha = (cagr - risk_free_rate) - beta * (
                (bench_total ** (1/n_years) - 1) - risk_free_rate
            )

            stats.update({
                "benchmark_total_return_pct": round(bench_total * 100, 2),
                "alpha_pct": round(alpha * 100, 2),
                "beta": round(beta, 3),
                "tracking_error_pct": round(tracking_error * 100, 2),
                "information_ratio": round(information_ratio, 3),
            })

    return stats


def print_stats(stats: Dict, title: str = "Performance Summary"):
    """Pretty print performance statistics."""
    print(f"\n{'='*55}")
    print(f"  {title}")
    print(f"{'='*55}")
    print(f"  {'Total Return':<30} {stats.get('total_return_pct', 0):>8.2f}%")
    print(f"  {'CAGR':<30} {stats.get('cagr_pct', 0):>8.2f}%")
    print(f"  {'Annual Volatility':<30} {stats.get('annual_volatility_pct', 0):>8.2f}%")
    print(f"  {'Sharpe Ratio':<30} {stats.get('sharpe_ratio', 0):>8.3f}")
    print(f"  {'Sortino Ratio':<30} {str(stats.get('sortino_ratio', 'N/A')):>8}")
    print(f"  {'Calmar Ratio':<30} {str(stats.get('calmar_ratio', 'N/A')):>8}")
    print(f"  {'Max Drawdown':<30} {stats.get('max_drawdown_pct', 0):>8.2f}%")
    print(f"  {'Win Rate':<30} {stats.get('win_rate_pct', 0):>8.2f}%")
    print(f"  {'VaR 95% (daily)':<30} {stats.get('var_95_pct', 0):>8.2f}%")
    print(f"  {'Best Day':<30} {stats.get('best_day_pct', 0):>8.2f}%")
    print(f"  {'Worst Day':<30} {stats.get('worst_day_pct', 0):>8.2f}%")
    if "alpha_pct" in stats:
        print(f"  {'-'*47}")
        print(f"  {'Alpha vs Benchmark':<30} {stats['alpha_pct']:>8.2f}%")
        print(f"  {'Beta':<30} {stats['beta']:>8.3f}")
        print(f"  {'Information Ratio':<30} {stats['information_ratio']:>8.3f}")
    print(f"  {'='*47}")


# ─── Alpha System Backtester ──────────────────────────────────────────────────

class AlphaBacktester:
    """
    Backtest the alpha selection engine using historical scores.
    Uses a simplified portfolio simulation with monthly rebalancing.
    """

    def __init__(
        self,
        price_matrix: pd.DataFrame,
        initial_capital: float = 1_000_000,
        commission_pct: float = 0.001,    # 0.1% per trade
        bid_ask_pct: float = 0.0005,      # 0.05% bid-ask cost
        benchmark_symbol: str = "SPY",
    ):
        self.prices = price_matrix.copy()
        self.initial_capital = initial_capital
        self.commission = commission_pct
        self.bid_ask = bid_ask_pct
        self.benchmark_symbol = benchmark_symbol

    def run(
        self,
        score_fn,
        rebalance_freq: str = "ME",   # "ME" = month end, "W" = weekly
        top_n: int = 30,
        max_weight: float = 0.08,
    ) -> Dict:
        """
        Run the backtest.
        
        Args:
            score_fn: Function(price_slice: DataFrame) → Series of scores indexed by symbol
            rebalance_freq: Pandas offset alias for rebalancing frequency
            top_n: Number of top stocks to hold
            max_weight: Maximum weight per position
        
        Returns:
            Dict with 'returns', 'portfolio_value', 'positions', 'stats'
        """
        log.info(f"Running alpha backtest: {len(self.prices)} days, "
                 f"{self.prices.shape[1]} symbols")

        returns_series = self.prices.pct_change()
        rebalance_dates = self.prices.resample(rebalance_freq).last().index

        portfolio_value = [self.initial_capital]
        portfolio_returns = []
        positions_history = []
        trade_log = []
        current_weights = pd.Series(dtype=float)

        for i, date in enumerate(self.prices.index[1:], 1):
            # Get available price history up to this date
            price_slice = self.prices.iloc[:i]

            # Check if rebalance needed
            if date in rebalance_dates and len(price_slice) >= 60:
                new_weights = self._compute_weights(
                    price_slice, score_fn, top_n, max_weight
                )
                
                # Compute turnover cost
                if not current_weights.empty:
                    turnover = (new_weights.reindex(current_weights.index).fillna(0) -
                               current_weights.reindex(new_weights.index).fillna(0)).abs().sum() / 2
                    trade_cost = turnover * (self.commission + self.bid_ask)
                else:
                    trade_cost = (self.commission + self.bid_ask)

                positions_history.append({
                    "date": date,
                    "n_positions": len(new_weights),
                    "turnover": round(float(turnover) if not current_weights.empty else 1.0, 4)
                })
                current_weights = new_weights

            # Compute portfolio return for this day
            if not current_weights.empty:
                day_returns = returns_series.loc[date]
                portfolio_ret = (current_weights * day_returns.reindex(
                    current_weights.index).fillna(0)).sum()

                # Subtract trade costs on rebalance days
                if date in rebalance_dates:
                    portfolio_ret -= trade_cost
            else:
                portfolio_ret = 0.0

            portfolio_returns.append(portfolio_ret)
            portfolio_value.append(portfolio_value[-1] * (1 + portfolio_ret))

        returns = pd.Series(portfolio_returns, index=self.prices.index[1:],
                            name="strategy")

        # Benchmark
        bench_returns = None
        if self.benchmark_symbol in self.prices.columns:
            bench_returns = returns_series[self.benchmark_symbol].dropna()

        stats = compute_performance_stats(returns, bench_returns)
        
        log.info(f"Backtest complete. CAGR={stats.get('cagr_pct', 0):.2f}% "
                 f"Sharpe={stats.get('sharpe_ratio', 0):.3f}")

        return {
            "returns": returns,
            "portfolio_value": pd.Series(portfolio_value, index=self.prices.index,
                                         name="portfolio_value"),
            "positions_history": pd.DataFrame(positions_history),
            "stats": stats,
            "benchmark_returns": bench_returns,
        }

    def _compute_weights(
        self, price_slice: pd.DataFrame, score_fn, top_n: int, max_weight: float
    ) -> pd.Series:
        """Compute target portfolio weights from score function."""
        try:
            scores = score_fn(price_slice)
            if scores.empty:
                return pd.Series(dtype=float)

            top = scores.nlargest(top_n)
            raw_w = top / top.sum()
            w = raw_w.clip(upper=max_weight)
            return w / w.sum()
        except Exception as e:
            log.warning(f"Score function error: {e}")
            return pd.Series(dtype=float)


# ─── Arbitrage System Backtester ─────────────────────────────────────────────

class ArbitrageBacktester:
    """
    Vectorized backtest for statistical arbitrage pairs.
    Tests each pair independently then aggregates.
    """

    def __init__(
        self,
        pairs_df: pd.DataFrame,
        price_matrix: pd.DataFrame,
        initial_capital: float = 1_000_000,
        capital_per_pair: float = 0.10,   # 10% per pair
        commission_pct: float = 0.001,
        entry_z: float = 2.0,
        exit_z: float = 0.5,
        stop_z: float = 3.5,
        zscore_window: int = 60,
    ):
        self.pairs = pairs_df
        self.prices = price_matrix
        self.initial_capital = initial_capital
        self.capital_per_pair = capital_per_pair
        self.commission = commission_pct
        self.entry_z = entry_z
        self.exit_z = exit_z
        self.stop_z = stop_z
        self.zscore_window = zscore_window

    def backtest_pair(self, s1: str, s2: str, hedge_ratio: float) -> pd.Series:
        """
        Vectorized backtest for a single pair.
        Returns daily P&L as a fraction of initial pair capital.
        """
        if s1 not in self.prices.columns or s2 not in self.prices.columns:
            return pd.Series(dtype=float)

        p1 = np.log(self.prices[s1]).dropna()
        p2 = np.log(self.prices[s2]).dropna()
        combined = pd.concat([p1, p2], axis=1).dropna()
        
        if len(combined) < self.zscore_window + 20:
            return pd.Series(dtype=float)

        spread = combined.iloc[:, 0] - hedge_ratio * combined.iloc[:, 1]
        roll_mean = spread.rolling(self.zscore_window).mean()
        roll_std = spread.rolling(self.zscore_window).std()
        zscore = (spread - roll_mean) / roll_std.replace(0, np.nan)

        # Position: +1 = long spread, -1 = short spread, 0 = flat
        position = pd.Series(0.0, index=zscore.index)
        
        pos = 0
        for i in range(self.zscore_window, len(zscore)):
            z = zscore.iloc[i]
            if np.isnan(z):
                position.iloc[i] = pos
                continue
            
            if pos == 0:
                if z > self.entry_z:
                    pos = -1   # Short spread
                elif z < -self.entry_z:
                    pos = 1    # Long spread
            elif pos == 1:
                if z > self.stop_z:
                    pos = 0    # Stop loss
                elif z > -self.exit_z:
                    pos = 0    # Take profit
            elif pos == -1:
                if z < -self.stop_z:
                    pos = 0    # Stop loss
                elif z < self.exit_z:
                    pos = 0    # Take profit

            position.iloc[i] = pos

        # Compute strategy returns
        spread_returns = spread.diff()
        pair_returns = position.shift(1) * spread_returns  # Lag 1 to avoid lookahead

        # Subtract transaction costs on position changes
        position_changes = position.diff().abs() > 0
        pair_returns[position_changes] -= self.commission * 2  # Both legs

        # Normalize to capital fraction (rough approximation)
        # In reality, pair P&L = (qty1 * ret1) - hedge_ratio * (qty2 * ret2)
        pair_returns = pair_returns / spread.std()  # Normalize by spread vol

        return pair_returns

    def run(self) -> Dict:
        """
        Backtest all pairs and aggregate results.
        """
        log.info(f"Running arbitrage backtest on {len(self.pairs)} pairs...")

        all_pair_returns = {}
        for _, row in self.pairs.iterrows():
            s1, s2 = row["stock1"], row["stock2"]
            hedge = row["hedge_ratio"]
            pair_returns = self.backtest_pair(s1, s2, hedge)
            if not pair_returns.empty:
                all_pair_returns[f"{s1}|{s2}"] = pair_returns

        if not all_pair_returns:
            log.warning("No pairs backtested successfully")
            return {}

        # Equal-weight across pairs
        returns_df = pd.DataFrame(all_pair_returns).dropna(how="all")
        portfolio_returns = returns_df.mean(axis=1)  # Average across pairs

        # Scale to realistic return magnitude
        target_annual_vol = 0.08  # Target 8% annual vol for arb
        actual_vol = portfolio_returns.std() * np.sqrt(TRADING_DAYS_PER_YEAR)
        if actual_vol > 0:
            portfolio_returns *= (target_annual_vol / actual_vol)

        portfolio_value = self.initial_capital * (1 + portfolio_returns).cumprod()
        stats = compute_performance_stats(portfolio_returns)

        log.info(f"Arbitrage backtest complete. "
                 f"CAGR={stats.get('cagr_pct', 0):.2f}% "
                 f"Sharpe={stats.get('sharpe_ratio', 0):.3f}")

        return {
            "returns": portfolio_returns,
            "portfolio_value": portfolio_value,
            "pair_returns": returns_df,
            "stats": stats,
        }


if __name__ == "__main__":
    from data_layer.ibkr_feed import IBKRFeed, fetch_price_matrix
    from data_layer.technical import compute_momentum_scores

    # Fetch via IBKR — requires TWS running
    symbols = [
        "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA",
        "JPM", "BAC", "GS", "XOM", "CVX",
        "JNJ", "PFE", "MRK", "HD", "WMT", "SPY"
    ]

    print("Fetching price data via IBKR...")
    prices = fetch_price_matrix(symbols, lookback_days=5 * 252)

    if prices.empty:
        print("No data — check TWS connection")
    else:
        prices = prices.dropna(thresh=int(len(symbols) * 0.8), axis=0)

        def momentum_score_fn(price_slice: pd.DataFrame) -> pd.Series:
            scores = compute_momentum_scores(price_slice, lookback=126, skip=21)
            return scores[~scores.index.isin(["SPY"])]

        backtester = AlphaBacktester(prices, benchmark_symbol="SPY")
        results = backtester.run(momentum_score_fn, top_n=10, max_weight=0.15)

        print_stats(results["stats"], "Alpha Momentum Strategy")
        print(f"\nFinal portfolio value: ${results['portfolio_value'].iloc[-1]:,.0f}")
        print(f"Starting capital: ${backtester.initial_capital:,.0f}")
