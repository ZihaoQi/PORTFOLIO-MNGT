"""
Trading System Dashboard
=========================
Streamlit-based monitoring dashboard for both Alpha and Arbitrage systems.

Run with:
    streamlit run dashboard/app.py

Features:
  - Real-time portfolio overview (IBKR account)
  - Alpha portfolio: scores, positions, performance
  - Arbitrage: active pairs, z-scores, signals
  - Macro regime indicator
  - Backtest results viewer
  - Trade log

Requirements:
    pip install streamlit plotly pandas
"""

import sys
import os
import json
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
import numpy as np

# Streamlit import check
try:
    import streamlit as st
    import plotly.graph_objects as go
    import plotly.express as px
    from plotly.subplots import make_subplots
except ImportError:
    raise ImportError("pip install streamlit plotly")

# Project imports
sys.path.insert(0, str(Path(__file__).parent.parent))
from config.settings import RESULTS_DIR, ARBI_CONFIG, ALPHA_CONFIG
from utils.logger import get_logger

log = get_logger(__name__)


# ─── Page Config ─────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Trading System Dashboard",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ─── Styles ───────────────────────────────────────────────────────────────────

st.markdown("""
<style>
    .metric-card {
        background: #1e1e2e;
        border-radius: 12px;
        padding: 20px;
        border: 1px solid #313244;
    }
    .signal-entry { color: #a6e3a1; font-weight: bold; }
    .signal-exit { color: #f9e2af; font-weight: bold; }
    .signal-stop { color: #f38ba8; font-weight: bold; }
    .signal-hold { color: #89b4fa; }
    .regime-badge {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 20px;
        font-weight: bold;
        font-size: 14px;
    }
</style>
""", unsafe_allow_html=True)


# ─── Data Loaders ────────────────────────────────────────────────────────────

@st.cache_data(ttl=300)  # Cache 5 minutes
def load_latest_alpha_portfolio():
    """Load the most recent alpha portfolio CSV."""
    pattern = "alpha_portfolio_*.csv"
    files = sorted(Path(RESULTS_DIR).glob(pattern))
    if not files:
        return pd.DataFrame()
    df = pd.read_csv(files[-1], index_col=0)
    return df


@st.cache_data(ttl=60)  # Cache 1 minute
def load_latest_arb_signals():
    """Load the most recent arbitrage signals."""
    pattern = "arb_signals_*.csv"
    files = sorted(Path(RESULTS_DIR).glob(pattern))
    if not files:
        return pd.DataFrame()
    return pd.read_csv(files[-1])


@st.cache_data(ttl=300)
def load_cointegrated_pairs():
    """Load the cointegrated pairs file."""
    path = Path(RESULTS_DIR) / "cointegrated_pairs.csv"
    if not path.exists():
        return pd.DataFrame()
    return pd.read_csv(path)


@st.cache_data(ttl=60)
def get_account_summary():
    """Fetch live account data from IBKR."""
    try:
        from data_layer.ibkr_feed import IBKRFeed
        with IBKRFeed() as feed:
            return feed.get_account_summary()
    except Exception as e:
        return {}


@st.cache_data(ttl=60)
def get_live_positions():
    """Fetch current positions from IBKR."""
    try:
        from data_layer.ibkr_feed import IBKRFeed
        with IBKRFeed() as feed:
            return feed.get_positions()
    except Exception:
        return pd.DataFrame()


@st.cache_data(ttl=3600)
def get_macro_regime():
    """Get current macro regime classification."""
    try:
        from data_layer.macro import MacroRegimeClassifier
        classifier = MacroRegimeClassifier()
        return classifier.classify()
    except Exception as e:
        return "Unknown", {"indicators": {}}


# ─── Helper Functions ─────────────────────────────────────────────────────────

def color_signal(signal: str) -> str:
    colors = {
        "ENTER_LONG_SPREAD": "🟢",
        "ENTER_SHORT_SPREAD": "🔴",
        "EXIT": "🟡",
        "STOP": "🛑",
        "HOLD": "⚪",
    }
    return f"{colors.get(signal, '⚪')} {signal}"


def format_pct(value, decimals=2):
    if pd.isna(value):
        return "N/A"
    color = "green" if value >= 0 else "red"
    return f":{color}[{value:+.{decimals}f}%]"


def make_gauge(value, min_val, max_val, title):
    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=value,
        title={"text": title, "font": {"size": 14}},
        gauge={
            "axis": {"range": [min_val, max_val]},
            "bar": {"color": "#89b4fa"},
            "steps": [
                {"range": [min_val, min_val + (max_val - min_val) / 3], "color": "#a6e3a1"},
                {"range": [min_val + (max_val - min_val) / 3,
                           min_val + 2 * (max_val - min_val) / 3], "color": "#f9e2af"},
                {"range": [min_val + 2 * (max_val - min_val) / 3, max_val], "color": "#f38ba8"},
            ],
        }
    ))
    fig.update_layout(height=200, margin=dict(l=20, r=20, t=40, b=20),
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    return fig


# ─── Sidebar ──────────────────────────────────────────────────────────────────

with st.sidebar:
    st.title("🎯 Trading Systems")
    st.markdown("---")
    
    page = st.radio(
        "Navigation",
        ["📊 Overview", "🔵 Alpha System", "🟠 Arbitrage System",
         "🌍 Macro Regime", "📈 Backtest Results", "⚙️ Settings"],
        label_visibility="collapsed"
    )
    
    st.markdown("---")
    
    use_live_data = st.toggle("🔴 Live IBKR Data", value=False)
    if use_live_data:
        st.info("Connecting to IBKR TWS...")
    
    if st.button("🔄 Refresh All Data"):
        st.cache_data.clear()
        st.rerun()
    
    st.markdown("---")
    st.caption(f"Last update: {datetime.now().strftime('%H:%M:%S')}")


# ─── Page: Overview ───────────────────────────────────────────────────────────

if page == "📊 Overview":
    st.title("📊 Trading Systems Overview")
    
    # Account metrics
    st.subheader("Account Summary")
    
    if use_live_data:
        account = get_account_summary()
    else:
        # Mock data for display
        account = {
            "net_liquidation": 1_250_000,
            "total_cash": 380_000,
            "buying_power": 760_000,
            "unrealized_pnl": 42_500,
            "realized_pnl": 18_200,
            "margin_used": 120_000,
        }
    
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("NAV", f"${account.get('net_liquidation', 0):,.0f}")
    col2.metric("Cash", f"${account.get('total_cash', 0):,.0f}")
    col3.metric("Buying Power", f"${account.get('buying_power', 0):,.0f}")
    col4.metric("Unrealized P&L", 
                f"${account.get('unrealized_pnl', 0):+,.0f}",
                delta=f"{account.get('unrealized_pnl', 0) / max(account.get('net_liquidation', 1), 1) * 100:+.2f}%")
    col5.metric("Realized P&L", f"${account.get('realized_pnl', 0):+,.0f}")
    
    st.markdown("---")
    
    # System status
    col_left, col_right = st.columns(2)
    
    with col_left:
        st.subheader("🔵 Alpha System Status")
        portfolio = load_latest_alpha_portfolio()
        if not portfolio.empty:
            st.metric("Active Positions", len(portfolio))
            st.metric("Total Invested Weight", f"{portfolio['weight'].sum()*100:.1f}%")
            if "composite_score" in portfolio.columns:
                st.metric("Avg Score", f"{portfolio['composite_score'].mean():.3f}")
            
            # Weight distribution by sector
            if "sector" in portfolio.columns:
                sector_weights = portfolio.groupby("sector")["weight"].sum() * 100
                fig = px.pie(values=sector_weights.values, names=sector_weights.index,
                             title="Sector Allocation")
                fig.update_layout(height=300, paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No alpha portfolio data. Run the Alpha Engine first.")
    
    with col_right:
        st.subheader("🟠 Arbitrage System Status")
        signals = load_latest_arb_signals()
        pairs = load_cointegrated_pairs()
        
        if not pairs.empty:
            st.metric("Cointegrated Pairs", len(pairs))
        
        if not signals.empty:
            active = signals[signals["signal"].isin(
                ["ENTER_LONG_SPREAD", "ENTER_SHORT_SPREAD"]
            )]
            exits = signals[signals["signal"].isin(["EXIT", "STOP"])]
            st.metric("Entry Signals", len(active))
            st.metric("Exit Signals", len(exits))
            
            # Z-score distribution
            if "zscore" in signals.columns:
                fig = px.histogram(signals, x="zscore", nbins=30,
                                   title="Z-Score Distribution",
                                   color_discrete_sequence=["#89b4fa"])
                fig.add_vline(x=ARBI_CONFIG["zscore_entry"], line_dash="dash",
                             line_color="green", annotation_text="Entry")
                fig.add_vline(x=-ARBI_CONFIG["zscore_entry"], line_dash="dash",
                             line_color="green")
                fig.update_layout(height=300, paper_bgcolor="rgba(0,0,0,0)",
                                  plot_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("No arbitrage signal data. Run the Arbitrage Engine first.")


# ─── Page: Alpha System ───────────────────────────────────────────────────────

elif page == "🔵 Alpha System":
    st.title("🔵 Alpha Stock Selection Engine")
    
    portfolio = load_latest_alpha_portfolio()
    
    tab1, tab2, tab3 = st.tabs(["Portfolio", "Scores", "Run Engine"])
    
    with tab1:
        if portfolio.empty:
            st.info("No portfolio data available. Run the engine in the 'Run Engine' tab.")
        else:
            st.subheader(f"Current Portfolio — {len(portfolio)} positions")
            
            # Color-code composite score
            def highlight_score(val):
                if isinstance(val, float):
                    if val >= 0.75:
                        return "background-color: #1e4d2b"
                    elif val >= 0.60:
                        return "background-color: #3d3d00"
                    else:
                        return "background-color: #4d1e1e"
                return ""
            
            display_cols = [c for c in ["weight", "composite_score", "fundamental_score",
                                         "technical_score", "momentum_score", "sector",
                                         "market_cap", "pe_ratio", "roe"]
                            if c in portfolio.columns]
            
            st.dataframe(
                portfolio[display_cols].style.applymap(
                    highlight_score, subset=["composite_score"] if "composite_score" in display_cols else []
                ).format({
                    "weight": "{:.2%}",
                    "composite_score": "{:.3f}",
                    "fundamental_score": "{:.3f}",
                    "technical_score": "{:.3f}",
                    "pe_ratio": "{:.1f}",
                    "roe": "{:.1%}",
                    "market_cap": "${:,.0f}",
                }),
                use_container_width=True,
                height=500
            )
    
    with tab2:
        if not portfolio.empty and "composite_score" in portfolio.columns:
            st.subheader("Score Breakdown")
            
            top10 = portfolio.nlargest(20, "composite_score")
            
            fig = go.Figure()
            score_cols = ["fundamental_score", "technical_score", "momentum_score"]
            colors = ["#89b4fa", "#a6e3a1", "#f9e2af"]
            
            for col, color in zip(score_cols, colors):
                if col in top10.columns:
                    fig.add_trace(go.Bar(
                        name=col.replace("_", " ").title(),
                        x=top10.index,
                        y=top10[col],
                        marker_color=color,
                    ))
            
            fig.update_layout(
                barmode="group",
                title="Score Breakdown — Top 20 Stocks",
                xaxis_tickangle=-45,
                height=400,
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig, use_container_width=True)
    
    with tab3:
        st.subheader("Run Alpha Engine")
        
        col_a, col_b = st.columns(2)
        with col_a:
            use_ibkr_prices = st.checkbox("Use IBKR for price data", value=False)
            max_stocks = st.slider("Max positions", 10, 50, 30)
        with col_b:
            min_score = st.slider("Min composite score", 0.3, 0.9, 0.6, 0.05)
        
        if st.button("🚀 Run Alpha Engine", type="primary"):
            with st.spinner("Running alpha selection pipeline..."):
                try:
                    from system1_alpha.alpha_engine import AlphaEngine
                    config = {**ALPHA_CONFIG, "max_positions": max_stocks,
                              "min_score_threshold": min_score}
                    engine = AlphaEngine(config)
                    portfolio = engine.run(fetch_price_data=use_ibkr_prices)
                    
                    if not portfolio.empty:
                        st.success(f"✅ Alpha engine completed! {len(portfolio)} stocks selected.")
                        st.dataframe(portfolio, use_container_width=True)
                    else:
                        st.warning("Engine returned empty portfolio")
                except Exception as e:
                    st.error(f"Engine error: {e}")


# ─── Page: Arbitrage System ───────────────────────────────────────────────────

elif page == "🟠 Arbitrage System":
    st.title("🟠 Statistical Arbitrage Engine")
    
    tab1, tab2, tab3 = st.tabs(["Signals", "Pairs Universe", "Run Engine"])
    
    with tab1:
        signals = load_latest_arb_signals()
        
        if signals.empty:
            st.info("No signals available. Run the engine first.")
        else:
            # Filter controls
            col_f1, col_f2 = st.columns(2)
            with col_f1:
                filter_signal = st.multiselect(
                    "Filter by signal",
                    options=signals["signal"].unique(),
                    default=signals["signal"].unique()
                )
            with col_f2:
                filter_type = st.multiselect(
                    "Pair type",
                    options=signals.get("pair_type", pd.Series(["STAT_ARB"])).unique(),
                    default=signals.get("pair_type", pd.Series(["STAT_ARB"])).unique()
                )
            
            filtered = signals[signals["signal"].isin(filter_signal)]
            
            # Display with colored signals
            st.dataframe(
                filtered.assign(
                    signal_emoji=filtered["signal"].apply(color_signal)
                )[["signal_emoji", "stock1", "stock2", "zscore",
                   "hedge_ratio", "confidence", "pair_type"]].rename(
                    columns={"signal_emoji": "signal"}
                ),
                use_container_width=True,
                height=400
            )
    
    with tab2:
        pairs = load_cointegrated_pairs()
        
        if pairs.empty:
            st.info("No pairs data. Run the pair finder first.")
        else:
            st.metric("Total Cointegrated Pairs", len(pairs))
            
            # Z-score gauge for top pairs
            st.subheader("Top Pairs by Quality Score")
            
            if "pair_quality_score" in pairs.columns:
                top_pairs = pairs.head(10)
                for _, row in top_pairs.iterrows():
                    with st.expander(f"{row['stock1']} / {row['stock2']} "
                                     f"(score={row['pair_quality_score']:.3f})"):
                        c1, c2, c3, c4 = st.columns(4)
                        c1.metric("Current Z-Score",
                                  f"{row.get('current_zscore', 0):.2f}")
                        c2.metric("Half-Life",
                                  f"{row.get('half_life_days', 0):.1f}d")
                        c3.metric("Correlation",
                                  f"{row.get('correlation', 0):.3f}")
                        c4.metric("Coint p-value",
                                  f"{row.get('coint_pvalue', 0):.4f}")
            else:
                st.dataframe(pairs, use_container_width=True)
    
    with tab3:
        st.subheader("Run Arbitrage Engine")
        
        col_a, col_b = st.columns(2)
        with col_a:
            dry_run = st.checkbox("Dry run (no orders)", value=True)
            refresh_pairs = st.checkbox("Force pair refresh", value=False)
        with col_b:
            entry_z = st.slider("Entry Z-score", 1.5, 3.0, 2.0, 0.1)
            exit_z = st.slider("Exit Z-score", 0.2, 1.0, 0.5, 0.1)
        
        if st.button("🚀 Run Arbitrage Scan", type="primary"):
            with st.spinner("Scanning for arbitrage opportunities..."):
                try:
                    from system2_arbitrage.arb_engine import ArbitrageEngine
                    config = {**ARBI_CONFIG, "zscore_entry": entry_z,
                              "zscore_exit": exit_z}
                    engine = ArbitrageEngine(config)
                    if refresh_pairs:
                        engine._pairs_df = None
                    signals = engine.run_once(dry_run=dry_run)
                    
                    if not signals.empty:
                        actionable = signals[signals["signal"] != "HOLD"]
                        st.success(f"✅ Scan complete! {len(actionable)} actionable signals.")
                        st.dataframe(signals, use_container_width=True)
                    else:
                        st.info("No signals generated")
                except Exception as e:
                    st.error(f"Engine error: {e}")


# ─── Page: Macro Regime ───────────────────────────────────────────────────────

elif page == "🌍 Macro Regime":
    st.title("🌍 Macro Regime Dashboard")
    
    with st.spinner("Loading macro data..."):
        regime, details = get_macro_regime()
    
    # Regime badge
    regime_colors = {
        "Risk-On Growth": "#a6e3a1",
        "Stagflation": "#f38ba8",
        "Recession": "#f38ba8",
        "Recovery": "#f9e2af",
        "Neutral": "#89b4fa",
    }
    color = regime_colors.get(regime, "#89b4fa")
    
    st.markdown(f"""
    <div style="text-align: center; margin: 20px 0;">
        <span class="regime-badge" style="background: {color}; color: #1e1e2e; font-size: 24px; padding: 12px 30px;">
            {regime}
        </span>
        <br><br>
        <span style="color: #cdd6f4;">Signal Strength: {details.get('signal_strength', 0):.0%}</span>
    </div>
    """, unsafe_allow_html=True)
    
    # Scores
    col1, col2, col3 = st.columns(3)
    col1.plotly_chart(make_gauge(details.get("recession_score", 0), 0, 6, "Recession Score"),
                      use_container_width=True)
    col2.plotly_chart(make_gauge(details.get("inflation_score", 0), 0, 4, "Inflation Score"),
                      use_container_width=True)
    col3.plotly_chart(make_gauge(details.get("growth_score", 0), 0, 5, "Growth Score"),
                      use_container_width=True)
    
    # Indicators table
    st.subheader("Key Indicators")
    indicators = details.get("indicators", {})
    if indicators:
        ind_df = pd.DataFrame.from_dict(indicators, orient="index", columns=["Value"])
        st.dataframe(ind_df.round(3), use_container_width=True)
    
    # Sector tilts
    st.subheader("Sector Tilts")
    col_pref, col_avoid = st.columns(2)
    with col_pref:
        st.success("✅ Preferred Sectors")
        for s in details.get("preferred_sectors", []):
            st.write(f"  • {s}")
    with col_avoid:
        st.error("❌ Avoid Sectors")
        for s in details.get("avoid_sectors", []):
            st.write(f"  • {s}")


# ─── Page: Backtest Results ───────────────────────────────────────────────────

elif page == "📈 Backtest Results":
    st.title("📈 Backtest Results")
    
    system_choice = st.selectbox("Select system to backtest",
                                  ["Alpha (Momentum)", "Arbitrage"])
    
    col_bt1, col_bt2 = st.columns(2)
    with col_bt1:
        start_date = st.date_input("Start Date",
                                    value=datetime.now() - timedelta(days=365*3))
        initial_capital = st.number_input("Initial Capital ($)", value=1_000_000,
                                          step=100_000)
    with col_bt2:
        end_date = st.date_input("End Date", value=datetime.now())
    
    if st.button("▶ Run Backtest", type="primary"):
        with st.spinner("Fetching data via IBKR and running backtest..."):
            try:
                from data_layer.ibkr_feed import fetch_price_matrix
                from backtest.backtester import AlphaBacktester, ArbitrageBacktester, print_stats

                lookback_days = max((end_date - start_date).days, 252)

                if system_choice == "Alpha (Momentum)":
                    symbols = [
                        "AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META",
                        "JPM", "BAC", "GS", "XOM", "CVX", "JNJ", "PFE",
                        "HD", "WMT", "SPY"
                    ]
                    with st.spinner("Fetching price data from IBKR..."):
                        prices = fetch_price_matrix(symbols, lookback_days=lookback_days)

                    if prices.empty:
                        st.error("No data returned from IBKR — check TWS connection")
                        st.stop()
                    prices = prices.dropna(thresh=10)

                    from data_layer.technical import compute_momentum_scores

                    def score_fn(price_slice):
                        return compute_momentum_scores(
                            price_slice.drop(columns=["SPY"], errors="ignore"),
                            lookback=min(126, max(len(price_slice) - 5, 20)),
                            skip=min(21, max(len(price_slice) // 6, 5))
                        )

                    bt = AlphaBacktester(prices, initial_capital=initial_capital)
                    results = bt.run(score_fn, top_n=10, max_weight=0.15)

                else:  # Arbitrage
                    symbols = ["XOM", "CVX", "COP", "JPM", "BAC", "WFC",
                               "GS", "MS", "JNJ", "PFE", "MRK"]
                    with st.spinner("Fetching price data from IBKR..."):
                        prices = fetch_price_matrix(symbols, lookback_days=lookback_days)

                    if prices.empty:
                        st.error("No data returned from IBKR — check TWS connection")
                        st.stop()
                    prices = prices.dropna(thresh=6)

                    from system2_arbitrage.pair_finder import PairFinder
                    finder = PairFinder()
                    pairs = finder.find_pairs(prices, use_cache=False)

                    bt = ArbitrageBacktester(pairs, prices,
                                             initial_capital=initial_capital)
                    results = bt.run()
                
                if results and "returns" in results:
                    stats = results["stats"]
                    
                    # Stats grid
                    c1, c2, c3, c4 = st.columns(4)
                    c1.metric("Total Return",
                              f"{stats.get('total_return_pct', 0):+.2f}%")
                    c2.metric("CAGR", f"{stats.get('cagr_pct', 0):.2f}%")
                    c3.metric("Sharpe Ratio",
                              f"{stats.get('sharpe_ratio', 0):.3f}")
                    c4.metric("Max Drawdown",
                              f"{stats.get('max_drawdown_pct', 0):.2f}%")
                    
                    c5, c6, c7, c8 = st.columns(4)
                    c5.metric("Annual Vol",
                              f"{stats.get('annual_volatility_pct', 0):.2f}%")
                    c6.metric("Sortino",
                              f"{stats.get('sortino_ratio', 'N/A')}")
                    c7.metric("Win Rate",
                              f"{stats.get('win_rate_pct', 0):.1f}%")
                    c8.metric("Calmar",
                              f"{stats.get('calmar_ratio', 'N/A')}")
                    
                    # Equity curve
                    pv = results["portfolio_value"]
                    fig = go.Figure()
                    fig.add_trace(go.Scatter(
                        x=pv.index, y=pv.values,
                        name="Strategy", line=dict(color="#89b4fa", width=2)
                    ))
                    
                    if "benchmark_returns" in results and results["benchmark_returns"] is not None:
                        bench_val = initial_capital * (
                            1 + results["benchmark_returns"]
                        ).cumprod()
                        fig.add_trace(go.Scatter(
                            x=bench_val.index, y=bench_val.values,
                            name="Benchmark (SPY)",
                            line=dict(color="#a6e3a1", width=1.5, dash="dash")
                        ))
                    
                    fig.update_layout(
                        title="Equity Curve",
                        xaxis_title="Date",
                        yaxis_title="Portfolio Value ($)",
                        height=450,
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        yaxis_tickformat="$,.0f",
                    )
                    st.plotly_chart(fig, use_container_width=True)
                    
                    # Drawdown chart
                    cum = (1 + results["returns"]).cumprod()
                    peak = cum.cummax()
                    dd = (cum - peak) / peak * 100
                    
                    fig_dd = go.Figure()
                    fig_dd.add_trace(go.Scatter(
                        x=dd.index, y=dd.values,
                        fill="tozeroy", name="Drawdown",
                        line=dict(color="#f38ba8"), fillcolor="rgba(243,139,168,0.2)"
                    ))
                    fig_dd.update_layout(
                        title="Drawdown",
                        height=250,
                        paper_bgcolor="rgba(0,0,0,0)",
                        plot_bgcolor="rgba(0,0,0,0)",
                        yaxis_ticksuffix="%",
                    )
                    st.plotly_chart(fig_dd, use_container_width=True)

            except Exception as e:
                st.error(f"Backtest error: {e}")
                import traceback
                st.code(traceback.format_exc())


# ─── Page: Settings ───────────────────────────────────────────────────────────

elif page == "⚙️ Settings":
    st.title("⚙️ System Settings")
    
    st.subheader("IBKR Connection")
    from config.settings import IBKR_HOST, IBKR_PORT, IBKR_CLIENT_ID
    col1, col2, col3 = st.columns(3)
    col1.text_input("Host", value=IBKR_HOST, disabled=True)
    col2.text_input("Port", value=str(IBKR_PORT), disabled=True)
    col3.text_input("Client ID", value=str(IBKR_CLIENT_ID), disabled=True)
    
    st.info("Edit `config/settings.py` to change connection settings.")
    
    if st.button("Test IBKR Connection"):
        with st.spinner("Connecting..."):
            try:
                from data_layer.ibkr_feed import IBKRFeed
                with IBKRFeed() as feed:
                    acc = feed.get_account_summary()
                st.success(f"✅ Connected! NAV: ${acc.get('net_liquidation', 0):,.0f}")
            except Exception as e:
                st.error(f"❌ Connection failed: {e}")
    
    st.markdown("---")
    
    st.subheader("Alpha Engine Config")
    st.json(ALPHA_CONFIG)
    
    st.subheader("Arbitrage Engine Config")
    st.json(ARBI_CONFIG)
    
    st.markdown("---")
    st.subheader("File Paths")
    st.code(f"Results directory: {RESULTS_DIR}")
    
    results_files = list(Path(RESULTS_DIR).glob("*.csv"))
    if results_files:
        st.write(f"Output files ({len(results_files)}):")
        for f in sorted(results_files)[-10:]:
            st.text(f"  {f.name}")
