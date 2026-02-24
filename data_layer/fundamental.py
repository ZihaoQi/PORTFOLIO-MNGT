"""
Fundamental Data Layer
======================
Fetches and caches financial statement data (income statement, balance sheet,
cash flow, key ratios) entirely via IBKR's reqFundamentalData API.

IBKR provides three fundamental report types:
  - "ReportsFinSummary"   : key ratios (P/E, ROE, margins, growth, etc.)
  - "ReportsFinStatements": full income statement, balance sheet, cash flow
  - "RESC"               : analyst estimates

No yfinance. No external HTTP calls. Everything goes through TWS.

Requirements:
    pip install ib_insync xmltodict pandas numpy
    TWS/Gateway must be running with API enabled.
    IBKR account must have fundamental data subscriptions:
      - US: "Reuters Fundamentals" (available on most IBKR accounts)
      - HK/EU: included in standard IBKR market data bundles
"""

import os
import time
import pickle
from datetime import datetime, timedelta
from typing import Optional, Dict, List, Tuple
import pandas as pd
import numpy as np

try:
    import xmltodict
except ImportError:
    raise ImportError("pip install xmltodict")

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import DATA_DIR
from utils.logger import get_logger

log = get_logger(__name__)

CACHE_DIR = os.path.join(DATA_DIR, "fundamental_cache")
os.makedirs(CACHE_DIR, exist_ok=True)
CACHE_TTL_DAYS = 7   # Refresh fundamental data weekly
FX_CACHE_TTL_HOURS = 1


# ─── Cache Helpers ────────────────────────────────────────────────────────────

def _cache_path(key: str) -> str:
    safe_key = key.replace("/", "_").replace(".", "_").replace(" ", "_")
    return os.path.join(CACHE_DIR, f"{safe_key}.pkl")


def _load_cache(key: str, ttl_days: float = CACHE_TTL_DAYS):
    path = _cache_path(key)
    if os.path.exists(path):
        mtime = datetime.fromtimestamp(os.path.getmtime(path))
        if datetime.now() - mtime < timedelta(days=ttl_days):
            try:
                with open(path, "rb") as f:
                    return pickle.load(f)
            except Exception:
                pass
    return None


def _save_cache(key: str, data):
    try:
        with open(_cache_path(key), "wb") as f:
            pickle.dump(data, f)
    except Exception as e:
        log.warning(f"Failed to save cache for {key}: {e}")


# ─── IBKR XML Parsers ─────────────────────────────────────────────────────────

def _safe_float(value) -> Optional[float]:
    """Convert a value to float, returning None on failure."""
    try:
        if value is None:
            return None
        if isinstance(value, dict):
            value = value.get("#text")
        return float(value)
    except (ValueError, TypeError):
        return None


def _parse_fin_summary(xml_str: str) -> Dict:
    """
    Parse IBKR ReportsFinSummary XML into a flat dict of key ratios.

    IBKR FinSummary contains TTM (trailing twelve months) and point-in-time
    ratios covering valuation, profitability, growth, and financial health.
    We walk every Ratio element and map known IBKR field names to our
    internal naming convention.
    """
    if not xml_str:
        return {}
    try:
        data = xmltodict.parse(xml_str)
        root = data.get("ReportSnapshot", {})
        result = {}

        # ── Company identity ──────────────────────────────────────────────
        co_ids = root.get("CoIDs", {}).get("CoID", [])
        if isinstance(co_ids, dict):
            co_ids = [co_ids]
        for item in co_ids:
            if isinstance(item, dict) and item.get("@Type") == "CompanyName":
                result["name"] = item.get("#text", "")

        issue = root.get("Issues", {})
        if isinstance(issue, dict):
            issue_item = issue.get("Issue", {})
            if isinstance(issue_item, dict):
                result["exchange"] = issue_item.get("Exchange", "")
                result["currency"] = issue_item.get("Currency", "USD")

        # ── Sector / Industry ─────────────────────────────────────────────
        # IBKR embeds GICS or proprietary sector in several locations
        for path in [
            ("CoGeneralInfo", "CoIndustry"),
            ("peerInfo", "IndustryInfo", "Industry"),
        ]:
            node = root
            for key in path:
                node = node.get(key, {}) if isinstance(node, dict) else {}
            if isinstance(node, dict):
                result.setdefault("sector", node.get("@Name", "Unknown"))
                result.setdefault("industry", node.get("@Name", "Unknown"))
            elif isinstance(node, str):
                result.setdefault("sector", node)

        # ── Ratio extraction ──────────────────────────────────────────────
        # IBKR FinSummary nests ratios under Ratios → Group → Ratio
        ratio_groups = root.get("Ratios", {}).get("Group", [])
        if isinstance(ratio_groups, dict):
            ratio_groups = [ratio_groups]

        raw_ratios: Dict[str, float] = {}
        for group in ratio_groups:
            if not isinstance(group, dict):
                continue
            ratios = group.get("Ratio", [])
            if isinstance(ratios, dict):
                ratios = [ratios]
            for r in ratios:
                if not isinstance(r, dict):
                    continue
                field = r.get("@FieldName", "")
                val = _safe_float(r.get("#text") or r.get("Value"))
                if field and val is not None:
                    raw_ratios[field] = val

        # ── Field name mapping ────────────────────────────────────────────
        # Reference: IBKR API docs "Fundamental Data" section
        # fmt: off
        FIELD_MAP = {
            # --- Valuation ---
            "PEEXCLXOR":  ("pe_ratio",            1.0),   # P/E excl. extraordinary
            "APENORM":    ("forward_pe",           1.0),   # Normalized (fwd) P/E
            "PRICE2BK":   ("pb_ratio",             1.0),   # Price / Book
            "TTMPS":      ("ps_ratio",             1.0),   # Price / Sales TTM
            "EV2EBITDA":  ("ev_ebitda",            1.0),   # EV / EBITDA
            # --- Profitability (stored as %, divide by 100) ---
            "TTMROEPCT":  ("roe",                  0.01),  # ROE % TTM
            "TTMROAPCT":  ("roa",                  0.01),  # ROA % TTM
            "TTMNPMGN":   ("profit_margin",        0.01),  # Net profit margin TTM
            "TTMOPMGN":   ("operating_margin",     0.01),  # Operating margin TTM
            "TTMGROSMGN": ("gross_margin",         0.01),  # Gross margin TTM
            # --- Growth (stored as %, divide by 100) ---
            "REVCHNGYR":  ("revenue_growth",       0.01),  # Revenue YoY %
            "EPSCHNGYR":  ("earnings_growth",      0.01),  # EPS YoY %
            "TTMREVCHG":  ("revenue_growth_ttm",   0.01),  # Revenue TTM chg %
            # --- Financial Health ---
            "QCURRATIO":  ("current_ratio",        1.0),
            "QQUICKRATI": ("quick_ratio",          1.0),
            "QLTD2EQ":    ("debt_to_equity",       1.0),   # LT Debt / Equity
            "QTOTD2EQ":   ("total_debt_to_equity", 1.0),
            # --- Dividends ---
            "TTMDIVSHR":  ("dividend_per_share",   1.0),
            "TTMYLD":     ("dividend_yield",       0.01),
            "DIVPAYOUTR": ("payout_ratio",         0.01),
            # --- Per Share ---
            "TTMEPSXOR":  ("eps_ttm",              1.0),
            "BVPS":       ("book_value_per_share", 1.0),
            "TTMFCFSHR":  ("fcf_per_share",        1.0),   # FCF per share TTM
            # --- Size / Risk ---
            "MKTCAP":     ("market_cap",           1.0),
            "BETA":       ("beta",                 1.0),
            "SHROUT":     ("shares_outstanding",   1.0),
        }
        # fmt: on

        for ibkr_field, (our_field, multiplier) in FIELD_MAP.items():
            if ibkr_field in raw_ratios:
                result[our_field] = raw_ratios[ibkr_field] * multiplier

        # --- 52-week high/low from snapshot section if available ---
        snap = root.get("Snapshot", {})
        if isinstance(snap, dict):
            result["52w_high"] = _safe_float(snap.get("High52Week"))
            result["52w_low"]  = _safe_float(snap.get("Low52Week"))
            result["avg_volume"] = _safe_float(snap.get("AvgVolume"))

        return result

    except Exception as e:
        log.error(f"Error parsing FinSummary XML: {e}")
        return {}


def _parse_fin_statements(xml_str: str) -> Dict[str, pd.DataFrame]:
    """
    Parse ReportsFinStatements XML into income statement, balance sheet,
    and cash flow DataFrames (annual and interim).

    Returns dict: {"annual": DataFrame, "interim": DataFrame}
    Each DataFrame has one row per fiscal period (date as index) and
    one column per line item code (e.g., "IncomeStatement_RTLR" for revenue).
    """
    if not xml_str:
        return {}
    try:
        data = xmltodict.parse(xml_str)
        root = data.get("ReportFinancialStatements", {})
        statements = {}

        for period_key in ("AnnualPeriods", "InterimPeriods"):
            label = "annual" if period_key == "AnnualPeriods" else "interim"
            periods_block = root.get(period_key, {})
            if not periods_block:
                continue

            fiscal_periods = periods_block.get("FiscalPeriod", [])
            if isinstance(fiscal_periods, dict):
                fiscal_periods = [fiscal_periods]

            rows = []
            for period in fiscal_periods:
                if not isinstance(period, dict):
                    continue
                row = {"period": period.get("@EndDate", "")}
                for stmt_type in ("IncomeStatement", "BalanceSheet", "CashFlow"):
                    stmt = period.get(stmt_type, {})
                    if not isinstance(stmt, dict):
                        continue
                    items = stmt.get("lineItem", [])
                    if isinstance(items, dict):
                        items = [items]
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        code = item.get("@coaCode", "")
                        val = _safe_float(item.get("#text"))
                        if code and val is not None:
                            row[f"{stmt_type}_{code}"] = val
                rows.append(row)

            if rows:
                df = pd.DataFrame(rows).set_index("period")
                df.index = pd.to_datetime(df.index, errors="coerce")
                df = df.sort_index()
                statements[label] = df

        return statements

    except Exception as e:
        log.error(f"Error parsing FinStatements XML: {e}")
        return {}


# ─── IBKR Fundamental Fetcher ─────────────────────────────────────────────────

class FundamentalFetcher:
    """
    Fetches fundamental data for a single stock via IBKR reqFundamentalData.
    Accepts an optional shared IBKRFeed instance to avoid repeated connections.
    All results are cached to disk (7-day TTL).
    """

    def __init__(self, symbol: str, feed=None):
        """
        Args:
            symbol: Ticker e.g. "AAPL", "700.HK", "SAP.DE"
            feed: Optional shared IBKRFeed. If None, a temporary connection
                  is created and closed after each call.
        """
        self.symbol = symbol
        self._feed = feed
        self._owns_feed = feed is None

    def _ensure_feed(self):
        """Get or create a connected IBKRFeed."""
        if self._feed is None:
            from data_layer.ibkr_feed import IBKRFeed
            self._feed = IBKRFeed()
            self._feed.connect()
        else:
            self._feed.ensure_connected()
        return self._feed

    def _fetch_xml(self, report_type: str) -> Optional[str]:
        """
        Request fundamental data XML from IBKR with caching.
        report_type: "ReportsFinSummary" | "ReportsFinStatements" | "RESC"
        """
        cache_key = f"ibkr_{report_type}_{self.symbol}"
        cached = _load_cache(cache_key)
        if cached is not None:
            return cached

        try:
            feed = self._ensure_feed()
            contract = feed._make_contract(self.symbol)
            qualified = feed.ib.qualifyContracts(contract)
            if not qualified:
                log.warning(f"Could not qualify contract for {self.symbol}")
                return None

            xml_data = feed.ib.reqFundamentalData(qualified[0], report_type)
            feed.ib.sleep(1.5)   # IBKR pacing

            if xml_data:
                _save_cache(cache_key, xml_data)
                log.debug(f"Fetched {report_type} for {self.symbol} "
                          f"({len(xml_data)} bytes)")
            else:
                log.warning(f"No {report_type} data for {self.symbol} — "
                            f"check fundamental data subscription in TWS")
            return xml_data

        except Exception as e:
            log.error(f"IBKR fundamental fetch failed [{self.symbol}] "
                      f"({report_type}): {e}")
            return None
        finally:
            if self._owns_feed and self._feed:
                self._feed.disconnect()
                self._feed = None

    def get_info(self) -> Dict:
        """
        Key stats: P/E, P/B, ROE, margins, growth, market cap, sector, etc.
        Fetches from IBKR ReportsFinSummary and enriches with last price
        to compute FCF yield.
        """
        cache_key = f"info_{self.symbol}"
        cached = _load_cache(cache_key)
        if cached:
            return cached

        xml = self._fetch_xml("ReportsFinSummary")
        result = _parse_fin_summary(xml) if xml else {}
        result["symbol"] = self.symbol

        # Compute FCF yield = FCF per share / last price
        fcf_ps = result.get("fcf_per_share")
        if fcf_ps:
            try:
                feed = self._ensure_feed()
                contract = feed._make_contract(self.symbol)
                qualified = feed.ib.qualifyContracts(contract)
                if qualified:
                    tickers = feed.ib.reqTickers(qualified[0])
                    feed.ib.sleep(1.5)
                    price = tickers[0].last if tickers else None
                    if price and price > 0:
                        result["free_cash_flow_yield"] = fcf_ps / price
            except Exception:
                pass

        if result:
            _save_cache(cache_key, result)
        return result

    def get_financial_statements(self) -> Dict[str, pd.DataFrame]:
        """
        Full financial statements (income, balance sheet, cash flow).
        Returns {"annual": DataFrame, "interim": DataFrame}.
        """
        cache_key = f"statements_{self.symbol}"
        cached = _load_cache(cache_key)
        if cached is not None:
            return cached

        xml = self._fetch_xml("ReportsFinStatements")
        result = _parse_fin_statements(xml) if xml else {}
        if result:
            _save_cache(cache_key, result)
        return result


# ─── Bulk Screener ────────────────────────────────────────────────────────────

class FundamentalScreener:
    """
    Fetches and scores fundamental data for a universe of stocks.
    Reuses a single IBKR connection for all symbols to minimize overhead.
    """

    def __init__(self, symbols: List[str]):
        self.symbols = symbols

    def fetch_all(self, request_delay: float = 1.5) -> pd.DataFrame:
        """
        Fetch fundamental info for all symbols via one shared IBKR connection.
        request_delay: seconds between requests (IBKR pacing — do not set < 1.0).

        Returns:
            DataFrame with one row per symbol, indexed by symbol.
        """
        from data_layer.ibkr_feed import IBKRFeed

        rows = []
        total = len(self.symbols)

        with IBKRFeed() as feed:
            for i, sym in enumerate(self.symbols):
                log.info(f"Fetching fundamentals: {sym} ({i+1}/{total})")
                try:
                    fetcher = FundamentalFetcher(sym, feed=feed)
                    info = fetcher.get_info()
                    rows.append(info if info else {"symbol": sym})
                except Exception as e:
                    log.warning(f"Skipping {sym}: {e}")
                    rows.append({"symbol": sym})
                time.sleep(request_delay)

        if not rows:
            return pd.DataFrame()

        df = pd.DataFrame(rows)
        if "symbol" in df.columns:
            df = df.set_index("symbol")
        return df

    def score_universe(self, df: pd.DataFrame, weights: Dict[str, float]) -> pd.Series:
        """
        Score stocks via cross-sectional percentile ranking on each factor.
        Lower P/E, P/B, D/E → higher score. Higher ROE, growth, FCF → higher score.
        Outliers winsorized at 2.5/97.5 percentile before ranking.

        Returns:
            Series of composite scores [0, 1] indexed by symbol.
        """
        score_df = pd.DataFrame(index=df.index)

        factor_map = {
            "roe":                  ("roe",                  True),
            "revenue_growth":       ("revenue_growth",       True),
            "earnings_growth":      ("earnings_growth",      True),
            "pe_ratio":             ("pe_ratio",             False),
            "pb_ratio":             ("pb_ratio",             False),
            "debt_to_equity":       ("debt_to_equity",       False),
            "free_cash_flow_yield": ("free_cash_flow_yield", True),
        }

        for factor, weight in weights.items():
            if factor not in factor_map:
                continue
            col, higher_better = factor_map[factor]
            if col not in df.columns:
                continue

            series = pd.to_numeric(df[col], errors="coerce")
            series = series.clip(
                lower=series.quantile(0.025),
                upper=series.quantile(0.975),
            )
            ranked = series.rank(pct=True)
            if not higher_better:
                ranked = 1 - ranked
            score_df[factor] = ranked * weight

        composite = score_df.sum(axis=1)
        if composite.max() > 0:
            composite = composite / composite.max()
        return composite.rename("fundamental_score")


# ─── FX Rate via IBKR ─────────────────────────────────────────────────────────

# Hardcoded fallbacks for when IBKR is unreachable
_FX_FALLBACKS = {
    ("CNH", "HKD"): 1.10,
    ("HKD", "CNH"): 0.91,
    ("USD", "HKD"): 7.78,
    ("EUR", "USD"): 1.08,
    ("GBP", "USD"): 1.27,
}


def get_fx_rate(from_ccy: str, to_ccy: str, feed=None) -> float:
    """
    Get live FX rate via IBKR Forex contract.
    IBKR uses CNH (offshore RMB) not CNY for FX pairs.
    Caches result for 1 hour.

    Args:
        from_ccy: e.g. "CNH", "USD", "EUR"
        to_ccy:   e.g. "HKD", "USD"
        feed: Optional shared IBKRFeed instance.

    Returns:
        Float FX rate, or hardcoded fallback if IBKR unavailable.
    """
    cache_key = f"fx_{from_ccy}_{to_ccy}"
    cached = _load_cache(cache_key, ttl_days=FX_CACHE_TTL_HOURS / 24)
    if cached is not None:
        stored_time, rate = cached
        if datetime.now() - stored_time < timedelta(hours=FX_CACHE_TTL_HOURS):
            return rate

    from data_layer.ibkr_feed import IBKRFeed
    from ib_insync import Forex

    owns_feed = feed is None
    try:
        if feed is None:
            feed = IBKRFeed()
            feed.connect()
        feed.ensure_connected()

        contract = Forex(f"{from_ccy}{to_ccy}")
        qualified = feed.ib.qualifyContracts(contract)
        if not qualified:
            raise ValueError(f"Cannot qualify Forex {from_ccy}{to_ccy}")

        tickers = feed.ib.reqTickers(qualified[0])
        feed.ib.sleep(1.5)

        if tickers and tickers[0].last and tickers[0].last > 0:
            rate = float(tickers[0].last)
            _save_cache(cache_key, (datetime.now(), rate))
            log.debug(f"FX {from_ccy}/{to_ccy} = {rate:.5f}")
            return rate

    except Exception as e:
        log.warning(f"IBKR FX rate failed ({from_ccy}/{to_ccy}): {e}. "
                    f"Using fallback.")
    finally:
        if owns_feed and feed:
            feed.disconnect()

    fallback = _FX_FALLBACKS.get((from_ccy, to_ccy),
                _FX_FALLBACKS.get((to_ccy, from_ccy), 1.0))
    log.warning(f"Using fallback FX rate {from_ccy}/{to_ccy} = {fallback}")
    return fallback


# ─── AH Premium Calculator ───────────────────────────────────────────────────

# HK tickers use no leading zeros (IBKR format)
AH_PAIRS = {
    "939.HK":  ("601939", "SSE"),   # CCB
    "1398.HK": ("601398", "SSE"),   # ICBC
    "3988.HK": ("601988", "SSE"),   # BOC
    "2318.HK": ("601318", "SSE"),   # Ping An
    "386.HK":  ("600028", "SSE"),   # Sinopec
    "857.HK":  ("601857", "SSE"),   # PetroChina
    "2600.HK": ("601600", "SSE"),   # Chalco
    "358.HK":  ("600362", "SSE"),   # Jiangxi Copper
    "1088.HK": ("601088", "SSE"),   # China Shenhua
    "6030.HK": ("601066", "SSE"),   # CITIC Securities
    "3328.HK": ("601328", "SSE"),   # Bank of Communications
    "728.HK":  ("600188", "SSE"),   # Yanzhou Coal
}


def get_ah_premiums(feed=None) -> pd.DataFrame:
    """
    Calculate current AH premium for dual-listed stocks via IBKR live quotes.
    H-shares trade on SEHK in HKD.
    A-shares are accessed via IBKR's Stock Connect (Northbound) in CNH.

    AH Premium = (A-share price in HKD / H-share price in HKD) - 1
    A positive premium means A-shares are more expensive than H-shares.

    Returns:
        DataFrame sorted by ah_premium_pct descending.
    """
    from data_layer.ibkr_feed import IBKRFeed
    from ib_insync import Stock

    owns_feed = feed is None
    rows = []

    try:
        if feed is None:
            feed = IBKRFeed()
            feed.connect()
        feed.ensure_connected()

        # Get CNH/HKD rate once for all pairs
        cnh_hkd = get_fx_rate("CNH", "HKD", feed=feed)
        log.info(f"CNH/HKD = {cnh_hkd:.4f}")

        for hk_ticker, (a_code, a_exchange) in AH_PAIRS.items():
            try:
                # H-share contract (SEHK, HKD)
                h_contract = feed._make_contract(hk_ticker)
                h_qual = feed.ib.qualifyContracts(h_contract)
                if not h_qual:
                    log.debug(f"Cannot qualify H-share {hk_ticker}")
                    continue

                # A-share via Stock Connect Northbound (SEHKNTL exchange, CNH)
                # IBKR routes A-shares through SEHKNTL for HK-based accounts
                a_contract = Stock(a_code, "SEHKNTL", "CNH")
                a_qual = feed.ib.qualifyContracts(a_contract)
                if not a_qual:
                    log.debug(f"Cannot qualify A-share {a_code} via SEHKNTL — "
                              f"check Stock Connect subscription")
                    continue

                # Request live snapshots for both legs simultaneously
                tickers = feed.ib.reqTickers(h_qual[0], a_qual[0])
                feed.ib.sleep(2.0)

                h_price = None
                a_price_cnh = None
                for t in tickers:
                    if t.last and t.last > 0:
                        if t.contract.conId == h_qual[0].conId:
                            h_price = float(t.last)
                        elif t.contract.conId == a_qual[0].conId:
                            a_price_cnh = float(t.last)

                if not h_price or not a_price_cnh:
                    log.debug(f"Missing prices for {hk_ticker}: "
                              f"H={h_price}, A={a_price_cnh}")
                    continue

                a_price_hkd = a_price_cnh * cnh_hkd
                premium = (a_price_hkd / h_price) - 1

                rows.append({
                    "hk_ticker":      hk_ticker,
                    "a_code":         a_code,
                    "h_price_hkd":    round(h_price, 4),
                    "a_price_cnh":    round(a_price_cnh, 4),
                    "a_price_hkd":    round(a_price_hkd, 4),
                    "cnh_hkd_rate":   round(cnh_hkd, 4),
                    "ah_premium_pct": round(premium * 100, 2),
                })
                log.info(f"AH premium {hk_ticker}/{a_code}: {premium*100:+.1f}%")

            except Exception as e:
                log.debug(f"AH pair error {hk_ticker}: {e}")
                continue

    except Exception as e:
        log.error(f"get_ah_premiums failed: {e}")
    finally:
        if owns_feed and feed:
            feed.disconnect()

    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values("ah_premium_pct", ascending=False).reset_index(drop=True)
    return df


if __name__ == "__main__":
    # Quick test — requires TWS running with fundamental data subscription
    print("Testing IBKR fundamental fetch for AAPL, MSFT, GOOGL...\n")
    screener = FundamentalScreener(["AAPL", "MSFT", "GOOGL"])
    df = screener.fetch_all()

    if not df.empty:
        display_cols = [c for c in ["pe_ratio", "pb_ratio", "roe",
                                     "revenue_growth", "sector", "market_cap"]
                        if c in df.columns]
        print(df[display_cols].round(3))

        from config.settings import ALPHA_CONFIG
        scores = screener.score_universe(df, ALPHA_CONFIG["fundamental_weights"])
        print("\nFundamental Scores:")
        print(scores.sort_values(ascending=False))
    else:
        print("No data — check TWS connection and Reuters Fundamentals subscription.")

    print("\nTesting AH premiums...")
    ah_df = get_ah_premiums()
    print(ah_df.to_string() if not ah_df.empty else
          "No AH data — check Stock Connect Northbound subscription.")
