# PEAD Technical Elasticity

This repository contains the data pipeline, econometric models, and final research paper for analyzing the Post-Earnings Announcement Drift (PEAD) anomaly conditioned on technical state variables (SMA divergence, historical volatility, and trailing momentum).

## Files
- `Research_Paper_PEAD_Holistic.md`: The final empirical research paper.
- `src/`: Python source code for data ingestion (Finnhub + Polygon), calculation of technical indicators, momentum fetching, and OLS regression modeling (via `statsmodels`).

## Data Bypassing
Due to Finnhub API limits, we cached 4.3 million daily price bars in a local SQLite database (`event_elasticity.db`) to efficiently compute 6-month trailing momentum via vectorized SQL queries.
