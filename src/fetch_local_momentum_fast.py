import pandas as pd
import sqlite3

def main():
    print("Loading raw events...")
    df = pd.read_csv('advanced_raw_data_all_horizons.csv')
    df['event_date_str'] = pd.to_datetime(df['event_date']).dt.strftime('%Y-%m-%d')
    events = df[['ticker', 'event_date_str']].drop_duplicates()
    
    print("Connecting to local database...")
    conn = sqlite3.connect('event_elasticity.db')
    cursor = conn.cursor()
    
    results = []
    print(f"Calculating 6-month trailing momentum for {len(events)} events...")
    
    count = 0
    for _, row in events.iterrows():
        ticker = row['ticker']
        evt_date = pd.to_datetime(row['event_date_str'])
        
        start_date = (evt_date - pd.Timedelta(days=180)).strftime('%Y-%m-%d')
        end_date = (evt_date - pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        
        momentum = None
        try:
            query = """
                SELECT close FROM price_bars_daily 
                WHERE ticker = ? AND date >= ? AND date <= ?
                ORDER BY date ASC
            """
            cursor.execute(query, (ticker, start_date, end_date))
            rows = cursor.fetchall()
            
            if len(rows) > 10:
                start_p = rows[0][0]
                end_p = rows[-1][0]
                if start_p and start_p > 0:
                    momentum = (end_p - start_p) / start_p
        except Exception as e:
            print(f"Error for {ticker}: {e}")
            
        results.append({
            'ticker': ticker,
            'event_date_str': row['event_date_str'],
            'momentum_6m': momentum
        })
        count += 1
        if count % 100 == 0:
            print(f"Processed {count}/{len(events)}")
        
    momentum_df = pd.DataFrame(results)
    
    # Merge with original df
    merged = df.merge(momentum_df, on=['ticker', 'event_date_str'], how='left')
    merged = merged.drop(columns=['event_date_str'])
    
    null_count = merged['momentum_6m'].isna().sum()
    print(f"Null count for momentum_6m: {null_count}")
    
    merged.to_csv('final_augmented_dataset_finnhub.csv', index=False)
    print("Saved to final_augmented_dataset_finnhub.csv")

if __name__ == '__main__':
    main()
