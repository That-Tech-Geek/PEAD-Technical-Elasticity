import pandas as pd
import numpy as np
import statsmodels.api as sm

def get_data():
    df = pd.read_csv('final_augmented_dataset_finnhub.csv')
    df['date'] = pd.to_datetime(df['event_date'])
    # Drop where any required columns are NA
    df = df.dropna(subset=['rsi_14', 'sma_dist_50', 'volatility_20', 'momentum_6m', 'stock_return', 'market_return'])
    return df

def winsorize(series, p=0.01):
    lower = series.quantile(p)
    upper = series.quantile(1 - p)
    return series.clip(lower, upper)

def test_h1_rsquared_expansion(df, out_file):
    out_file.write("=== H1: R-SQUARED EXPANSION ACROSS HORIZONS ===\n")
    out_file.write(f"{'Horizon':<10} | {'R-Squared':<10} | {'Adj. R-Squared':<10}\n")
    out_file.write("-" * 38 + "\n")
    
    horizons = ['1D', '3D', '1W', '1M', '3M', '6M', '1Y']
    for h in horizons:
        hdf = df[df['horizon'] == h].copy()
        hdf = hdf.dropna(subset=['stock_return', 'market_return'])
        
        if len(hdf) < 50:
            continue
            
        hdf['surprise_pct'] = winsorize(hdf['surprise_pct'])
        hdf['abnormal_return'] = winsorize(hdf['stock_return'] - hdf['market_return'])
        
        # Univariate Regression
        X = sm.add_constant(hdf[['surprise_pct']])
        y = hdf['abnormal_return']
        
        model = sm.OLS(y, X).fit()
        r2 = model.rsquared
        adj_r2 = model.rsquared_adj
        
        out_file.write(f"{h:<10} | {r2:<10.3f} | {adj_r2:<10.3f}\n")
    out_file.write("\n\n")

def run_regression(df, out_file):
    out_file.write("=== REGRESSION (1Y HORIZON) ===\n")
    
    df_1y = df[df['horizon'] == '1Y'].copy()
    
    df_1y['surprise_pct'] = winsorize(df_1y['surprise_pct'])
    df_1y['abnormal_return_1Y'] = winsorize(df_1y['stock_return'] - df_1y['market_return'])
    df_1y['momentum_6m'] = winsorize(df_1y['momentum_6m'])
    
    # Core variables
    X = df_1y[['surprise_pct', 'rsi_14', 'sma_dist_50', 'volatility_20', 'momentum_6m']].copy()
    X['surprise_x_rsi'] = df_1y['surprise_pct'] * df_1y['rsi_14']
    X = sm.add_constant(X)
    
    y = df_1y['abnormal_return_1Y']
    
    # OLS with Newey-West standard errors
    model = sm.OLS(y, X).fit(cov_type='HAC', cov_kwds={'maxlags':1})
    out_file.write(model.summary().as_text())
    
    # Calculate R-Squared Improvement
    X_uni = sm.add_constant(df_1y[['surprise_pct']])
    model_uni = sm.OLS(y, X_uni).fit()
    
    out_file.write(f"\n\nMultivariate Adj R-Squared: {model.rsquared_adj:.4f}\n")
    out_file.write(f"Univariate Adj R-Squared: {model_uni.rsquared_adj:.4f}\n")
    out_file.write("\n\n")

def enhanced_out_of_sample_test(df, out_file):
    out_file.write("=== ENHANCED OUT-OF-SAMPLE TEST (70/30 SPLIT) ===\n")
    
    df_1y = df[df['horizon'] == '1Y'].copy()
    df_1y['surprise_pct'] = winsorize(df_1y['surprise_pct'])
    df_1y['abnormal_return_1Y'] = winsorize(df_1y['stock_return'] - df_1y['market_return'])
    df_1y['momentum_6m'] = winsorize(df_1y['momentum_6m'])
    
    split_idx = int(len(df_1y) * 0.7)
    train = df_1y.iloc[:split_idx]
    test = df_1y.iloc[split_idx:]
    
    X_train = sm.add_constant(train[['surprise_pct', 'rsi_14', 'sma_dist_50', 'volatility_20', 'momentum_6m']])
    y_train = train['abnormal_return_1Y']
    
    X_test = sm.add_constant(test[['surprise_pct', 'rsi_14', 'sma_dist_50', 'volatility_20', 'momentum_6m']])
    y_test = test['abnormal_return_1Y']
    
    model = sm.OLS(y_train, X_train).fit()
    y_pred = model.predict(X_test)
    
    test_results = pd.DataFrame({'Actual': y_test, 'Predicted': y_pred})
    test_results['Quintile'] = pd.qcut(test_results['Predicted'], 5, labels=False)
    
    mean_ret = test_results.groupby('Quintile')['Actual'].mean()
    std_ret = test_results.groupby('Quintile')['Actual'].std()
    
    q5_mean = mean_ret.iloc[4]
    q3_mean = mean_ret.iloc[2]
    q1_mean = mean_ret.iloc[0]
    
    # Calculate Sharpe Ratio of the L/S Spread
    rf = 0.04
    spread_mean = q5_mean - q1_mean
    # Variance of a difference of independent variables is the sum of variances
    spread_std = np.sqrt(std_ret.iloc[4]**2 + std_ret.iloc[0]**2)
    sharpe_ratio = (spread_mean - rf) / spread_std if spread_std > 0 else np.nan
    
    # Assume 20bps total tx costs + 100bps average borrow fee for shorting
    net_spread = spread_mean - 0.002 - 0.01
    
    out_file.write(f"Quintile 5 (Top Predicted) Mean 1Y Abnormal Return: {q5_mean:.4f}\n")
    out_file.write(f"Quintile 3 (Mid Predicted) Mean 1Y Abnormal Return: {q3_mean:.4f}\n")
    out_file.write(f"Quintile 1 (Bottom Predicted) Mean 1Y Abnormal Return: {q1_mean:.4f}\n")
    out_file.write(f"Gross Long-Short Abnormal Spread: {spread_mean:.4f}\n")
    out_file.write(f"Net Spread (assuming 20bps tx costs + 100bps short borrow fee): {net_spread:.4f}\n")
    out_file.write(f"Strategy Standard Deviation: {spread_std:.4f}\n")
    out_file.write(f"Sharpe Ratio of Long-Short Strategy: {sharpe_ratio:.4f}\n")

def main():
    df = get_data()
    print(f"Loaded {len(df)} records.")
    
    with open('robustness_summary_v4.txt', 'w') as f:
        test_h1_rsquared_expansion(df, f)
        run_regression(df, f)
        enhanced_out_of_sample_test(df, f)
        
    print("Robustness V4 checks complete. Saved to robustness_summary_v4.txt")

if __name__ == '__main__':
    main()
