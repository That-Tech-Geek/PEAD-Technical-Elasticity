import finnhub
import sqlite3
import yfinance as yf
import pandas as pd
import time
import os
import calendar
import sys
import io
from datetime import datetime, timedelta
from dotenv import load_dotenv

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

# Load environment variables
load_dotenv()

# Pool of Finnhub API keys
finnhub_keys = []
for key, value in os.environ.items():
    if key.startswith('FINNHUB_API_KEY_') and value:
        finnhub_keys.append(value)

# Fallback to single key if no numbered keys found
if not finnhub_keys and os.environ.get("FINNHUB_API_KEY"):
    finnhub_keys.append(os.environ.get("FINNHUB_API_KEY"))

if not finnhub_keys:
    raise ValueError("No FINNHUB_API_KEY found in environment or .env file.")

print(f"Loaded {len(finnhub_keys)} Finnhub API keys for load balancing.")

finnhub_clients = [finnhub.Client(api_key=k) for k in finnhub_keys]
_client_idx = 0

def get_finnhub_client():
    global _client_idx
    client = finnhub_clients[_client_idx]
    _client_idx = (_client_idx + 1) % len(finnhub_clients)
    return client

# Rate limiting adjustment based on pool size
SLEEP_TIME = 1.05 / len(finnhub_clients)

DB_PATH = 'event_elasticity.db'

def setup_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    # Main tables
    cursor.execute('''CREATE TABLE IF NOT EXISTS securities (ticker TEXT PRIMARY KEY, name TEXT, sector TEXT)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS price_bars_daily (ticker TEXT, date TEXT, close REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS price_bars_minute (ticker TEXT, datetime TEXT, close REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS macro_events (indicator TEXT, datetime TEXT, actual REAL, estimate REAL, surprise_pct REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS earnings_events (ticker TEXT, datetime TEXT, actual_eps REAL, estimate_eps REAL, surprise_pct REAL)''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS news_events (ticker TEXT, datetime TEXT, headline TEXT, sentiment_score REAL)''')
    
    # Checkpoint tracker
    cursor.execute('''CREATE TABLE IF NOT EXISTS pipeline_progress (task_id TEXT PRIMARY KEY, completed_at TEXT)''')
    
    # Indexes
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_price_daily ON price_bars_daily(ticker, date)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_price_minute ON price_bars_minute(ticker, datetime)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_macro ON macro_events(datetime)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_earnings ON earnings_events(ticker, datetime)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_news ON news_events(ticker, datetime)')
    
    conn.commit()
    return conn

def is_completed(conn, task_id):
    cursor = conn.cursor()
    cursor.execute('SELECT 1 FROM pipeline_progress WHERE task_id = ?', (task_id,))
    return cursor.fetchone() is not None

def mark_completed(conn, task_id):
    cursor = conn.cursor()
    cursor.execute('INSERT OR REPLACE INTO pipeline_progress (task_id, completed_at) VALUES (?, ?)', 
                   (task_id, datetime.now().isoformat()))
    conn.commit()

def fetch_universe(conn):
    task_id = "task1_universe"
    if is_completed(conn, task_id):
        print("Universe already populated.")
        return
    print("Fetching security universe...")
    try:
        import requests
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        sp500_url = 'https://en.wikipedia.org/wiki/List_of_S%26P_500_companies'
        html = requests.get(sp500_url, headers=headers).text
        tables = pd.read_html(io.StringIO(html))
        sp500_table = tables[0]
        tickers = sp500_table['Symbol'].tolist()
        names = sp500_table['Security'].tolist()
        sectors = sp500_table['GICS Sector'].tolist()
        
        # Add core ETFs as requested
        etfs = ['SPY', 'QQQ', 'DIA', 'IWM', 'XLF', 'XLE', 'TLT']
        tickers.extend(etfs)
        names.extend(etfs)
        sectors.extend(['ETF'] * len(etfs))
        
        cursor = conn.cursor()
        for t, n, s in zip(tickers, names, sectors):
            t_clean = t.replace('.', '-') # Clean standard ticker formats (e.g. BRK.B to BRK-B)
            cursor.execute('INSERT OR IGNORE INTO securities (ticker, name, sector) VALUES (?, ?, ?)', 
                           (t_clean, n, s))
        conn.commit()
        mark_completed(conn, task_id)
        print("Universe population complete.")
    except Exception as e:
        print(f"Error fetching universe: {e}")

def fetch_daily_bars(conn, tickers):
    for ticker in tickers:
        print(f"Fetching daily bars via yfinance: {ticker}")
        try:
            import yfinance as yf
            ticker_obj = yf.Ticker(ticker)
            df = ticker_obj.history(period="20y")
            if not df.empty:
                df.index = df.index.strftime('%Y-%m-%d')
                df = df.reset_index()
                cursor = conn.cursor()
                for _, row in df.iterrows():
                    cursor.execute('''
                        INSERT OR IGNORE INTO price_bars_daily (ticker, date, close)
                        VALUES (?, ?, ?)
                    ''', (ticker, row['Date'], row['Close']))
                conn.commit()
        except Exception as e:
            print(f"Failed fetching daily bars for {ticker}: {e}") 

def fetch_minute_bars(conn, tickers):
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=365)
    start_ts = int(start_dt.timestamp())
    end_ts = int(end_dt.timestamp())
    
    for ticker in tickers:
        task_id = f"task3_minute_{ticker}_{end_dt.year}"
        if is_completed(conn, task_id):
            continue
            
        print(f"Fetching 1-minute bars: {ticker}")
        try:
            res = get_finnhub_client().stock_candles(ticker, '1', start_ts, end_ts)
            if res and res.get('s') == 'ok':
                cursor = conn.cursor()
                for i in range(len(res['t'])):
                    dt_str = datetime.fromtimestamp(res['t'][i]).isoformat()
                    close_price = res['c'][i]
                    cursor.execute('INSERT INTO price_bars_minute (ticker, datetime, close) VALUES (?, ?, ?)', 
                                   (ticker, dt_str, close_price))
                conn.commit()
            mark_completed(conn, task_id)
        except Exception as e:
            print(f"Failed fetching minute bars for {ticker}: {e}")
            
        time.sleep(SLEEP_TIME)

def fetch_macro_events(conn):
    for year in range(2010, 2027, 5):
        end_year = min(year + 4, 2026)
        task_id = f"task4_macro_{year}_{end_year}"
        if is_completed(conn, task_id):
            continue
            
        print(f"Fetching Macro Events: {year}-{end_year}")
        try:
            res = get_finnhub_client().calendar_economic(_from=f"{year}-01-01", to=f"{end_year}-12-31")
            if res and res.get('economicCalendar'):
                cursor = conn.cursor()
                for event in res['economicCalendar']:
                    date_str = event.get('time')
                    if not date_str:
                        continue
                        
                    indicator = event.get('event')
                    actual = event.get('actual')
                    estimate = event.get('estimate')
                    
                    if actual is not None and estimate is not None:
                        surprise_pct = (actual - estimate) / abs(estimate) if estimate != 0 else (actual - estimate)
                        dt_str = date_str if ' ' in date_str else f"{date_str} 13:30:00"
                        cursor.execute('INSERT INTO macro_events (indicator, datetime, actual, estimate, surprise_pct) VALUES (?, ?, ?, ?, ?)',
                                       (indicator, dt_str, actual, estimate, surprise_pct))
                conn.commit()
            mark_completed(conn, task_id)
        except Exception as e:
            print(f"Failed fetching macro events {year}-{end_year}: {e}")
            
        time.sleep(SLEEP_TIME)

def fetch_earnings_surprises(conn, tickers):
    for ticker in tickers:
        task_id = f"task5_earnings_{ticker}"
        if is_completed(conn, task_id):
            continue
            
        print(f"Fetching earnings surprises: {ticker}")
        try:
            earnings_res = get_finnhub_client().company_earnings(ticker, limit=100)
            cursor = conn.cursor()
            
            for ev in earnings_res:
                actual = ev.get('actual')
                estimate = ev.get('estimate')
                period = ev.get('period')
                surprise_pct_finnhub = ev.get('surprisePercent')
                
                if actual is not None and estimate is not None and period:
                    surprise_pct = surprise_pct_finnhub if surprise_pct_finnhub is not None else 0
                    if surprise_pct == 0 and estimate != 0:
                        surprise_pct = ((actual - estimate) / abs(estimate)) * 100
                        
                    dt_str = f"{period} 16:00:00"
                    cursor.execute('INSERT INTO earnings_events (ticker, datetime, actual_eps, estimate_eps, surprise_pct) VALUES (?, ?, ?, ?, ?)',
                                   (ticker, dt_str, actual, estimate, surprise_pct))
            conn.commit()
            
            try:
                yf_ticker = yf.Ticker(ticker)
                edates = yf_ticker.earnings_dates
                if edates is not None and not edates.empty:
                    pass
            except Exception:
                pass
                
            mark_completed(conn, task_id)
        except Exception as e:
            print(f"Failed fetching earnings for {ticker}: {e}")
            
        time.sleep(SLEEP_TIME)

def fetch_news_events(conn, tickers):
    sentiment_map = {
        'positive': 1,
        'negative': -1,
        'neutral': 0,
        'bullish': 1,
        'bearish': -1
    }
    
    end_dt = datetime.now()
    start_dt = end_dt - timedelta(days=365)
    
    months_to_cover = []
    curr_dt = start_dt
    while curr_dt < end_dt:
        m_start = curr_dt.replace(day=1)
        last_day = calendar.monthrange(m_start.year, m_start.month)[1]
        m_end = m_start.replace(day=last_day)
        if m_end > end_dt:
            m_end = end_dt
        months_to_cover.append((m_start.strftime("%Y-%m-%d"), m_end.strftime("%Y-%m-%d")))
        curr_dt = m_end + timedelta(days=1)
        
    for ticker in tickers:
        for m_start, m_end in months_to_cover:
            task_id = f"task6_news_{ticker}_{m_start}"
            if is_completed(conn, task_id):
                continue
                
            print(f"Fetching news events: {ticker} ({m_start} to {m_end})")
            try:
                news_list = get_finnhub_client().company_news(ticker, _from=m_start, to=m_end)
                if news_list:
                    cursor = conn.cursor()
                    for article in news_list:
                        headline = article.get('headline')
                        timestamp = article.get('datetime')
                        if not headline or not timestamp:
                            continue
                            
                        dt_str = datetime.fromtimestamp(timestamp).isoformat()
                        sentiment = article.get('sentiment', 0)
                        if isinstance(sentiment, str):
                            sentiment = sentiment_map.get(sentiment.lower(), 0)
                            
                        cursor.execute('INSERT INTO news_events (ticker, datetime, headline, sentiment_score) VALUES (?, ?, ?, ?)',
                                       (ticker, dt_str, headline, sentiment))
                    conn.commit()
                mark_completed(conn, task_id)
            except Exception as e:
                print(f"Failed fetching news for {ticker} ({m_start}): {e}")
                
            time.sleep(SLEEP_TIME)

def main():
    print("[*] Initializing Finnhub + yfinance Ingestion Pipeline...")
    conn = setup_db()
    
    fetch_universe(conn)
    
    cursor = conn.cursor()
    cursor.execute('SELECT ticker FROM securities')
    all_tickers = [row[0] for row in cursor.fetchall()]
    print(f"Universe size: {len(all_tickers)} securities")
    
    fetch_macro_events(conn)
    fetch_earnings_surprises(conn, all_tickers)
    # fetch_minute_bars(conn, all_tickers)
    fetch_daily_bars(conn, all_tickers)
    fetch_news_events(conn, all_tickers)
    
    conn.close()
    print("[+] Pipeline ingestion completed.")

if __name__ == '__main__':
    main()
