import pandas as pd
import numpy as np
import yfinance as yf
from datetime import timedelta
import concurrent.futures
import time

def process_event(row):
    ticker = row['ticker']
    event_date = pd.to_datetime(row['event_date'])
    industry = 'Unknown'
    momentum_6m = np.nan
    
    try:
        industry = yf.Ticker(ticker).info.get('sector', 'Unknown')
        
        # 6 month momentum
        start_date = event_date - timedelta(days=180)
        end_date = event_date - timedelta(days=1)
        
        hist = yf.download(ticker, start=start_date.strftime('%Y-%m-%d'), end=end_date.strftime('%Y-%m-%d'), progress=False)
        if not hist.empty and len(hist) > 10:
            # Handle multiindex columns if yfinance > 0.2
            if isinstance(hist.columns, pd.MultiIndex):
                close_col = hist['Close'].iloc[:, 0]
            else:
                close_col = hist['Close']
                
            start_price = close_col.iloc[0]
            end_price = close_col.iloc[-1]
            if start_price > 0:
                momentum_6m = (end_price - start_price) / start_price
    except Exception as e:
        pass
        
    return {
        'ticker': ticker,
        'event_date': event_date.strftime('%Y-%m-%d'),
        'momentum_6m': momentum_6m,
        'industry': industry
    }

def fetch_controls_threaded():
    df = pd.read_csv('advanced_raw_data_all_horizons.csv')
    events = df[['ticker', 'event_date']].drop_duplicates()
    
    print(f"Fetching momentum and industry for {len(events)} unique events via ThreadPool...")
    
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as executor:
        futures = [executor.submit(process_event, row) for _, row in events.iterrows()]
        
        for i, future in enumerate(concurrent.futures.as_completed(futures)):
            results.append(future.result())
            if (i+1) % 50 == 0:
                print(f"Completed {i+1}/{len(events)}")
                
    controls_df = pd.DataFrame(results)
    
    df['event_date_str'] = pd.to_datetime(df['event_date']).dt.strftime('%Y-%m-%d')
    merged = df.merge(controls_df, left_on=['ticker', 'event_date_str'], right_on=['ticker', 'event_date'], how='left', suffixes=('', '_y'))
    
    if 'event_date_y' in merged.columns:
        merged = merged.drop(columns=['event_date_y'])
    if 'event_date_str' in merged.columns:
        merged = merged.drop(columns=['event_date_str'])
        
    merged.to_csv('final_augmented_dataset.csv', index=False)
    print("Saved to final_augmented_dataset.csv")

if __name__ == '__main__':
    fetch_controls_threaded()
