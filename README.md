# Stock Direction AI
Looks up a listed company online, downloads market data, and estimates the next trading session's direction with a machine-learning model.

## Run
    python -m pip install -r requirements.txt
    python app.py
Open http://localhost:8000 and enter a company name or ticker, such as `Apple`, `AAPL`, or `RELIANCE.NS`.

The web app searches Yahoo Finance for the company, downloads up to five years of daily history, and checks its latest available one-minute price bar. Use **Refresh data** to request a fresh snapshot. Yahoo quotes may be delayed or unavailable; this is not an exchange-grade real-time feed. No CSV upload or sample dataset is used in the web prediction flow.

The analysis includes an estimated next-session up probability, an indicator signal-mix bar, daily and intraday charts, backtest comparisons, and technical metrics. These are general model outputs, not personalized buy/sell instructions.

Use the sidebar to switch between **Stock analysis** and a separate **Mutual funds** research page. The fund explorer searches Indian scheme names and categories using MFAPI.in, displays recent NAVs (within 30 days), and excludes older NAV records. Select a scheme name to open its in-app details page with scheme metadata and published NAV history. MFAPI.in is credited as the data source without linking to its raw JSON response. This is a research starting point, not a fund recommendation. Verify scheme details, risks, fees, and suitability with official fund documents.

The sidebar includes separate **Wishlist**, **Compare stocks**, and **Account** pages alongside stock analysis and mutual-fund research. Add a prediction to your Wishlist from its analysis page. Compare 2–4 stocks by latest available price, daily change, model direction and UP estimate, technical signal mix, RSI, and backtest accuracy; prices remain in each market's currency. Account contains only the local profile and preferred-market setting. The app provides predictions and research helpers only; wallet, portfolio, and trading screens/actions are not available. Existing local SQLite data is preserved, but wallet and portfolio records are not shown or changed. The profile and wishlist use `%LOCALAPPDATA%\StockDirectionAI\user_data.sqlite3` on Windows. This local profile does not provide sign-in or multi-user access; do not expose this development server to the public internet.

## Deploy to Vercel
The Vercel configuration serves this app as a Python Function and automatically runs it in public-demo mode. Its rewrites route requests through `/api/index` and `/api/style`. Public-demo mode hides the local account and wishlist, uses a guest/default market, and rejects account-changing POST requests because serverless filesystems are not persistent. To deploy, import this GitHub repository in Vercel and deploy from the `main` branch. Stock and fund lookups still rely on external Yahoo Finance and MFAPI.in availability.

## Files
- stock_model.py: online stock/fund lookup, market-data retrieval, model features, training, and evaluation
- app.py: web pages, charts, local account actions, and request handling
- user_data.py: local SQLite profile and wishlist storage
- style.css: responsive dashboard styling
- test_stock_model.py, test_app.py, and test_user_data.py: focused model, fund, account, and data tests

## Method
The model trains on the older 80% of available feature rows, reports accuracy on the newest 20%, then retrains on all available history before making its next-session estimate. The current intraday price, when available, updates the latest prediction features. The buy/hold/sell bar aggregates the model estimate and a few technical indicator rules; it is not a calibrated probability or investment recommendation.

## Limitations
Market data comes from Yahoo Finance and MFAPI.in and may be delayed or unavailable. The model uses a daily training history with the latest available intraday price; it cannot reliably predict future prices. Backtest accuracy near 50% is expected. This is a learning project, not investment advice.
