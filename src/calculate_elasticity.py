import sqlite3
import pandas as pd
import numpy as np
import os
import yfinance as yf
from scipy.optimize import minimize

DB_PATH = 'event_elasticity.db'

def get_trading_days_offset(date_str, offset_days):
    """Simple approximation: add calendar days. 
    A robust version would use pandas bdate_range."""
    dt = pd.to_datetime(date_str)
    # Approx: 1 trading day = 1.4 calendar days (to account for weekends)
    return (dt + timedelta(days=offset_days * 1.4)).strftime('%Y-%m-%d')

def load_and_align_data(conn, horizon='1D'):
    print(f"[*] Aligning data for {horizon} horizon...")
    
    # Load events
    events_df = pd.read_sql_query("SELECT * FROM earnings_events", conn)
    if events_df.empty:
        print("    [!] No earnings events found yet.")
        return pd.DataFrame()
        
    events_df['event_date'] = pd.to_datetime(events_df['datetime']).dt.date.astype(str)
    events_df['event_dt'] = pd.to_datetime(events_df['datetime'])
    
    # Load daily prices
    daily_df = pd.read_sql_query("SELECT * FROM price_bars_daily", conn)
    daily_df['date'] = pd.to_datetime(daily_df['date']).dt.date.astype(str)
    
    # Load sentiment
    news_df = pd.read_sql_query("SELECT ticker, datetime, sentiment_score FROM news_events", conn)
    news_df['news_date'] = pd.to_datetime(news_df['datetime']).dt.date.astype(str)
    
    # Separate SPY for market return via yfinance
    print("    [*] Fetching SPY market data via yfinance...")
    spy_ticker = yf.Ticker("SPY")
    spy_hist = spy_ticker.history(period="15y")
    spy_hist.index = spy_hist.index.strftime('%Y-%m-%d')
    spy_df = spy_hist.reset_index()
    spy_df = spy_df.rename(columns={'Date': 'date', 'Close': 'spy_close'})
    
    results = []
    
    offset_map = {'1D': 1, '3D': 3, '1W': 5}
    offset_days = offset_map.get(horizon, 1)
    
    # Pre-sort to allow fast index lookups
    daily_df.sort_values(['ticker', 'date'], inplace=True)
    daily_df.reset_index(drop=True, inplace=True)
    # Create a mapping from (ticker, date) to its integer index
    price_idx_map = {(row.ticker, row.date): i for i, row in enumerate(daily_df.itertuples(index=False))}
    
    # SPY map
    spy_map = {row.date: row.spy_close for row in spy_df.itertuples(index=False)}
    
    # Sentiment map optimization
    news_df['news_date'] = pd.to_datetime(news_df['news_date'])
    news_grouped = news_df.groupby('ticker')
    
    for _, event in events_df.iterrows():
        tck = event['ticker']
        ev_date = event['event_date']
        surprise = event['surprise_pct']
        
        if (tck, ev_date) not in price_idx_map:
            continue
        idx = price_idx_map[(tck, ev_date)]
        
        # Ensure the future index exists and belongs to the same ticker
        future_idx = idx + offset_days
        if future_idx >= len(daily_df):
            continue
        if daily_df.iloc[future_idx]['ticker'] != tck:
            continue
            
        p0 = daily_df.iloc[idx]['close']
        pk = daily_df.iloc[future_idx]['close']
        if p0 == 0:
            continue
        stock_ret = (pk - p0) / p0
        
        # Get market return
        horizon_date = daily_df.iloc[future_idx]['date']
        if ev_date not in spy_map or horizon_date not in spy_map:
            continue
        spy0 = spy_map[ev_date]
        spyk = spy_map[horizon_date]
        if spy0 == 0:
            continue
        mkt_ret = (spyk - spy0) / spy0
        
        # Sentiment
        sentiment = 0.0
        try:
            if tck in news_grouped.groups:
                tck_news = news_grouped.get_group(tck)
                ev_dt = pd.to_datetime(ev_date)
                prev_dt = ev_dt - pd.Timedelta(days=7)
                mask = (tck_news['news_date'] >= prev_dt) & (tck_news['news_date'] <= ev_dt)
                if mask.any():
                    sentiment = float(tck_news.loc[mask, 'sentiment_score'].mean())
        except Exception:
            pass
            
        results.append({
            'ticker': tck,
            'event_date': ev_date,
            'horizon': horizon,
            'surprise_pct': float(surprise) if surprise else 0.0,
            'stock_return': float(stock_ret),
            'market_return': float(mkt_ret),
            'sentiment': sentiment
        })
        
    return pd.DataFrame(results)
def constrained_objective(beta, X, y, l2_penalty=0.1):
    """
    Objective function: Minimize RSS + L2 Regularization (Ridge)
    Model: y = beta_0 + beta_1 * surprise + beta_2 * mkt_ret + beta_3 * sentiment
    """
    preds = np.dot(X, beta)
    rss = np.sum((y - preds)**2)
    l2 = l2_penalty * np.sum(beta[1:]**2) # Penalize non-intercept betas
    return rss + l2

def run_elasticity_model(df):
    if df.empty or len(df) < 5:
        print("    [!] Not enough data to run elasticity model.")
        return None
        
    # Drop NaNs
    df = df.dropna()
    
    y = df['stock_return'].values
    
    # X matrix: [Intercept, Surprise, Market Return, Sentiment]
    X = np.column_stack((
        np.ones(len(df)), 
        df['surprise_pct'].values,
        df['market_return'].values,
        df['sentiment'].values
    ))
    
    # Initial guess
    initial_beta = np.zeros(4)
    
    # Constraints & Bounds
    # beta_0 (intercept): unbound
    # beta_1 (surprise elasticity): unbound (we want to see the pure direction)
    # beta_2 (market beta): bounded [0.0, 3.0] (stock should follow market positively usually)
    # beta_3 (sentiment): bounded [-0.5, 0.5]
    bounds = [
        (None, None),     # Intercept
        (None, None),     # Surprise (Ceteris Paribus Elasticity)
        (0.0, 3.0),       # Market Control Beta
        (-0.5, 0.5)       # Sentiment Beta
    ]
    
    res = minimize(constrained_objective, initial_beta, args=(X, y, 0.1), bounds=bounds, method='SLSQP')
    
    return res.x

def main():
    if not os.path.exists(DB_PATH):
        print(f"[!] Database {DB_PATH} not found. Ensure ingest_data.py is running.")
        return
        
    conn = sqlite3.connect(DB_PATH)
    
    horizons = ['1D', '3D', '1W']
    results_summary = []
    
    for h in horizons:
        df = load_and_align_data(conn, horizon=h)
        betas = run_elasticity_model(df)
        
        if betas is not None:
            print(f"\n[+] Optimization Results for {h} Horizon:")
            print(f"    Intercept:          {betas[0]:.4f}")
            print(f"    Surprise Elasticity: {betas[1]:.4f}")
            print(f"    Market Beta:        {betas[2]:.4f}")
            print(f"    Sentiment Beta:     {betas[3]:.4f}")
            
            results_summary.append({
                'Horizon': h,
                'Intercept': betas[0],
                'Surprise_Elasticity': betas[1],
                'Market_Beta': betas[2],
                'Sentiment_Beta': betas[3],
                'N_Samples': len(df)
            })
            
    conn.close()
    
    if results_summary:
        res_df = pd.DataFrame(results_summary)
        res_df.to_csv('ceteris_paribus_elasticities.csv', index=False)
        print("\n[+] Exported ceteris_paribus_elasticities.csv successfully.")

if __name__ == '__main__':
    main()
