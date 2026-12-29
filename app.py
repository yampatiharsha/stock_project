"""Small local web dashboard. Run: python app.py  then open http://localhost:8000"""
import html
import os
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from stock_model import (
    download_intraday,
    download_prices,
    evaluate,
    get_mutual_fund_details,
    search_mutual_funds,
    search_stock,
)
from user_data import UserStore

ROOT = Path(__file__).resolve().parent
_USER_STORE = None
PUBLIC_DEMO = os.environ.get("VERCEL") == "1" or os.environ.get(
    "PUBLIC_DEMO", ""
).casefold() == "true"


def _user_store():
    global _USER_STORE
    if _USER_STORE is None:
        _USER_STORE = UserStore()
    return _USER_STORE


def chart(close, title="Daily closing price", unit="sessions"):
    values = close.tail(250).tolist()
    if len(values) < 2:
        return '<div class="chart-empty">Not enough price history to draw a chart.</div>'
    low, high = min(values), max(values)
    spread = (high - low) or 1
    points = " ".join(
        f"{i * 700 / (len(values) - 1):.1f},{210 - (v - low) / spread * 200:.1f}"
        for i, v in enumerate(values))
    return (
        '<div class="chart-wrap">'
        f'<div class="chart-heading"><h3>{html.escape(title)}</h3>'
        f'<span>{len(values)} points</span></div>'
        f'<svg class="chart" viewBox="0 0 700 220" role="img" aria-label="{html.escape(title)}">'
        '<defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="#7c6cf2" stop-opacity=".32"/>'
        '<stop offset="100%" stop-color="#7c6cf2" stop-opacity="0"/></linearGradient></defs>'
        f'<polygon points="0,220 {points} 700,220" fill="url(#area)"/>'
        f'<polyline fill="none" stroke="#6c5ce7" stroke-width="3" stroke-linecap="round" '
        f'stroke-linejoin="round" points="{points}"/></svg>'
        f'<div class="chart-meta"><span>Last {len(values)} {html.escape(unit)}</span>'
        f'<span>Low <strong>{low:.2f}</strong></span><span>High <strong>{high:.2f}</strong></span></div>'
        '</div>'
    )


def _signal_mix_card(mix):
    labels = {"buy": "Buy signal", "hold": "Hold / neutral", "sell": "Sell signal"}
    colors = {"buy": "signal-buy", "hold": "signal-hold", "sell": "signal-sell"}
    rows = "".join(
        '<div class="signal-row">'
        f'<span>{labels[key]}</span>'
        f'<div class="signal-track" role="img" aria-label="{labels[key]} {mix[key]} percent">'
        f'<span class="signal-fill {colors[key]}" style="width:{mix[key]}%"></span></div>'
        f'<strong>{mix[key]}%</strong></div>'
        for key in ("buy", "hold", "sell")
    )
    return (
        '<section class="card signal-card"><p class="card-label">Technical signal mix</p>'
        '<h3>Buy / hold / sell signals</h3>'
        '<p class="signal-caption">A non-personalized mix from the model and technical indicators. '
        'These are not instructions to trade.</p>'
        f'<div class="signal-bars">{rows}</div></section>'
    )


def _metrics_card(indicators):
    def metric(name, value):
        return f'<div class="metric-row"><dt>{name}</dt><dd>{value}</dd></div>'

    rsi = indicators["rsi14"]
    rsi_text = f"{rsi:.1f}" if rsi is not None else "Not available"
    sma200 = indicators["sma200"]
    sma200_text = f"{sma200:,.2f}" if sma200 is not None else "Not enough history"
    rows = "".join((
        metric("RSI · 14 sessions", rsi_text),
        metric("20-session average", f"{indicators['sma20']:,.2f}"),
        metric("50-session average", f"{indicators['sma50']:,.2f}"),
        metric("200-session average", sma200_text),
        metric("MACD", f"{indicators['macd']:,.3f}"),
        metric("52-week range", f"{indicators['low52']:,.2f} – {indicators['high52']:,.2f}"),
        metric("20-day annualized volatility", f"{indicators['volatility20']:.1%}" if indicators["volatility20"] is not None else "Not available"),
        metric("Average daily volume · 20 sessions", f"{indicators['avg_volume20']:,.0f}"),
    ))
    return (
        '<section class="card metrics-card"><p class="card-label">Stock details</p>'
        '<h3>Price and technical indicators</h3>'
        f'<dl class="metrics-list">{rows}</dl></section>'
    )


def _fund_panel(query, ticker):
    results_html = ""
    if query:
        try:
            funds = search_mutual_funds(query)
            cards = "".join(
                '<article class="fund-card">'
                f'<h4><a class="fund-detail-link" href="?{html.escape(urlencode({"view": "fund", "scheme_code": fund["scheme_code"], "funds": query}), quote=True)}">'
                f'{html.escape(fund["name"])}</a></h4>'
                f'<p>{html.escape(fund["fund_house"])}</p>'
                f'<p class="fund-category">{html.escape(fund["category"])}</p>'
                f'<div class="fund-nav"><span>Latest published NAV</span>'
                f'<strong>₹{fund["nav"]:,.4f}</strong></div>'
                f'<p class="fund-date">NAV date: {html.escape(fund["nav_date"])}</p>'
                '<p class="fund-source">Data source: MFAPI.in</p>'
                '</article>'
                for fund in funds
            )
            results_html = f'<div class="fund-grid">{cards}</div>'
        except Exception as error:
            results_html = (
                '<div class="fund-error"><strong>Fund search unavailable</strong>'
                f'<p>{html.escape(str(error))}</p></div>'
            )
    return (
        '<section class="card funds-card"><div class="funds-intro">'
        '<div><p class="card-label">Explore mutual funds</p>'
        '<h3>Find schemes to research</h3>'
        '<p>Search by category or fund name. Results show published NAV data and are not personalized recommendations.</p></div>'
        '</div>'
        '<form class="fund-search" method="get">'
        '<input type="hidden" name="view" value="funds">'
        f'<input type="hidden" name="ticker" value="{html.escape(ticker, quote=True)}">'
        f'<input name="funds" value="{html.escape(query, quote=True)}" '
        'placeholder="Try Nifty 50 index, flexi cap, or debt" required>'
        '<button type="submit">Search funds</button></form>'
        f'{results_html}'
        '<p class="fund-disclaimer">Mutual funds can lose value. Review the scheme information, costs, risks, and your own circumstances before making decisions.</p>'
        '</section>'
    )


def _fund_detail_panel(scheme_code, search_query=""):
    back_url = "?" + urlencode(
        {"view": "funds", **({"funds": search_query} if search_query else {})}
    )
    try:
        fund = get_mutual_fund_details(scheme_code)
    except ValueError as error:
        return (
            '<a class="back-link" href="'
            + html.escape(back_url, quote=True)
            + '">← Back to fund search</a>'
            + '<section class="error-state"><div class="error-icon">!</div>'
            + '<div><h2>Could not load this scheme</h2>'
            + f'<p>{html.escape(str(error))}</p></div></section>'
        )

    nav_date = fund["nav_date"].strftime("%d %b %Y")
    freshness_note = (
        f'<p class="quote-warning">The latest published NAV is {fund["nav_age_days"]} days old.</p>'
        if fund["nav_age_days"] > 30
        else ""
    )
    category = html.escape(fund["category"] or "Not specified")
    scheme_type = html.escape(fund["scheme_type"] or "Not specified")
    fund_house = html.escape(fund["fund_house"] or "Not specified")
    return (
        f'<a class="back-link" href="{html.escape(back_url, quote=True)}">← Back to fund search</a>'
        '<section class="fund-detail-header">'
        f'<p class="eyebrow">{html.escape(scheme_type)}</p>'
        f'<h2>{html.escape(fund["name"] or "Mutual fund scheme")}</h2>'
        f'<p>{fund_house} · Scheme code {fund["scheme_code"]}</p></section>'
        f'{freshness_note}'
        '<div class="fund-detail-grid">'
        '<section class="card fund-detail-stat"><p class="card-label">Latest published NAV</p>'
        f'<h3>₹{fund["nav"]:,.4f}</h3><p>As of {nav_date}</p></section>'
        '<section class="card fund-detail-stat"><p class="card-label">Scheme category</p>'
        f'<h3>{category}</h3><p>{scheme_type}</p></section>'
        '<section class="card fund-detail-stat"><p class="card-label">NAV records</p>'
        f'<h3>{fund["history_count"]:,}</h3><p>Published observations</p></section>'
        '</div>'
        + chart(fund["history"], "Published NAV history · latest 250 observations", "NAV observations")
        + '<p class="data-note">NAV history is provider-published and may be delayed. Past NAV movement does not predict future returns.</p>'
        + '<p class="fund-source">NAV data source: MFAPI.in</p>'
    )


def _account_quotes(watchlist):
    assets = {}
    for asset in watchlist:
        assets[asset["symbol"]] = asset
    if not assets:
        return {}

    def fetch_quote(asset):
        symbol = asset["symbol"]
        try:
            data = download_intraday(symbol)
            return {
                "price": float(data["Close"].iloc[-1]),
                "time": str(data.index[-1]),
                "source": "Intraday",
            }
        except ValueError as intraday_error:
            try:
                data = download_prices(symbol)
            except ValueError as daily_error:
                return {"error": f"{intraday_error} {daily_error}"}
            return {
                "price": float(data["Close"].iloc[-1]),
                "time": f"Daily close · {data.index[-1].date()}",
                "source": "Daily close",
            }

    with ThreadPoolExecutor(max_workers=min(4, len(assets))) as pool:
        results = list(pool.map(fetch_quote, assets.values()))
    return dict(zip(assets, results))


def _comparison_panel(query, preferred_market):
    form = (
        '<form class="card comparison-form" method="get">'
        '<input type="hidden" name="view" value="compare">'
        '<label for="compare-tickers">Company names or tickers</label>'
        f'<input id="compare-tickers" name="tickers" value="{html.escape(query, quote=True)}" '
        'placeholder="e.g. AAPL, MSFT" required>'
        '<button type="submit">Compare stocks</button>'
        '<p>Enter 2–4 stocks separated by commas. Prices remain in each market’s currency.</p>'
        '</form>'
    )
    if not query:
        return (
            form
            + '<div class="card comparison-empty"><h3>Compare stock predictions</h3>'
            + '<p>Compare recent price trends, technical indicators, model estimates, signal mix, and backtest accuracy side by side.</p></div>'
        )

    queries = [item.strip() for item in query.split(",") if item.strip()]
    if len(queries) < 2 or len(queries) > 4:
        return (
            form
            + '<div class="account-notice error">Enter between 2 and 4 stocks to compare.</div>'
        )
    if len({item.casefold() for item in queries}) != len(queries):
        return form + '<div class="account-notice error">Enter each stock only once.</div>'

    def analyze_stock(stock_query):
        stock = search_stock(
            stock_query,
            preferred_market=preferred_market,
        )
        history = download_prices(stock["symbol"])
        try:
            intraday = download_intraday(stock["symbol"])
            current_price = float(intraday["Close"].iloc[-1])
            quote_time = str(intraday.index[-1])
        except ValueError:
            current_price = None
            quote_time = f'Daily close · {history.index[-1].date()}'
        trend_prices = history["Close"].astype(float).copy()
        if current_price is not None:
            trend_prices.iloc[-1] = current_price
        performance = {}
        for label, sessions in (("1 month", 21), ("3 months", 63), ("1 year", 252)):
            performance[label] = (
                float(trend_prices.iloc[-1] / trend_prices.iloc[-sessions - 1] - 1)
                if len(trend_prices) > sessions
                else None
            )
        return {
            "stock": stock,
            "result": evaluate(history, current_price=current_price),
            "quote_time": quote_time,
            "performance": performance,
        }

    comparisons = []
    with ThreadPoolExecutor(max_workers=min(2, len(queries))) as pool:
        futures = [pool.submit(analyze_stock, item) for item in queries]
        for stock_query, future in zip(queries, futures):
            try:
                comparisons.append(future.result())
            except ValueError as error:
                comparisons.append({"query": stock_query, "error": str(error)})

    ranked_performance = sorted(
        (
            comparison
            for comparison in comparisons
            if "error" not in comparison and comparison["performance"]["3 months"] is not None
        ),
        key=lambda comparison: comparison["performance"]["3 months"],
        reverse=True,
    )
    for rank, comparison in enumerate(ranked_performance, start=1):
        comparison["three_month_rank"] = rank

    if len(ranked_performance) >= 2:
        leader = ranked_performance[0]
        leader_stock = leader["stock"]
        comparison_summary = (
            '<section class="card comparison-summary">'
            '<p class="card-label">Relative performance · past 3 months</p>'
            f'<h3>Highest return: {html.escape(leader_stock["name"])} '
            f'({html.escape(leader_stock["symbol"])})</h3>'
            f'<p>{leader["performance"]["3 months"]:+.2%} over approximately 63 trading sessions. '
            'This is historical performance, not a forecast or personalized recommendation.</p>'
            '</section>'
        )
    else:
        comparison_summary = (
            '<section class="card comparison-summary">'
            '<p class="card-label">Relative performance</p>'
            '<p>At least two stocks need sufficient history for a 3-month performance comparison.</p>'
            '</section>'
        )

    comparison_columns = []
    for comparison in comparisons:
        if "error" in comparison:
            comparison_columns.append({
                "name": comparison["query"],
                "symbol": "Error",
                "quote_time": "",
                "error": comparison["error"],
            })
            continue
        stock = comparison["stock"]
        result = comparison["result"]
        indicators = result["indicators"]
        signal_mix = result["signal_mix"]
        direction_class = "direction-up" if result["direction"] == "UP" else "direction-down"
        change_class = "positive" if indicators["change_pct"] >= 0 else "negative"
        rsi = indicators["rsi14"]
        rsi_text = f"{rsi:.1f}" if rsi is not None else "—"
        performance = {}
        for label in ("1 month", "3 months", "1 year"):
            change = comparison["performance"][label]
            if change is None:
                performance[label] = "—"
                continue
            performance_class = "positive" if change >= 0 else "negative"
            rank_note = (
                f'<small>Rank #{comparison["three_month_rank"]} of {len(ranked_performance)}</small>'
                if label == "3 months" and "three_month_rank" in comparison
                else ""
            )
            performance[label] = f'<span class="{performance_class}">{label}: {change:+.1%}</span>{rank_note}'
        average_positions = []
        for label, key in (("20d", "sma20"), ("50d", "sma50"), ("200d", "sma200")):
            average = indicators.get(key)
            if average is None:
                continue
            above = indicators["price"] >= average
            position_class = "positive" if above else "negative"
            position = "above" if above else "below"
            average_positions.append(
                f'<span class="{position_class}">{position} {label}</span>'
            )
        if comparison["performance"]["1 month"] is not None and comparison["performance"]["3 months"] is not None:
            one_month = comparison["performance"]["1 month"]
            three_months = comparison["performance"]["3 months"]
            if one_month > 0 and three_months > 0:
                trend_label = "Positive momentum"
            elif one_month < 0 and three_months < 0:
                trend_label = "Negative momentum"
            else:
                trend_label = "Mixed momentum"
        else:
            trend_label = "Limited history"
        comparison_columns.append({
            "name": stock["name"],
            "symbol": stock["symbol"],
            "quote_time": comparison["quote_time"],
            "latest_price": f'{indicators["price"]:,.2f}',
            "daily_change": f'<span class="{change_class}">{indicators["change_pct"]:+.2%}</span>',
            "performance": performance,
            "trend": f'<strong>{trend_label}</strong><small>{" · ".join(average_positions)}</small>',
            "direction": f'<strong class="{direction_class}">{result["direction"]}</strong>',
            "model_up": f'{result["probability_up"]:.0%}',
            "signals": f'{signal_mix["buy"]}% / {signal_mix["hold"]}% / {signal_mix["sell"]}%',
            "accuracy": f'{result["scores"]["Model"]:.1%}',
            "rsi": rsi_text,
        })

    headers = "".join(
        '<th>'
        f'<strong>{html.escape(column["name"])}</strong>'
        f'<small>{html.escape(column["symbol"])}'
        + (f' · {html.escape(column["quote_time"])}' if column.get("quote_time") else "")
        + '</small></th>'
        for column in comparison_columns
    )

    def metric_row(label, value_key, cell_class=""):
        cells = []
        for column in comparison_columns:
            if "error" in column:
                cells.append(f'<td class="comparison-error">{html.escape(column["error"])}</td>')
            elif value_key == "performance":
                values = "".join(
                    f'<span>{value}</span>' if isinstance(value, str) and value == "—"
                    else f'<span>{value}</span>'
                    for value in column["performance"].values()
                )
                cells.append(f'<td class="performance-cell">{values}</td>')
            else:
                cells.append(f'<td class="{cell_class}">{column[value_key]}</td>')
        return f'<tr><th scope="row">{label}</th>{"".join(cells)}</tr>'

    rows = [
        metric_row("Latest price", "latest_price"),
        metric_row("Daily change", "daily_change"),
        '<tr><th scope="row">Historical returns</th>' + "".join(
            (
                f'<td class="comparison-error">{html.escape(column["error"])}</td>'
                if "error" in column
                else '<td class="performance-cell">'
                + "".join(
                    f'{column["performance"].get(label, "—")}'
                    for label in ("1 month", "3 months", "1 year")
                )
                + '</td>'
            )
            for column in comparison_columns
        ) + '</tr>',
        metric_row("Trend / moving averages", "trend"),
        metric_row("Direction", "direction"),
        metric_row("Model UP", "model_up"),
        metric_row("Buy / hold / sell", "signals"),
        metric_row("Backtest accuracy", "accuracy"),
        metric_row("RSI", "rsi"),
    ]

    if any("error" in column for column in comparison_columns):
        error_cells = "".join(
            f'<td class="comparison-error">{html.escape(column["error"])}</td>'
            if "error" in column else "<td>—</td>"
            for column in comparison_columns
        )
        rows.insert(0, f'<tr><th scope="row">Data status</th>{error_cells}</tr>')

    return (
        form
        + comparison_summary
        + '<section class="card comparison-card"><div class="table-scroll">'
        + '<table class="comparison-table"><thead><tr>'
        + '<th>Metric</th>'
        + headers
        + f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div></section>'
        + '<p class="data-note">Returns use approximately 21, 63, and 252 trading sessions where history is available. Model direction, technical signals, and historical returns are separate indicators—not a personalized recommendation. Quotes may be delayed; mixed-market prices are not currency-converted.</p>'
    )


def _account_page(account, view="account", message="", message_type="success"):
    profile = account["profile"]
    quotes = _account_quotes(
        account["watchlist"] if view == "wishlist" else []
    )
    notice = (
        f'<div class="account-notice {message_type}">{html.escape(message)}</div>'
        if message else ""
    )
    watch_rows = []
    for item in (account["watchlist"] if view == "wishlist" else []):
        quote = quotes.get(item["symbol"], {})
        current_price = f'₹{quote["price"]:,.2f}' if "price" in quote else "Unavailable"
        detail = html.escape(quote.get("time", quote.get("error", item["exchange"])))
        watch_rows.append(
            '<tr>'
            f'<td><strong>{html.escape(item["name"])}</strong><small>{html.escape(item["symbol"])}</small></td>'
            f'<td>{current_price}<small>{detail}</small></td>'
            '<td><form method="post" class="inline-form">'
            '<input type="hidden" name="action" value="remove_watchlist">'
            '<input type="hidden" name="return_view" value="wishlist">'
            f'<input type="hidden" name="symbol" value="{html.escape(item["symbol"], quote=True)}">'
            '<button class="text-button" type="submit">Remove</button></form></td></tr>'
        )
    if view == "wishlist" and not watch_rows:
        watch_rows.append('<tr><td colspan="3" class="table-empty">Your wishlist is empty. Search for a stock and add it from its analysis page.</td></tr>')

    preferred_market = profile["preferred_market"]
    market_options = "".join(
        f'<option value="{market}" {"selected" if market == preferred_market else ""}>{market}</option>'
        for market in ("India", "US")
    )
    display_name = html.escape(profile["display_name"])
    welcome = (
        '<section class="account-welcome">'
        f'<div><p class="eyebrow">Local account</p><h2>Welcome, {display_name}</h2>'
        '<p>Your profile stays on this computer.</p></div></section>'
    )
    if view == "wishlist":
        return (
            welcome + notice
            + '<section class="card account-table-card"><div class="section-title"><div>'
            + '<p class="card-label">Saved stocks</p><h3>Wishlist</h3></div></div>'
            + '<div class="table-scroll"><table><thead><tr><th>Company</th><th>Latest quote</th><th></th></tr></thead>'
            + f'<tbody>{"".join(watch_rows)}</tbody></table></div></section>'
            + '<p class="data-note">Quotes refresh when this page loads and may be delayed by the data provider.</p>'
        )
    if view == "account":
        return (
            welcome + notice + '<section class="card profile-card"><p class="card-label">Account preferences</p>'
            + '<h3>Local profile</h3><form method="post" class="stack-form">'
            + '<input type="hidden" name="action" value="save_profile">'
            + '<input type="hidden" name="return_view" value="account">'
            + '<label for="display-name">Display name</label>'
            + f'<input id="display-name" name="display_name" maxlength="40" value="{html.escape(profile["display_name"], quote=True)}" required>'
            + '<label for="preferred-market">Preferred market</label>'
            + f'<select id="preferred-market" name="preferred_market">{market_options}</select>'
            + '<button type="submit">Save preferences</button></form>'
            + '<p class="privacy-note">This local profile has no sign-in and is intended for a single user on this computer.</p></section>'
        )
    return welcome + notice


def page(
    ticker,
    fund_query="",
    view="stocks",
    message="",
    message_type="success",
    compare_query="",
    scheme_code="",
):
    if view not in ("stocks", "funds", "fund", "wishlist", "account", "compare"):
        view = "stocks"
    if PUBLIC_DEMO and view in ("wishlist", "account"):
        view = "stocks"
        message = "Account and wishlist are disabled in this public demo."
        message_type = "error"
    profile = (
        {"preferred_market": "India", "display_name": "Guest"}
        if PUBLIC_DEMO
        else _user_store().get_account()["profile"]
    )
    wishlist_form = "" if PUBLIC_DEMO else (
        '<form class="wishlist-add-form" method="post">'
        '<input type="hidden" name="action" value="add_watchlist">'
        '<input type="hidden" name="return_view" value="stocks">'
        '<input type="hidden" name="ticker" value="{ticker_value}">'
        '<button type="submit">Add to Wishlist ☆</button></form>'
    )
    if view == "fund":
        body = _fund_detail_panel(scheme_code, fund_query)
        hero = """
        <section class="hero page-hero">
          <p class="eyebrow">Mutual fund details</p>
          <h2>Scheme information and published NAV history.</h2>
          <p>Provider data is for research purposes only and is not an investment recommendation.</p>
        </section>
        """
    elif view == "compare":
        body = _comparison_panel(compare_query, profile["preferred_market"])
        hero = """
        <section class="hero page-hero">
          <p class="eyebrow">Stock comparison</p>
          <h2>Compare predictions and market signals.</h2>
          <p>Review the same model metrics across 2–4 stocks. Market data may be delayed; this is not investment advice.</p>
        </section>
        """
    elif view == "funds":
        body = _fund_panel(fund_query, "")
        hero = """
        <section class="hero page-hero">
          <p class="eyebrow">Mutual fund research</p>
          <h2>Explore schemes and published NAVs.</h2>
          <p>Search Indian mutual-fund names or categories. Compare basic public data; results are not personalized recommendations.</p>
        </section>
        """
    elif view in ("wishlist", "account"):
        body = _account_page(
            _user_store().get_account(),
            view=view,
            message=message,
            message_type=message_type,
        )
        page_details = {
            "wishlist": ("Wishlist", "Keep an eye on saved stocks and their latest available quotes."),
            "account": ("Account", "Manage your local profile and preferred market."),
        }
        title, description = page_details[view]
        hero = f"""
        <section class="hero page-hero">
          <p class="eyebrow">Personal workspace</p>
          <h2>{title}</h2>
          <p>{description} This app provides market research and predictions only.</p>
        </section>
        """
    else:
        body = """
        <section class="empty-state">
          <div class="empty-icon" aria-hidden="true">↗</div>
          <div><h2>Start with a company</h2><p>Enter a ticker or company name to load online market data and the latest available intraday snapshot.</p></div>
        </section>
        """
        if ticker:
            try:
                stock = search_stock(
                    ticker,
                    preferred_market=profile["preferred_market"],
                )
                data = download_prices(stock["symbol"])
                intraday_error = ""
                try:
                    intraday = download_intraday(stock["symbol"])
                    current_price = float(intraday["Close"].iloc[-1])
                    quote_time = str(intraday.index[-1])
                except ValueError as error:
                    intraday = None
                    current_price = None
                    quote_time = f"Daily close · {data.index[-1].date()}"
                    intraday_error = str(error)
                r = evaluate(data, current_price=current_price)
                rows = "".join(
                    '<tr>'
                    f'<td><span class="method-dot"></span>{html.escape(n)}</td>'
                    f'<td><strong>{s:.1%}</strong></td>'
                    '</tr>'
                    for n, s in r["scores"].items()
                )
                direction_class = "direction-up" if r["direction"] == "UP" else "direction-down"
                price_class = "positive" if r["indicators"]["change_pct"] >= 0 else "negative"
                refresh_url = "?" + urlencode({"ticker": stock["symbol"]})
                intraday_notice = (
                    f'<p class="quote-warning">{html.escape(intraday_error)}</p>'
                    if intraday_error else ""
                )
                intraday_chart = (
                    chart(intraday["Close"], "Intraday price · 1-minute bars", "bars")
                    if intraday is not None else ""
                )
                body = (
                    '<section class="result-header">'
                    f'<div><p class="eyebrow">Live market analysis</p>'
                    f'<h2>{html.escape(stock["name"])}</h2>'
                    f'<p class="stock-symbol">{html.escape(stock["symbol"])}'
                    f'{(" · " + html.escape(stock["exchange"])) if stock["exchange"] else ""}</p></div>'
                    f'<div class="direction {direction_class}"><span>{r["direction"]}</span><small>Next session</small></div>'
                    '<span class="badge badge-live">Yahoo Finance</span>'
                    f'<a class="refresh-button" href="{html.escape(refresh_url, quote=True)}">Refresh data ↻</a>'
                    + wishlist_form.format(
                        ticker_value=html.escape(stock["symbol"], quote=True)
                    )
                    + '</section>'
                    f'<section class="quote-strip"><div><span>Latest available price</span>'
                    f'<strong>{r["indicators"]["price"]:,.2f}</strong>'
                    f'<small class="{price_class}">{r["indicators"]["change_pct"]:+.2%} today</small></div>'
                    f'<div><span>Quote timestamp</span><strong class="quote-time">{html.escape(quote_time)}</strong>'
                    '<small>Provider data may be delayed</small></div>'
                    f'<div><span>Model UP estimate</span><strong>{r["probability_up"]:.0%}</strong>'
                    '<small>Next trading session</small></div></section>'
                    f'{intraday_notice}'
                    f'{intraday_chart}'
                    f'{chart(data["Close"], "Daily closing price · recent 250 sessions")}'
                    '<div class="insights-grid">'
                    '<section class="card"><p class="card-label">Backtest accuracy</p>'
                    f'<h3>{r["scores"]["Model"]:.1%}</h3>'
                    f'<p>Tested on {r["test_days"]} unseen days</p></section>'
                    '<section class="card"><p class="card-label">Last completed daily bar</p>'
                    f'<h3>{float(data["Close"].iloc[-1]):,.2f}</h3>'
                    f'<p>{r["last_date"]}</p></section>'
                    '</div>'
                    '<div class="analysis-grid">'
                    f'{_signal_mix_card(r["signal_mix"])}'
                    f'{_metrics_card(r["indicators"])}'
                    '</div>'
                    '<section class="card score-card"><div class="card-heading"><div>'
                    '<p class="card-label">Model validation</p><h3>Backtest vs. simple baselines</h3></div></div>'
                    f'<table><tbody>{rows}</tbody></table></section>'
                    '<p class="data-note">The model uses the latest available intraday price when supplied by the data provider. '
                    'This is a non-personalized machine-learning estimate, not a guarantee or investment advice.</p>'
                )
            except Exception as error:
                body = (
                    '<section class="error-state">'
                    '<div class="error-icon">!</div>'
                    '<div><h2>Could not analyse this ticker</h2>'
                    f'<p>{html.escape(str(error))}</p></div></section>'
                )
        if message:
            body = (
                f'<div class="account-notice {message_type}">{html.escape(message)}</div>'
                + body
            )
        ticker_placeholder = (
            "RELIANCE.NS or HDFCBANK.NS"
            if profile["preferred_market"] == "India"
            else "AAPL or MSFT"
        )
        hero = f"""
        <section class="hero">
          <p class="eyebrow">AI-powered stock analysis</p>
          <h2>Look up a company. Get a data-backed signal.</h2>
          <form class="search" method="get">
            <label for="ticker">Company name or ticker</label>
            <div class="search-row">
              <input id="ticker" name="ticker" value="{html.escape(ticker, quote=True)}" placeholder="e.g. {ticker_placeholder}" autocomplete="off" required>
              <button type="submit"><span>Search &amp; analyse</span><b aria-hidden="true">→</b></button>
            </div>
            <p class="search-hint">Looks up the company, downloads daily history, and checks the latest available intraday price.</p>
          </form>
        </section>
        """
    stock_active = "active" if view == "stocks" else ""
    stock_current = 'aria-current="page"' if view == "stocks" else ""
    funds_active = "active" if view in ("funds", "fund") else ""
    funds_current = 'aria-current="page"' if view in ("funds", "fund") else ""
    wishlist_active = "active" if view == "wishlist" else ""
    wishlist_current = 'aria-current="page"' if view == "wishlist" else ""
    compare_active = "active" if view == "compare" else ""
    compare_current = 'aria-current="page"' if view == "compare" else ""
    account_active = "active" if view == "account" else ""
    account_current = 'aria-current="page"' if view == "account" else ""
    wishlist_nav = "" if PUBLIC_DEMO else f"""
          <a class="side-link {wishlist_active}" href="/?view=wishlist" {wishlist_current}>
            <span class="nav-icon" aria-hidden="true">☆</span><span>Wishlist</span>
          </a>
    """
    account_nav = "" if PUBLIC_DEMO else f"""
          <a class="side-link {account_active}" href="/?view=account" {account_current}>
            <span class="nav-icon" aria-hidden="true">◎</span><span>Account</span>
          </a>
    """
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#111827">
  <title>Stock Direction AI</title>
  <link rel="stylesheet" href="/style.css">
</head>
<body>
  <main class="shell">
    <header class="topbar">
      <div class="brand"><span class="brand-mark">S</span><div><h1>Stock Direction AI</h1><p>Online market-data analysis</p></div></div>
      <span class="live-status"><span></span> Online data</span>
    </header>
    <div class="app-layout">
      <aside class="sidebar">
        <p class="sidebar-label">Workspace</p>
        <nav class="side-nav" aria-label="Main navigation">
          <a class="side-link {stock_active}" href="/" {stock_current}>
            <span class="nav-icon" aria-hidden="true">↗</span><span>Stock analysis</span>
          </a>
          <a class="side-link {funds_active}" href="/?view=funds" {funds_current}>
            <span class="nav-icon" aria-hidden="true">◫</span><span>Mutual funds</span>
          </a>
          {wishlist_nav}
          <a class="side-link {compare_active}" href="/?view=compare" {compare_current}>
            <span class="nav-icon" aria-hidden="true">⇄</span><span>Compare stocks</span>
          </a>
          {account_nav}
        </nav>
        <div class="sidebar-note"><strong>Research, not advice</strong><p>Market signals and fund data are informational. Always verify provider data and risks.</p></div>
      </aside>
      <section class="workspace-main">
        {hero}
        <div class="content">{body}</div>
      </section>
    </div>
    <footer><p>Market forecasts are estimates, not guarantees or investment advice.</p></footer>
  </main>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/style.css", "/api/style"):
            try:
                content = (ROOT / "style.css").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/css; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(content)
            except FileNotFoundError:
                self.send_error(404)
            return
        if path not in ("/", "/index.html", "/api/index"):
            self.send_error(404)
            return
        query = parse_qs(urlparse(self.path).query)
        ticker = query.get("ticker", [""])[0].strip()
        fund_query = query.get("funds", [""])[0].strip()
        view = query.get("view", ["stocks"])[0].strip()
        compare_query = query.get("tickers", [""])[0].strip()
        scheme_code = query.get("scheme_code", [""])[0].strip()
        message = query.get("message", [""])[0]
        message_type = query.get("status", ["success"])[0]
        if message_type not in ("success", "error"):
            message_type = "success"
        content = page(
            ticker,
            fund_query,
            view,
            message,
            message_type,
            compare_query,
            scheme_code,
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/", "/api/index"):
            self.send_error(404)
            return
        if PUBLIC_DEMO:
            self.send_error(403, "Account changes are disabled in this public demo")
            return
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if not origin or urlparse(origin).netloc.casefold() != host.casefold():
            self.send_error(403, "Cross-origin form submission rejected")
            return
        if not self.headers.get("Content-Type", "").startswith(
            "application/x-www-form-urlencoded"
        ):
            self.send_error(415, "Expected URL-encoded form data")
            return
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400, "Invalid form length")
            return
        if content_length <= 0 or content_length > 16384:
            self.send_error(413, "Form submission is too large or empty")
            return

        payload = parse_qs(
            self.rfile.read(content_length).decode("utf-8"),
            keep_blank_values=True,
        )
        field = lambda name, default="": payload.get(name, [default])[0].strip()
        store = _user_store()
        message_type = "success"
        action_destinations = {
            "save_profile": "account",
            "add_watchlist": "wishlist",
            "remove_watchlist": "wishlist",
        }
        action = field("action")
        return_view = action_destinations.get(action, "account")
        return_ticker = ""
        if action == "add_watchlist" and field("return_view") == "stocks":
            return_view = "stocks"
            return_ticker = field("ticker")
        try:
            preferred_market = store.get_account()["profile"]["preferred_market"]
            if action == "save_profile":
                store.update_profile(
                    field("display_name"),
                    field("preferred_market"),
                )
                message = "Account preferences saved."
            elif action == "add_watchlist":
                stock = search_stock(
                    field("ticker"),
                    preferred_market=preferred_market,
                )
                store.add_watchlist(
                    stock["symbol"], stock["name"], stock["exchange"]
                )
                message = f'{stock["symbol"]} added to your wishlist.'
                if return_view == "stocks":
                    return_ticker = stock["symbol"]
            elif action == "remove_watchlist":
                store.remove_watchlist(field("symbol"))
                message = "Stock removed from your wishlist."
            else:
                raise ValueError("Unknown account action.")
        except Exception as error:
            message = str(error)
            message_type = "error"

        redirect_params = {
            "view": return_view,
            "message": message,
            "status": message_type,
        }
        if return_view == "stocks":
            redirect_params["ticker"] = return_ticker
        location = "/?" + urlencode(redirect_params)
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


if __name__ == "__main__":
    print("Open http://localhost:8000  (press Ctrl+C to stop)")
    HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
