"""
Technical Analysis Indicators
==============================
Pure pandas/numpy implementations of all technical indicators used by both systems.
No TA-Lib dependency required.

Requirements:
    pip install pandas numpy
"""

import numpy as np
import pandas as pd
from typing import Tuple, Optional


# ─── Trend / Momentum ────────────────────────────────────────────────────────

def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """
    Returns: (macd_line, signal_line, histogram)
    """
    fast_ema = ema(close, fast)
    slow_ema = ema(close, slow)
    macd_line = fast_ema - slow_ema
    signal_line = ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder RSI."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(high: pd.Series, low: pd.Series, close: pd.Series,
        period: int = 14) -> pd.Series:
    """Average True Range."""
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1/period, min_periods=period, adjust=False).mean()


def bollinger_bands(
    close: pd.Series, period: int = 20, std_dev: float = 2.0
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """Returns: (upper, middle, lower)"""
    mid = sma(close, period)
    std = close.rolling(period).std()
    return mid + std_dev * std, mid, mid - std_dev * std


def adx(high: pd.Series, low: pd.Series, close: pd.Series,
        period: int = 14) -> pd.Series:
    """Average Directional Index (trend strength 0-100)."""
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0)
    tr_val = atr(high, low, close, period)
    smoothed_tr = tr_val * period  # Wilder smoothing approximation
    plus_di = 100 * pd.Series(plus_dm, index=close.index).ewm(
        alpha=1/period, adjust=False).mean() / tr_val
    minus_di = 100 * pd.Series(minus_dm, index=close.index).ewm(
        alpha=1/period, adjust=False).mean() / tr_val
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)
          .replace(0, np.nan))
    return dx.ewm(alpha=1/period, adjust=False).mean()


# ─── Volume ───────────────────────────────────────────────────────────────────

def volume_ratio(volume: pd.Series, period: int = 20) -> pd.Series:
    """Current volume / average volume. > 2 = unusual volume."""
    return volume / volume.rolling(period).mean()


def on_balance_volume(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff())
    return (direction * volume).cumsum()


def vwap(high: pd.Series, low: pd.Series, close: pd.Series,
         volume: pd.Series) -> pd.Series:
    """Intraday VWAP (cumulative). Best used with intraday data."""
    typical_price = (high + low + close) / 3
    return (typical_price * volume).cumsum() / volume.cumsum()


# ─── Momentum Composite ───────────────────────────────────────────────────────

def momentum_score(close: pd.Series, lookback: int = 126,
                   skip: int = 21) -> float:
    """
    Cross-sectional momentum: return over [lookback, skip] period.
    Standard Jegadeesh-Titman: skip last month to avoid reversal.
    """
    if len(close) < lookback:
        return np.nan
    end = close.iloc[-skip] if skip > 0 and len(close) > skip else close.iloc[-1]
    start = close.iloc[-lookback]
    if start == 0:
        return np.nan
    return (end / start) - 1


def compute_momentum_scores(
    price_matrix: pd.DataFrame,
    lookback: int = 126,
    skip: int = 21
) -> pd.Series:
    """
    Compute momentum scores for all symbols in price_matrix.
    
    Args:
        price_matrix: DataFrame with symbols as columns, dates as index
        lookback: Momentum lookback period in days
        skip: Skip last N days (reversal avoidance)
    
    Returns:
        Series of momentum scores, indexed by symbol
    """
    scores = {}
    for sym in price_matrix.columns:
        series = price_matrix[sym].dropna()
        scores[sym] = momentum_score(series, lookback, skip)
    return pd.Series(scores).dropna()


# ─── Breakout / Entry Signals ─────────────────────────────────────────────────

def donchian_channel(high: pd.Series, low: pd.Series,
                     period: int = 20) -> Tuple[pd.Series, pd.Series]:
    """Returns: (upper, lower) Donchian channel."""
    return high.rolling(period).max(), low.rolling(period).min()


def is_breakout(close: pd.Series, high: pd.Series,
                period: int = 52) -> pd.Series:
    """
    Returns True when close exceeds N-week high (52-week high breakout).
    """
    rolling_high = high.rolling(period).max().shift(1)
    return close > rolling_high


def compute_entry_signals(df: pd.DataFrame, config: dict) -> pd.Series:
    """
    Compute technical entry signal strength [0, 1] for a single stock.
    
    Args:
        df: OHLCV DataFrame for one stock
        config: ALPHA_CONFIG dict with RSI, MACD parameters
    
    Returns:
        Float signal score [0, 1] where 1 = strongest buy signal
    """
    if len(df) < 60:
        return 0.0

    close = df["close"]
    high = df["high"]
    low = df["low"]
    volume = df["volume"]

    scores = []

    # 1. RSI not overbought (< 70), ideally in 40-60 range after dip
    rsi_val = rsi(close, config.get("rsi_period", 14)).iloc[-1]
    rsi_threshold = config.get("rsi_oversold", 40)
    if 30 < rsi_val < 60:
        scores.append(1.0)
    elif rsi_val <= 30:
        scores.append(0.8)   # Oversold - potential reversal
    elif rsi_val < 70:
        scores.append(0.5)
    else:
        scores.append(0.0)   # Overbought

    # 2. MACD bullish crossover (histogram turning positive)
    macd_line, sig_line, hist = macd(
        close,
        config.get("macd_fast", 12),
        config.get("macd_slow", 26),
        config.get("macd_signal", 9)
    )
    if hist.iloc[-1] > 0 and hist.iloc[-2] <= 0:
        scores.append(1.0)   # Fresh crossover
    elif hist.iloc[-1] > 0:
        scores.append(0.7)   # Already positive
    elif hist.iloc[-1] > hist.iloc[-2]:
        scores.append(0.4)   # Improving but still negative
    else:
        scores.append(0.1)

    # 3. Price above 50-day and 200-day SMA (trend confirmation)
    sma50 = sma(close, 50).iloc[-1]
    sma200 = sma(close, 200).iloc[-1] if len(close) >= 200 else sma50
    current = close.iloc[-1]
    if current > sma50 > sma200:
        scores.append(1.0)   # Full bull alignment
    elif current > sma50:
        scores.append(0.7)
    elif current > sma200:
        scores.append(0.4)
    else:
        scores.append(0.1)

    # 4. Volume confirmation (above-average volume on up days)
    vol_ratio = volume_ratio(volume, 20).iloc[-1]
    price_up = close.iloc[-1] > close.iloc[-2]
    if price_up and vol_ratio > 1.5:
        scores.append(1.0)
    elif vol_ratio > 1.2:
        scores.append(0.6)
    else:
        scores.append(0.4)

    # 5. ADX trend strength > 25
    try:
        adx_val = adx(high, low, close).iloc[-1]
        if adx_val > 30:
            scores.append(1.0)
        elif adx_val > 25:
            scores.append(0.7)
        elif adx_val > 20:
            scores.append(0.4)
        else:
            scores.append(0.2)
    except Exception:
        scores.append(0.5)

    return float(np.mean(scores))


# ─── Statistical Helpers for Arbitrage ────────────────────────────────────────

def compute_zscore(spread: pd.Series, window: int = 60) -> pd.Series:
    """Rolling z-score of a spread series."""
    mean = spread.rolling(window).mean()
    std = spread.rolling(window).std()
    return (spread - mean) / std.replace(0, np.nan)


def compute_half_life(spread: pd.Series) -> float:
    """
    Compute mean reversion half-life via OLS regression of spread on lagged spread.
    Half-life = -log(2) / lambda
    """
    spread_lag = spread.shift(1).dropna()
    spread_diff = spread.diff().dropna()
    
    # Align
    spread_lag = spread_lag.iloc[-len(spread_diff):]
    
    # OLS: Δspread = λ * spread_lag + ε
    from numpy.linalg import lstsq
    X = spread_lag.values.reshape(-1, 1)
    y = spread_diff.values
    coef, _, _, _ = lstsq(
        np.hstack([X, np.ones_like(X)]), y, rcond=None
    )
    lam = coef[0]
    if lam >= 0:
        return np.inf  # Not mean-reverting
    return -np.log(2) / lam


if __name__ == "__main__":
    from data_layer.ibkr_feed import IBKRFeed

    print("Fetching AAPL 1-year bars via IBKR...")
    with IBKRFeed() as feed:
        df = feed.get_historical_bars("AAPL", duration="1 Y")

    if df is None or df.empty:
        print("No data — check TWS connection")
    else:
        print("RSI:", rsi(df["close"]).iloc[-1])
        macd_l, sig, hist = macd(df["close"])
        print("MACD histogram:", hist.iloc[-1])
        print("ATR:", atr(df["high"], df["low"], df["close"]).iloc[-1])
        print("Momentum (6m):", momentum_score(df["close"]))

        from config.settings import ALPHA_CONFIG
        signal = compute_entry_signals(df, ALPHA_CONFIG)
        print(f"Entry signal score: {signal:.3f}")
