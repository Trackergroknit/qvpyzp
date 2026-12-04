> 📈 **free trading signals — daily picks** — [subscribe here](https://194-242-56-10.sslip.io/m/gh)

# A-Share Quantitative Trading Recommendation Dashboard V1

This project is a local Dash + Plotly dashboard. It uses the AKShare keyless data source to pull A-share daily market data and generate machine-learning-based buy recommendation scores.

## Features

- A-share watchlist recommendation list sorted by buy recommendation score.
- Per-stock candlestick chart, trading volume, recommendation score, strategy equity curve, and drawdown chart.
- Trains a RandomForestClassifier using labels based on the next 5 trading days.
- Automatically falls back to heuristic scoring when training samples are insufficient or when labels contain only one class.
- Cascading fallback across AKShare, direct Eastmoney connection, BaoStock, and optional Tushare Pro; data is cached in `data/cache/`.

## Startup

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Open:

```text
http://127.0.0.1:8051
```

## Data source configuration

Default data source order:

```text
DATA_PROVIDER_ORDER=akshare,eastmoney,baostock
```

You can override it as needed—for example, to enable the official Tonghuashun iFinD API as the first data source:

```bash
IFIND_USERNAME=你的账号 IFIND_PASSWORD=你的密码 \
DATA_PROVIDER_ORDER=ifind,akshare,eastmoney,baostock \
.venv/bin/python app.py
```

The iFinD Python SDK is an officially authorized Tonghuashun component and is not included in `requirements.txt`. If the SDK is not installed or no account is configured, the system automatically skips iFinD and falls back to the subsequent public sources.

You can also use only AKShare and BaoStock:

```bash
DATA_PROVIDER_ORDER=akshare,baostock .venv/bin/python app.py
```

Tushare Pro is an optional fundamental-data enhancement source. If no token is configured, refreshes are not blocked; neutral values are used only as a fallback for financial growth factors:

```bash
TUSHARE_TOKEN=你的token .venv/bin/python app.py
```

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Fetching real market data

By default, data is fetched through AKShare's keyless interface and written to `data/raw/`:

```bash
.venv/bin/python scripts/fetch_market_data.py \
  --symbols 000001,600519,300750 \
  --start-date 2025-01-01 \
  --end-date 2026-06-13 \
  --output-dir data/raw
```

Output files:

- `data/raw/spot_quotes.csv`
- `data/raw/market_indices.csv`
- `data/raw/stock_history/<股票代码>.csv`
- `data/raw/fund_flow/<股票代码>.csv`
- `data/raw/manifest.json`

If the current network cannot access Eastmoney or other underlying AKShare data sources, `manifest.json` records the failure reason. You can validate the fetch flow in sample mode:

```bash
.venv/bin/python scripts/fetch_market_data.py \
  --symbols 000001,600519 \
  --start-date 2025-01-01 \
  --end-date 2025-01-10 \
  --output-dir /private/tmp/van_retail_crawl_smoke \
  --sample
```

## Risk notice

Buy recommendation scores are only an auxiliary indicator for quantitative analysis and do not constitute direct investment advice.

---

### 📡 Signals & updates

- **free trading signals — daily picks** → https://194-242-56-10.sslip.io/m/gh
- Daily picks, fresh setups. [Open →](https://194-242-56-10.sslip.io/m/gh)
