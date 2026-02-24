"""
IBKR Data Feed
==============
Connects to Interactive Brokers TWS/Gateway via ib_insync.
Provides historical bars, real-time quotes, fundamental data,
and account information.

Requirements:
    pip install ib_insync pandas numpy
    TWS or IB Gateway must be running with API enabled.
"""

import time
import asyncio
from datetime import datetime, timedelta
from typing import List, Optional, Dict, Tuple
import pandas as pd
import numpy as np

try:
    from ib_insync import (
        IB, Stock, Forex, Contract, BarData,
        MarketOrder, LimitOrder, util
    )
except ImportError:
    raise ImportError("Please install ib_insync: pip install ib_insync")

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.settings import IBKR_HOST, IBKR_PORT, IBKR_CLIENT_ID
from utils.logger import get_logger

log = get_logger(__name__)


class IBKRFeed:
    """
    Production-ready IBKR data feed.
    Handles connection, reconnection, rate limiting, and data normalization.
    """

    # IBKR pacing: max 60 historical requests per 10 minutes
    _REQUEST_INTERVAL = 0.5   # seconds between requests

    def __init__(self, host: str = IBKR_HOST, port: int = IBKR_PORT,
                 client_id: int = IBKR_CLIENT_ID):
        self.host = host
        self.port = port
        self.client_id = client_id
        self.ib = IB()
        self._connected = False

    # ─── Connection Management ────────────────────────────────────────────────

    def connect(self, timeout: int = 30) -> bool:
        """Connect to TWS/Gateway with retry logic."""
        for attempt in range(3):
            try:
                self.ib.connect(self.host, self.port, clientId=self.client_id,
                                timeout=timeout)
                self._connected = True
                log.info(f"Connected to IBKR at {self.host}:{self.port} "
                         f"(client_id={self.client_id})")
                return True
            except Exception as e:
                log.warning(f"Connection attempt {attempt+1}/3 failed: {e}")
                time.sleep(5)
        log.error("Failed to connect to IBKR after 3 attempts")
        return False

    def disconnect(self):
        """Gracefully disconnect."""
        if self._connected:
            self.ib.disconnect()
            self._connected = False
            log.info("Disconnected from IBKR")

    def ensure_connected(self):
        """Reconnect if connection was lost."""
        if not self.ib.isConnected():
            log.warning("Connection lost, attempting reconnect...")
            self.connect()

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *args):
        self.disconnect()

    # ─── Contract Helpers ─────────────────────────────────────────────────────

    def _make_contract(self, symbol: str) -> Contract:
        """
        Auto-detect exchange and create appropriate contract.
        Supports US stocks, HK stocks (*.HK), European stocks (*.DE, *.PA, etc.)
        """
        if symbol.endswith(".HK"):
            ticker = symbol.replace(".HK", "")
            return Stock(ticker, "SEHK", "HKD")
        elif symbol.endswith(".DE"):
            return Stock(symbol.replace(".DE", ""), "IBIS", "EUR")
        elif symbol.endswith(".PA"):
            return Stock(symbol.replace(".PA", ""), "SBF", "EUR")
        elif symbol.endswith(".AS"):
            return Stock(symbol.replace(".AS", ""), "AEB", "EUR")
        elif symbol.endswith(".MI"):
            return Stock(symbol.replace(".MI", ""), "BVME", "EUR")
        elif symbol.endswith(".MC"):
            return Stock(symbol.replace(".MC", ""), "BM", "EUR")
        elif symbol.endswith(".IR"):
            return Stock(symbol.replace(".IR", ""), "ISEQ", "EUR")
        else:
            # Default: US stock on SMART routing
            return Stock(symbol, "SMART", "USD")

    def qualify_contract(self, symbol: str) -> Optional[Contract]:
        """Qualify a contract with IBKR to get full details."""
        self.ensure_connected()
        contract = self._make_contract(symbol)
        try:
            qualified = self.ib.qualifyContracts(contract)
            if qualified:
                return qualified[0]
        except Exception as e:
            log.error(f"Failed to qualify contract {symbol}: {e}")
        return None

    # ─── Historical Data ──────────────────────────────────────────────────────

    def get_historical_bars(
        self,
        symbol: str,
        duration: str = "1 Y",
        bar_size: str = "1 day",
        what_to_show: str = "ADJUSTED_LAST",
    ) -> Optional[pd.DataFrame]:
        """
        Fetch historical OHLCV bars for a symbol.

        Args:
            symbol: Ticker symbol (e.g., "AAPL", "700.HK", "SAP.DE")
            duration: IBKR duration string ("1 D", "1 W", "1 M", "1 Y", "2 Y")
            bar_size: IBKR bar size ("1 min", "5 mins", "1 hour", "1 day")
            what_to_show: "ADJUSTED_LAST", "TRADES", "MIDPOINT", "BID", "ASK"

        Returns:
            DataFrame with columns: open, high, low, close, volume
            Index: DatetimeIndex
        """
        self.ensure_connected()
        contract = self._make_contract(symbol)

        try:
            bars = self.ib.reqHistoricalData(
                contract,
                endDateTime="",
                durationStr=duration,
                barSizeSetting=bar_size,
                whatToShow=what_to_show,
                useRTH=True,
                formatDate=1,
            )
            time.sleep(self._REQUEST_INTERVAL)

            if not bars:
                log.warning(f"No historical data returned for {symbol}")
                return None

            df = util.df(bars)
            df = df.set_index("date")
            df.index = pd.to_datetime(df.index)
            df = df[["open", "high", "low", "close", "volume"]].astype(float)
            df.index.name = "date"
            log.debug(f"Fetched {len(df)} bars for {symbol}")
            return df

        except Exception as e:
            log.error(f"Error fetching historical data for {symbol}: {e}")
            return None

    def get_bulk_historical(
        self,
        symbols: List[str],
        duration: str = "1 Y",
        bar_size: str = "1 day",
    ) -> Dict[str, pd.DataFrame]:
        """
        Fetch historical data for multiple symbols with rate limiting.
        Returns dict of {symbol: DataFrame}.
        """
        results = {}
        total = len(symbols)
        for i, sym in enumerate(symbols):
            log.info(f"Fetching historical data: {sym} ({i+1}/{total})")
            df = self.get_historical_bars(sym, duration, bar_size)
            if df is not None and not df.empty:
                results[sym] = df
            time.sleep(self._REQUEST_INTERVAL)  # IBKR pacing
        log.info(f"Successfully fetched data for {len(results)}/{total} symbols")
        return results

    # ─── Real-time Quotes ─────────────────────────────────────────────────────

    def get_snapshot(self, symbols: List[str]) -> pd.DataFrame:
        """
        Get current market snapshot (last price, bid, ask, volume).
        
        Returns:
            DataFrame with columns: last, bid, ask, volume, change_pct
        """
        self.ensure_connected()
        contracts = [self._make_contract(s) for s in symbols]
        
        try:
            tickers = self.ib.reqTickers(*contracts)
            self.ib.sleep(2)  # Wait for data

            rows = []
            for t in tickers:
                sym = t.contract.symbol
                rows.append({
                    "symbol": sym,
                    "last": t.last,
                    "bid": t.bid,
                    "ask": t.ask,
                    "volume": t.volume,
                    "open": t.open,
                    "high": t.high,
                    "low": t.low,
                    "close": t.close,
                    "change_pct": ((t.last - t.close) / t.close * 100)
                                  if t.close and t.last else None,
                })
            return pd.DataFrame(rows).set_index("symbol")
        except Exception as e:
            log.error(f"Error fetching snapshot: {e}")
            return pd.DataFrame()

    # ─── Account Information ──────────────────────────────────────────────────

    def get_account_summary(self) -> Dict:
        """Get account NAV, cash, margin, and other key metrics."""
        self.ensure_connected()
        try:
            summary = self.ib.accountSummary()
            data = {item.tag: item.value for item in summary}
            return {
                "net_liquidation": float(data.get("NetLiquidation", 0)),
                "total_cash": float(data.get("TotalCashValue", 0)),
                "buying_power": float(data.get("BuyingPower", 0)),
                "gross_position_value": float(data.get("GrossPositionValue", 0)),
                "unrealized_pnl": float(data.get("UnrealizedPnL", 0)),
                "realized_pnl": float(data.get("RealizedPnL", 0)),
                "margin_used": float(data.get("InitMarginReq", 0)),
            }
        except Exception as e:
            log.error(f"Error fetching account summary: {e}")
            return {}

    def get_positions(self) -> pd.DataFrame:
        """Get all current positions."""
        self.ensure_connected()
        try:
            positions = self.ib.positions()
            rows = []
            for pos in positions:
                rows.append({
                    "symbol": pos.contract.symbol,
                    "exchange": pos.contract.exchange,
                    "currency": pos.contract.currency,
                    "quantity": pos.position,
                    "avg_cost": pos.avgCost,
                    "market_value": pos.position * pos.avgCost,  # approximate
                })
            return pd.DataFrame(rows)
        except Exception as e:
            log.error(f"Error fetching positions: {e}")
            return pd.DataFrame()

    # ─── Order Execution ──────────────────────────────────────────────────────

    def place_market_order(self, symbol: str, quantity: int,
                           action: str = "BUY") -> Optional[object]:
        """
        Place a market order.
        
        Args:
            symbol: Ticker symbol
            quantity: Number of shares (positive)
            action: "BUY" or "SELL"
            
        Returns:
            Trade object from ib_insync
        """
        self.ensure_connected()
        contract = self._make_contract(symbol)
        qualified = self.ib.qualifyContracts(contract)
        if not qualified:
            log.error(f"Could not qualify contract for {symbol}")
            return None

        order = MarketOrder(action, abs(quantity))
        trade = self.ib.placeOrder(qualified[0], order)
        log.info(f"Placed {action} market order: {abs(quantity)} shares of {symbol}")
        return trade

    def place_limit_order(self, symbol: str, quantity: int,
                          limit_price: float, action: str = "BUY") -> Optional[object]:
        """Place a limit order."""
        self.ensure_connected()
        contract = self._make_contract(symbol)
        qualified = self.ib.qualifyContracts(contract)
        if not qualified:
            log.error(f"Could not qualify contract for {symbol}")
            return None

        order = LimitOrder(action, abs(quantity), limit_price)
        trade = self.ib.placeOrder(qualified[0], order)
        log.info(f"Placed {action} limit order: {abs(quantity)} shares of "
                 f"{symbol} @ {limit_price}")
        return trade

    def cancel_all_orders(self):
        """Cancel all open orders."""
        self.ensure_connected()
        open_orders = self.ib.openOrders()
        for order in open_orders:
            self.ib.cancelOrder(order)
        log.info(f"Cancelled {len(open_orders)} open orders")


# ─── Convenience function ─────────────────────────────────────────────────────

def fetch_price_matrix(symbols: List[str], lookback_days: int = 252) -> pd.DataFrame:
    """
    Convenience: fetch close prices for a list of symbols into a single DataFrame.
    Uses context manager to auto-connect/disconnect.
    
    Returns:
        DataFrame with symbols as columns, dates as index
    """
    duration = f"{max(lookback_days // 252 + 1, 1)} Y"
    
    with IBKRFeed() as feed:
        data = feed.get_bulk_historical(symbols, duration=duration)
    
    if not data:
        return pd.DataFrame()
    
    closes = {sym: df["close"] for sym, df in data.items()}
    price_matrix = pd.DataFrame(closes)
    
    # Trim to requested lookback
    cutoff = price_matrix.index[-1] - pd.Timedelta(days=lookback_days)
    return price_matrix[price_matrix.index >= cutoff]


if __name__ == "__main__":
    # Quick test
    with IBKRFeed() as feed:
        print("Account Summary:")
        print(feed.get_account_summary())
        
        print("\nFetching AAPL 1-month bars:")
        df = feed.get_historical_bars("AAPL", duration="1 M")
        if df is not None:
            print(df.tail())
