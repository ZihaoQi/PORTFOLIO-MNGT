# Quant Trading System — Production Ready
## System 1: Alpha Engine + System 2: Statistical Arbitrage

A quantitative trading system covering **US, European, and Hong Kong stocks** (data source & exection via Interactive Brokers).

---

## Architecture

```
trading_system/
├── config/
│   └── settings.py          ← All parameters live here
├── data_layer/
│   ├── ibkr_feed.py         ← IBKR TWS/Gateway connection
│   ├── fundamental.py       ← yfinance + SimFin financial data
│   ├── macro.py             ← FRED macroeconomic data + regime classifier
│   └── technical.py         ← All technical indicators (no TA-Lib needed)
├── system1_alpha/
│   └── alpha_engine.py      ← 3-layer alpha selection pipeline
├── system2_arbitrage/
│   ├── pair_finder.py       ← Cointegration-based pair discovery
│   ├── signal_gen.py        ← Z-score signals + AH premium signals
│   └── arb_engine.py        ← Orchestrator + live monitor
├── backtest/
│   └── backtester.py        ← Vectorized backtest for both systems
├── dashboard/
│   └── app.py               ← Streamlit monitoring dashboard
├── scheduler.py             ← Main orchestration script
└── requirements.txt
```

---

## Quick Start

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure Settings

Edit `config/settings.py`:

```python
# IBKR Connection (TWS must be running with API enabled)
IBKR_PORT = 7497    # 7497 = TWS paper, 7496 = TWS live, 4002 = Gateway paper, 4001 = Gateway live

# API Keys
FRED_API_KEY = "your_key"  # Free: https://fred.stlouisfed.org/docs/api/api_key.html
```

### 3. Enable IBKR API

In TWS: **Edit → Global Configuration → API → Settings**
- ✅ Enable ActiveX and Socket Clients
- Socket port: 7497 (paper) or 7496 (live)
- ✅ Allow connections from localhost only

---

## System 1: Alpha Engine

**Three-layer pipeline:**

| Layer | Source | Purpose |
|-------|--------|---------|
| Macro | FRED API | Determine regime, sector tilts |
| Fundamental | yfinance | Score: ROE, growth, P/E, P/B, FCF |
| Technical | IBKR | Confirm entry: RSI, MACD, trend, volume |

**Composite Score** = 40% Fundamental + 30% Momentum + 20% Technical + 10% Macro

**Rebalance**: Monthly, first trading day of month
**Universe**: US (S&P constituents) + HK (HSI constituents) + EU (Euro Stoxx 50 constituents)

---

## System 2: Statistical Arbitrage

**Two sub-strategies:**

### Stat-Arb (Cointegrated Pairs)
- Weekly: find pairs via Engle-Granger cointegration test
- Filter: p-value < 0.05, half-life 5-60 days, |correlation| > 0.70
- Entry: Z-score > ±2.0 | Exit: Z-score < ±0.5 | Stop: Z-score > ±3.5
- Dollar-neutral legs

### AH Premium Arbitrage (H vs A shares)
- Pre-defined HK/A-share pairs (CCB, ICBC, Ping An, PetroChina, etc.)
- Entry: AH premium > 15% → Long H-share, Short A-share (via southbound)
- Exit: AH premium < 5%

---

## Key Configuration Parameters

```python
# config/settings.py

ALPHA_CONFIG = {
    "max_positions": 30,          # Max stocks to hold
    "max_position_weight": 0.08,  # 8% max per stock
    "max_sector_weight": 0.25,    # 25% max per sector
    "min_score_threshold": 0.60,  # Minimum composite score to include
    "momentum_lookback_days": 126, # 6-month momentum
    "stop_loss_atr_multiple": 2.5, # Stop = entry - 2.5 × ATR
}

ARBI_CONFIG = {
    "zscore_entry": 2.0,          # Enter when |z| > 2
    "zscore_exit": 0.5,           # Exit when |z| < 0.5
    "zscore_stop": 3.5,           # Stop loss when |z| > 3.5
    "half_life_min": 5,           # Minimum mean reversion speed (days)
    "half_life_max": 60,          # Maximum (slow pairs excluded)
    "max_pairs": 15,              # Max simultaneous pair positions
    "max_capital_per_pair": 0.10, # 10% NAV per pair
    "ah_premium_entry": 0.15,     # Enter AH arb at 15% premium
}
```

---

## Data Sources

| Data | Source | Cost |
|------|--------|------|
| Price data (US/HK/EU) | IBKR TWS API | Free (with subscription) |
| Fundamental data | IBKR TWS API & yfinance | Free |
| Macro data | FRED API | Free |
| European fundamentals | SimFin | Free tier |
| Price fallback | yfinance | Free |

---

## Risk Management

| Control | Alpha | Arbitrage |
|---------|-------|-----------|
| Max position | 8% NAV | 10% NAV |
| Max sector | 25% NAV | N/A |
| Max leverage | 1x (long only) | ~1.5x (dollar neutral) |
| Stop loss | 2.5× ATR | Z-score > 3.5 |
| Max open positions | 30 stocks | 15 pairs |

---

## Scheduling

| Job | Frequency | Time (ET) |
|-----|-----------|-----------|
| Macro regime check | Daily | 08:00 |
| Alpha rebalance | Monthly | 09:35 (last trading day of the month) |
| Arb scan | Every 5 min | Market hours |
| Pair refresh | Weekly | Sunday 20:00 |

---

## Adding More Stocks

Edit `config/settings.py`:

```python
HK_UNIVERSE = ["700.HK", "9988.HK", ...]  # Add your HK stocks (no leading zeros)
EU_UNIVERSE = ["SAP.DE", "ASML.AS", ...]    # Add EU stocks
```

For US, either provide a list or integrate with a data provider that has S&P 500 constituents.

---

## Usage

### Single Run (Dry Run — Recommended First)

```bash
# Run both systems, print signals, no orders placed
python scheduler.py --mode once --dry-run
```

### Alpha Engine Only

```bash
python scheduler.py --mode alpha --dry-run
```

### Arbitrage Engine Only

```bash
python scheduler.py --mode arb --dry-run
```

### Run Backtest

```bash
python scheduler.py --mode backtest
```

### Launch Dashboard

```bash
streamlit run dashboard/app.py
```
Opens at http://localhost:8501

### Live Scheduler (Paper Trading)

```bash
python scheduler.py --mode live
```

### Live Trading ⚠️

```bash
python scheduler.py --mode live --live-trading
# Will ask for confirmation: type CONFIRM
```

---

## System 1: Alpha Engine

**Three-layer pipeline:**

| Layer | Source | Purpose |
|-------|--------|---------|
| Macro | FRED API | Determine regime, sector tilts |
| Fundamental | yfinance | Score: ROE, growth, P/E, P/B, FCF |
| Technical | IBKR | Confirm entry: RSI, MACD, trend, volume |

**Composite Score** = 40% Fundamental + 30% Momentum + 20% Technical + 10% Macro

**Rebalance**: Monthly, last trading day of the month

**Universe**: US (S&P constituents) + HK (HSI constituents) + EU (Euro Stoxx 50 constituents)

---

## System 2: Statistical Arbitrage

**Two sub-strategies:**

### Stat-Arb (Cointegrated Pairs)
- Weekly: find pairs via Engle-Granger cointegration test
- Filter: p-value < 0.05, half-life 5-60 days, |correlation| > 0.70
- Entry: Z-score > ±2.0 | Exit: Z-score < ±0.5 | Stop: Z-score > ±3.5
- Dollar-neutral legs

### AH Premium Arbitrage (H vs A shares)
- Pre-defined HK/A-share pairs (CCB, ICBC, Ping An, PetroChina, etc.)
- Entry: AH premium > 15% → Long H-share, Short A-share (via southbound)
- Exit: AH premium < 5%

---

## Key Configuration Parameters

```python
# config/settings.py

ALPHA_CONFIG = {
    "max_positions": 30,          # Max stocks to hold
    "max_position_weight": 0.08,  # 8% max per stock
    "max_sector_weight": 0.25,    # 25% max per sector
    "min_score_threshold": 0.60,  # Minimum composite score to include
    "momentum_lookback_days": 126, # 6-month momentum
    "stop_loss_atr_multiple": 2.5, # Stop = entry - 2.5 × ATR
}

ARBI_CONFIG = {
    "zscore_entry": 2.0,          # Enter when |z| > 2
    "zscore_exit": 0.5,           # Exit when |z| < 0.5
    "zscore_stop": 3.5,           # Stop loss when |z| > 3.5
    "half_life_min": 5,           # Minimum mean reversion speed (days)
    "half_life_max": 60,          # Maximum (slow pairs excluded)
    "max_pairs": 15,              # Max simultaneous pair positions
    "max_capital_per_pair": 0.10, # 10% NAV per pair
    "ah_premium_entry": 0.15,     # Enter AH arb at 15% premium
}
```

---

## Data Sources

| Data | Source | Cost |
|------|--------|------|
| Price data (US/HK/EU) | IBKR TWS API | Free (with subscription) |
| Fundamental data | IBKR TWS API & yfinance | Free |
| Macro data | FRED API | Free |
| European fundamentals | SimFin | Free tier |
| Price fallback | yfinance | Free |

---

## Risk Management

| Control | Alpha | Arbitrage |
|---------|-------|-----------|
| Max position | 8% NAV | 10% NAV |
| Max sector | 25% NAV | N/A |
| Max leverage | 1x (long only) | ~1.5x (dollar neutral) |
| Stop loss | 2.5× ATR | Z-score > 3.5 |
| Max open positions | 30 stocks | 15 pairs |

---

## Scheduling

| Job | Frequency | Time (ET) |
|-----|-----------|-----------|
| Macro regime check | Daily | 08:00 |
| Alpha rebalance | Monthly | 09:35 (last trading day of the month) |
| Arb scan | Every 5 min | Market hours |
| Pair refresh | Weekly | Sunday 20:00 |

---

## Adding More Stocks

Edit `config/settings.py`:

```python
HK_UNIVERSE = ["700.HK", "9988.HK", ...]  # Add your HK stocks (no leading zeros)
EU_UNIVERSE = ["SAP.DE", "ASML.AS", ...]    # Add EU stocks
```

For US, either provide a list or integrate with a data provider that has S&P 500 constituents.

---

## Common Issues

**IBKR Connection refused**: Make sure TWS/Gateway is running and API is enabled.

**Rate limiting**: IBKR allows 60 historical data requests per 10 minutes. The system auto-throttles.

**yfinance 429 errors**: Add delays or use `PROXY` environment variable.

**Cointegration takes too long**: Reduce universe size or use pre-cached pairs.

---

## Disclaimer

This software is for educational purposes. Always backtest thoroughly before live trading. Past performance does not guarantee future results. The authors are not responsible for any financial losses.
