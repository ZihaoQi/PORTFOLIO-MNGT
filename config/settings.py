"""
Global configuration for the trading system.
Edit this file to customize all parameters.
"""

# ─────────────────────────────────────────
# IBKR CONNECTION
# ─────────────────────────────────────────
IBKR_HOST = "127.0.0.1"
IBKR_PORT = 4002          # 7497 = TWS paper, 7496 = TWS live, 4002 = Gateway paper, 4001 = Gateway live
IBKR_CLIENT_ID = 1

# ─────────────────────────────────────────
# DATA SOURCES (API KEYS)
# ─────────────────────────────────────────
FRED_API_KEY = "YOUR_API_KEYS"          # https://fred.stlouisfed.org/docs/api/api_key.html (free)
POLYGON_API_KEY = "YOUR_API_KEYS"       # https://polygon.io (free tier available)
SIMFIN_API_KEY = "YOUR_API_KEYS"        # https://simfin.com (free tier available)
NEWS_API_KEY = "YOUR_API_KEYS"          # https://newsapi.org (free tier available)

# ─────────────────────────────────────────
# UNIVERSE DEFINITION
# ─────────────────────────────────────────
US_UNIVERSE = [            # S&P 500 constituents
  "NVDA","AAPL","MSFT","AMZN","GOOGL","GOOG","META","AVGO","TSLA","BRK B",
  "WMT","LLY","JPM","XOM","JNJ","V","MU","MA","COST","ABBV",
  "ORCL","PG","HD","BAC","CVX","GE","CAT","KO","NFLX","AMD",
  "PLTR","MRK","CSCO","LRCX","AMAT","PM","RTX","GS","MS","WFC",
  "UNH","TMUS","MCD","LIN","PEP","GEV","AXP","INTC","IBM","VZ",
  "AMGN","ABT","T","TXN","NEE","KLAC","TMO","C","GILD","DIS",
  "APH","BA","DE","TJX","ISRG","ADI","CRM","BLK","SCHW","ANET",
  "UNP","HON","PFE","LOW","LMT","QCOM","DHR","SYK","UBER","WELL",
  "ETN","NEM","COP","CB","PLD","APP","PH","MDT","BKNG","GLW",
  "BMY","ACN","VRTX","SPGI","HCA","PGR","COF","PANW","MCK","MO",
  "CME","CMCSA","BSX","SBUX","CEG","NOW","NOC","SO","HWM","TT",
  "ADBE","INTU","DUK","SNDK","CVS","UPS","WDC","FCX","GD","NKE",
  "WM","EQIX","MAR","SHW","FDX","PNC","BX","WMB","STX","AMT",
  "CRWD","JCI","MMM","ICE","USB","ECL","MRSH","ITW","REGN","ADP",
  "KKR","EMR","MNST","RCL","PWR","CRH","CMI","SNPS","ORLY","DELL",
  "CTAS","BK","MCO","CSX","MDLZ","CL","MSI","SLB","CDNS","CI",
  "ELV","ABNB","TDG","KMI","GM","HLT","WBD","COR","DASH","AEP",
  "NSC","RSG","TEL","AON","LHX","EOG","PCAR","TRV","APO","ROST",
  "SPG","HOOD","TFC","AZO","APD","BKR","PSX","O","SRE","DLR",
  "VLO","AFL","NXPI","MPWR","MPC","VST","FTNT","URI","AJG","D",
  "F","OKE","ALL","PSA","CAH","AME","GWW","CARR","ZTS","BDX",
  "FAST","TGT","OXY","CTVA","EA","FIX","TRGP","IDXX","TER","EXC",
  "CIEN","MET","XEL","KEYS","FANG","EW","CMG","ETR","GRMN","DHI",
  "ADSK","YUM","HSY","CVNA","FITB","NDAQ","WAB","ROK","DAL","KR",
  "PEG","SYY","AIG","CBRE","COIN","CCL","AMP","MLM","MCHP","VTR",
  "VMC","NUE","PYPL","ODFL","PCG","EL","KDP","ED","MSCI","HIG",
  "CCI","NRG","GEHC","RMD","EBAY","LVS","WEC","EQT","IR","LYV",
  "KMB","TTWO","KVUE","EME","DDOG","ROP","ACGL","OTIS","TPL","A",
  "PRU","STT","HBAN","UAL","MTB","CPRT","WDAY","AXON","DG","IRM",
  "VICI","ADM","WAT","EXR","IBKR","TDY","FISV","PAYX","DOV","XYL",
  "TPR","AEE","XYZ","FICO","CBOE","DTE","RJF","ATO","ULTA","HAL",
  "CTSH","KHC","FE","ROL","BIIB","STLD","EIX","LEN","CHTR","TSCO",
  "MTD","PPG","DXCM","CNP","ES","WTW","JBL","STZ","PPL","IQV",
  "HUBB","ON","DVN","PHM","WRB","CFG","HPE","NTRS","FSLR","AWK",
  "DLTR","VRSK","ARES","OMC","RF","CINF","CHD","LUV","AVB","EXE",
  "FIS","DRI","SYF","STE","WSM","GIS","EQR","SW","LH","Q",
  "BRO","IP","CTRA","BG","CMS","AMCR","CPAY","KEY","EXPE","VLTO",
  "DGX","EFX","GPN","L","TSN","RL","LDOS","NI","HUM","DOW",
  "SBAC","CNC","CHRW","IFF","ALB","JBHT","LULU","NVR","DD","BR",
  "PKG","TROW","CSGP","PFG","SNA","INCY","EXPD","NTAP","MRNA","ZBH",
  "VRSN","LII","EVRG","MKC","LNT","SMCI","VTRS","LYB","PTC","WY",
  "BALL","FTV","WST","PODD","TXT","HII","HPQ","HOLX","DECK","PNR",
  "ESS","APTV","COO","TKO","GPC","NDSN","CDW","KIM","J","INVH",
  "TRMB","MAA","IEX","CLX","AVY","FFIV","MAS","CF","UHS","REG",
  "AKAM","BF B","BEN","HRL","HAS","EG","ALLE","TYL","ERIE","GNRC",
  "SWK","HST","DPZ","BBY","GEN","ALGN","SOLV","UDR","DOC","BLDR",
  "GDDY","SJM","PNW","PSKY","TTD","AES","ZBRA","FOX","GL","IVZ",
  "JKHY","WYNN","CPT","FOXA","RVTY","BAX","AIZ","NCLH","AOS","IT",
  "APA","DVA","TAP","HSIC","BXP","FRT","ARE","MOS","CAG","SWKS",
  "MGM","TECH","NWSA","POOL","CPB","MOH","CRL","MTCH","EPAM","FDS",
  "LW","PAYC","NWS"
]
HK_UNIVERSE = [            # HSI constituents
  "1.HK","2.HK","3.HK","5.HK","6.HK","12.HK","16.HK","27.HK","66.HK","101.HK",
  "175.HK","241.HK","267.HK","285.HK","288.HK","291.HK","300.HK","316.HK","322.HK","386.HK",
  "388.HK","669.HK","688.HK","700.HK","728.HK","762.HK","823.HK","836.HK","857.HK","868.HK",
  "881.HK","883.HK","939.HK","941.HK","960.HK","968.HK","981.HK","992.HK","1024.HK","1038.HK",
  "1044.HK","1088.HK","1093.HK","1099.HK","1109.HK","1113.HK","1177.HK","1209.HK","1211.HK","1299.HK",
  "1378.HK","1398.HK","1801.HK","1810.HK","1876.HK","1928.HK","1929.HK","1997.HK","2015.HK","2020.HK",
  "2057.HK","2269.HK","2313.HK","2318.HK","2319.HK","2331.HK","2359.HK","2382.HK","2388.HK","2618.HK",
  "2628.HK","2688.HK","2899.HK","3690.HK","3692.HK","3968.HK","3988.HK","6618.HK","6690.HK","6862.HK",
  "9618.HK","9633.HK","9888.HK","9901.HK","9961.HK","9988.HK","9992.HK","9999.HK"
]
EU_UNIVERSE = [            # European blue chips (STOXX 50 subset)
    
    # "BAYN.DE", "BNP.PA", "CRH.IR", "DTE.DE", "ENEL.MI",
    # "ENI.MI", "IBE.MC", "IFX.DE", "INGA.AS", "ISP.MI",
    # "LINDE.DE", "LIN.DE", "MC.PA", "MUV2.DE", "OR.PA",
    # "PHIA.AS", "RMS.PA", "SAF.PA", "SAN.PA", "SAP.DE",
    # "SIE.DE", "SU.PA", "TTE.PA", "UCG.MI", "UNA.AS",
    "BNP.PA"
]

# ─────────────────────────────────────────
# SYSTEM 1: ALPHA ENGINE PARAMETERS
# ─────────────────────────────────────────
ALPHA_CONFIG = {
    # Fundamental scoring weights
    "fundamental_weights": {
        "roe": 0.20,
        "revenue_growth": 0.15,
        "earnings_growth": 0.15,
        "pe_ratio": 0.15,
        "pb_ratio": 0.10,
        "debt_to_equity": 0.10,
        "free_cash_flow_yield": 0.15,
    },
    # Momentum parameters
    "momentum_lookback_days": 126,   # 6-month momentum
    "momentum_skip_days": 21,         # skip last month (reversal effect)
    # Technical entry
    "rsi_period": 14,
    "rsi_oversold": 40,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "atr_period": 14,
    # Portfolio construction
    "max_positions": 30,
    "max_position_weight": 0.08,      # 8% max per position
    "max_sector_weight": 0.25,        # 25% max per sector
    "min_score_threshold": 0.60,      # minimum composite score to include
    # Rebalance
    "rebalance_frequency": "monthly",  # daily, weekly, monthly
    # Risk management
    "stop_loss_atr_multiple": 2.5,
    "take_profit_atr_multiple": 5.0,
}

# ─────────────────────────────────────────
# SYSTEM 2: ARBITRAGE ENGINE PARAMETERS
# ─────────────────────────────────────────
ARBI_CONFIG = {
    # Pair finding
    "cointegration_pvalue": 0.05,
    "min_correlation": 0.70,
    "lookback_days": 252,              # 1 year for cointegration test
    # Signal generation
    "zscore_entry": 2.0,              # enter when z-score > 2
    "zscore_exit": 0.5,               # exit when z-score < 0.5
    "zscore_stop": 3.5,               # stop loss when z-score > 3.5
    "half_life_min": 5,               # minimum half-life days
    "half_life_max": 60,              # maximum half-life days
    # Position sizing
    "max_pairs": 15,
    "max_capital_per_pair": 0.10,     # 10% of capital per pair
    "dollar_neutral": True,
    # Monitoring
    "signal_check_interval_minutes": 5,
    # AH Premium arbitrage (HK-specific)
    "ah_premium_entry": 0.15,         # enter when AH premium > 15%
    "ah_premium_exit": 0.05,          # exit when AH premium < 5%
}

# ─────────────────────────────────────────
# MACRO INDICATORS (FRED series IDs)
# ─────────────────────────────────────────
MACRO_INDICATORS = {
    "us_10y_yield": "GS10",
    "us_2y_yield": "GS2",
    "fed_funds_rate": "FEDFUNDS",
    "us_cpi": "CPIAUCSL",
    "us_pmi": "MANEMP",
    "us_gdp_growth": "A191RL1Q225SBEA",
    "us_unemployment": "UNRATE",
    "usd_index": "DTWEXBGS",
    "vix": "VIXCLS",
    "credit_spread": "BAMLH0A0HYM2",   # HY spread
}

# ─────────────────────────────────────────
# PATHS
# ─────────────────────────────────────────
import os
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
LOG_DIR = os.path.join(BASE_DIR, "logs")
RESULTS_DIR = os.path.join(BASE_DIR, "results")

for d in [DATA_DIR, LOG_DIR, RESULTS_DIR]:
    os.makedirs(d, exist_ok=True)

# ─────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────
LOG_LEVEL = "INFO"   # DEBUG, INFO, WARNING, ERROR
