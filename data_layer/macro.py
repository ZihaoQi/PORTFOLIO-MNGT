"""
Macro Data Layer
================
Fetches macroeconomic data from FRED (Federal Reserve Economic Data)
and classifies the current macro regime to drive top-down stock selection.

Requirements:
    pip install pandas-datareader pandas numpy requests fredapi
"""

import os
import pickle
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple
import pandas as pd
import numpy as np
import requests

try:
    from fredapi import Fred
except ImportError:
    raise ImportError("pip install fredapi")

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import FRED_API_KEY, MACRO_INDICATORS, DATA_DIR
from utils.logger import get_logger

log = get_logger(__name__)

CACHE_DIR = os.path.join(DATA_DIR, "macro_cache")
os.makedirs(CACHE_DIR, exist_ok=True)


class MacroFetcher:
    """
    Fetches macro data from FRED and computes derived indicators.
    """

    def __init__(self, api_key: str = FRED_API_KEY):
        self.fred = Fred(api_key=api_key)

    def fetch_series(self, series_id: str, start: str = "2000-01-01") -> pd.Series:
        """Fetch a single FRED series with caching."""
        cache_path = os.path.join(CACHE_DIR, f"{series_id}.pkl")
        
        # Cache with 1-day TTL
        if os.path.exists(cache_path):
            mtime = datetime.fromtimestamp(os.path.getmtime(cache_path))
            if datetime.now() - mtime < timedelta(hours=24):
                try:
                    with open(cache_path, "rb") as f:
                        return pickle.load(f)
                except Exception:
                    pass
        try:
            series = self.fred.get_series(series_id, observation_start=start)
            series.name = series_id
            with open(cache_path, "wb") as f:
                pickle.dump(series, f)
            log.debug(f"Fetched FRED series: {series_id}")
            return series
        except Exception as e:
            log.error(f"Failed to fetch FRED series {series_id}: {e}")
            return pd.Series(dtype=float, name=series_id)

    def fetch_all_indicators(self) -> pd.DataFrame:
        """
        Fetch all configured macro indicators and return as a wide DataFrame.
        Forward-fills gaps (many FRED series are monthly/quarterly).
        """
        series_dict = {}
        for name, series_id in MACRO_INDICATORS.items():
            s = self.fetch_series(series_id)
            if not s.empty:
                series_dict[name] = s

        if not series_dict:
            return pd.DataFrame()

        df = pd.DataFrame(series_dict)
        df = df.resample("D").last().ffill()  # Daily frequency, forward fill
        return df

    def get_latest_values(self) -> Dict[str, float]:
        """Get most recent value for each macro indicator."""
        df = self.fetch_all_indicators()
        if df.empty:
            return {}
        latest = df.iloc[-1].dropna().to_dict()
        log.info(f"Latest macro values: {latest}")
        return latest

    def compute_yield_curve(self) -> pd.Series:
        """
        Compute 10Y-2Y yield spread (key recession predictor).
        Negative = inverted yield curve.
        """
        y10 = self.fetch_series("GS10")
        y2 = self.fetch_series("GS2")
        spread = (y10 - y2).dropna()
        spread.name = "yield_curve_spread"
        return spread

    def compute_real_rates(self) -> pd.Series:
        """Compute real 10Y yield = nominal 10Y - CPI YoY."""
        y10 = self.fetch_series("GS10")
        cpi = self.fetch_series("CPIAUCSL")
        cpi_yoy = cpi.pct_change(12) * 100  # YoY %
        real = (y10 - cpi_yoy).dropna()
        real.name = "real_10y_yield"
        return real


class MacroRegimeClassifier:
    """
    Classifies the current macro regime and returns preferred sectors/regions.
    
    Regimes:
        1. Risk-On Growth  : strong PMI, low rates, steepening curve → overweight cyclicals, EM
        2. Stagflation     : high CPI, weak growth → overweight energy, commodities
        3. Recession       : inverted curve, rising unemployment → defensive, HY spread widening
        4. Recovery        : improving PMI from low base → overweight small-caps, cyclicals
        5. Neutral         : no strong signal
    """

    def __init__(self, fetcher: Optional[MacroFetcher] = None):
        self.fetcher = fetcher or MacroFetcher()

    def classify(self) -> Tuple[str, Dict]:
        """
        Classify current macro regime.
        
        Returns:
            Tuple of (regime_name, details_dict)
        """
        indicators = self.fetcher.get_latest_values()
        if not indicators:
            return "Neutral", {}

        # Key thresholds
        vix = indicators.get("vix", 20)
        yield_spread = (indicators.get("us_10y_yield", 4.0) -
                        indicators.get("us_2y_yield", 4.5))
        cpi = indicators.get("us_cpi", 260)
        unemployment = indicators.get("us_unemployment", 4.0)
        credit_spread = indicators.get("credit_spread", 3.5)
        fed_rate = indicators.get("fed_funds_rate", 5.0)

        # Compute CPI YoY (approximate from series level)
        try:
            cpi_series = self.fetcher.fetch_series("CPIAUCSL")
            cpi_yoy = cpi_series.pct_change(12).iloc[-1] * 100
        except Exception:
            cpi_yoy = 3.0  # fallback

        # ── Regime classification logic ──────────────────────────────────────
        
        # Recession signals
        recession_signals = 0
        if yield_spread < -0.5:       # inverted curve
            recession_signals += 2
        if unemployment > 5.0:
            recession_signals += 1
        if credit_spread > 5.0:
            recession_signals += 2
        if vix > 30:
            recession_signals += 1

        # Inflation signals
        inflation_signals = 0
        if cpi_yoy > 5.0:
            inflation_signals += 2
        if cpi_yoy > 3.0:
            inflation_signals += 1
        if fed_rate > 5.0:
            inflation_signals += 1

        # Growth signals
        growth_signals = 0
        if yield_spread > 0.5:
            growth_signals += 2
        if vix < 18:
            growth_signals += 1
        if unemployment < 4.0:
            growth_signals += 1
        if credit_spread < 3.0:
            growth_signals += 1

        # ── Determine regime ─────────────────────────────────────────────────
        if recession_signals >= 4:
            regime = "Recession"
            preferred_sectors = ["Utilities", "Consumer Staples", "Healthcare"]
            avoid_sectors = ["Technology", "Consumer Discretionary", "Financials"]
            preferred_regions = ["US", "EU"]
            signal_strength = min(recession_signals / 6, 1.0)

        elif inflation_signals >= 3 and growth_signals < 3:
            regime = "Stagflation"
            preferred_sectors = ["Energy", "Materials", "Real Estate"]
            avoid_sectors = ["Technology", "Consumer Discretionary"]
            preferred_regions = ["EU", "HK"]
            signal_strength = min(inflation_signals / 4, 1.0)

        elif growth_signals >= 3 and inflation_signals < 2:
            regime = "Risk-On Growth"
            preferred_sectors = ["Technology", "Consumer Discretionary", "Industrials"]
            avoid_sectors = ["Utilities", "Consumer Staples"]
            preferred_regions = ["US", "HK"]
            signal_strength = min(growth_signals / 5, 1.0)

        elif recession_signals >= 2 and growth_signals >= 2:
            regime = "Recovery"
            preferred_sectors = ["Financials", "Industrials", "Materials"]
            avoid_sectors = ["Utilities"]
            preferred_regions = ["US", "HK"]
            signal_strength = 0.6

        else:
            regime = "Neutral"
            preferred_sectors = []
            avoid_sectors = []
            preferred_regions = ["US", "EU", "HK"]
            signal_strength = 0.3

        details = {
            "regime": regime,
            "signal_strength": round(signal_strength, 2),
            "preferred_sectors": preferred_sectors,
            "avoid_sectors": avoid_sectors,
            "preferred_regions": preferred_regions,
            "indicators": {
                "vix": round(vix, 2),
                "yield_spread_10y2y": round(yield_spread, 2),
                "cpi_yoy": round(cpi_yoy, 2),
                "fed_funds_rate": round(fed_rate, 2),
                "unemployment": round(unemployment, 2),
                "credit_spread": round(credit_spread, 2),
            },
            "recession_score": recession_signals,
            "inflation_score": inflation_signals,
            "growth_score": growth_signals,
        }

        log.info(f"Macro Regime: {regime} (strength={signal_strength:.2f})")
        log.info(f"Preferred sectors: {preferred_sectors}")
        return regime, details

    def get_sector_tilt(self) -> Dict[str, float]:
        """
        Return sector tilt multipliers for portfolio construction.
        Values > 1 = overweight, < 1 = underweight, 0 = exclude.
        """
        regime, details = self.classify()
        preferred = details.get("preferred_sectors", [])
        avoid = details.get("avoid_sectors", [])

        # All GICS sectors
        all_sectors = [
            "Technology", "Healthcare", "Financials", "Consumer Discretionary",
            "Consumer Staples", "Energy", "Materials", "Industrials",
            "Utilities", "Real Estate", "Communication Services"
        ]

        tilts = {}
        for sector in all_sectors:
            if sector in preferred:
                tilts[sector] = 1.5
            elif sector in avoid:
                tilts[sector] = 0.5
            else:
                tilts[sector] = 1.0

        return tilts


if __name__ == "__main__":
    fetcher = MacroFetcher()
    print("Latest macro indicators:")
    vals = fetcher.get_latest_values()
    for k, v in vals.items():
        print(f"  {k}: {v:.2f}")

    print("\nYield curve spread (last 5 values):")
    spread = fetcher.compute_yield_curve()
    print(spread.tail())

    classifier = MacroRegimeClassifier(fetcher)
    regime, details = classifier.classify()
    print(f"\nCurrent regime: {regime}")
    print(f"Details: {details}")
