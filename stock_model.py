"""Predict whether a stock closes UP or DOWN on the next trading day."""
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Lock
from time import monotonic
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score

_MFAPI_CACHE = {}
_MFAPI_CACHE_LOCK = Lock()


def search_stock(query, preferred_market="India"):
    """Find a listed company from a ticker or company name using Yahoo Finance."""
    import yfinance as yf

    query = query.strip()
    if not query:
        raise ValueError("Enter a stock ticker or company name.")

    try:
        results = yf.Search(
            query,
            max_results=10,
            news_count=0,
            lists_count=0,
            include_cb=False,
            timeout=15,
        ).quotes
    except Exception as error:
        raise ValueError(
            "Online stock search failed. Check your internet connection and try again."
        ) from error

    equities = [
        item for item in results
        if item.get("quoteType") == "EQUITY" and item.get("symbol")
    ]
    if not equities:
        raise ValueError(
            f'No listed company found for "{query}". Try a ticker such as AAPL or RELIANCE.NS.'
        )

    exact_match = next(
        (item for item in equities if item["symbol"].casefold() == query.casefold()),
        None,
    )
    preferred_exchanges = (
        {"NSE", "BSE", "NSI"} if preferred_market == "India"
        else {"NASDAQ", "NYSE", "NYSE AMERICAN", "NMS", "NYQ", "ASE"}
    )
    market_match = next(
        (
            item for item in equities
            if (item.get("exchDisp") or "").upper() in preferred_exchanges
            or (item.get("exchange") or "").upper() in preferred_exchanges
            or (
                preferred_market == "India"
                and item["symbol"].upper().endswith((".NS", ".BO"))
            )
        ),
        None,
    )
    selected = exact_match or market_match or equities[0]
    return {
        "symbol": selected["symbol"],
        "name": selected.get("longname") or selected.get("shortname") or selected["symbol"],
        "exchange": selected.get("exchDisp") or selected.get("exchange") or "",
    }


def download_prices(ticker):
    import yfinance as yf  # only needed for real data
    try:
        data = yf.Ticker(ticker).history(period="5y", timeout=20)
    except Exception as error:
        raise ValueError(
            f"Could not download online price history for {ticker}. Check your internet and try again."
        ) from error
    if data.empty:
        raise ValueError(f"No recent market history is available online for {ticker}.")
    if "Close" not in data.columns:
        raise ValueError(f"No closing-price data is available for {ticker}.")
    if "Volume" not in data.columns:
        data = data.copy()
        data["Volume"] = 0
    return data


def download_intraday(ticker):
    """Fetch the latest available one-minute bars from Yahoo Finance."""
    import yfinance as yf

    try:
        data = yf.Ticker(ticker).history(
            period="1d", interval="1m", timeout=20
        )
    except Exception as error:
        raise ValueError(
            f"Could not fetch the latest intraday quote for {ticker}."
        ) from error
    if data.empty or "Close" not in data.columns:
        raise ValueError(
            f"No intraday quote is currently available for {ticker}; showing daily data instead."
        )
    return data


def _mfapi_json(path):
    now = monotonic()
    with _MFAPI_CACHE_LOCK:
        cached = _MFAPI_CACHE.get(path)
        if cached and now - cached[0] < 900:
            return cached[1]

    request = Request(
        f"https://api.mfapi.in{path}",
        headers={"User-Agent": "StockDirectionAI/1.0"},
    )
    try:
        with urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise ValueError(
            "Mutual-fund data is temporarily unavailable. Please try again."
        ) from error
    with _MFAPI_CACHE_LOCK:
        if len(_MFAPI_CACHE) >= 256:
            _MFAPI_CACHE.pop(next(iter(_MFAPI_CACHE)))
        _MFAPI_CACHE[path] = (monotonic(), result)
    return result


def _mutual_fund_snapshot(scheme):
    details = _mfapi_json(f"/mf/{int(scheme['schemeCode'])}/latest")
    values = details.get("data") or []
    meta = details.get("meta") or {}
    if not values or not values[0].get("nav"):
        return None
    nav_date = values[0].get("date") or ""
    try:
        published = datetime.strptime(nav_date, "%d-%m-%Y").date()
    except ValueError:
        return None
    age_days = (datetime.now().date() - published).days
    if age_days < 0 or age_days > 30:
        return None
    return {
        "scheme_code": int(scheme["schemeCode"]),
        "name": meta.get("scheme_name") or scheme.get("schemeName", ""),
        "fund_house": meta.get("fund_house") or "",
        "category": meta.get("scheme_category") or "",
        "nav": float(values[0]["nav"]),
        "nav_date": nav_date,
    }


def search_mutual_funds(query, limit=5):
    """Find public Indian mutual-fund schemes and their latest published NAV."""
    query = query.strip()
    if not query:
        raise ValueError("Enter a fund name or category to search.")
    results = _mfapi_json(f"/mf/search?{urlencode({'q': query})}")
    if not isinstance(results, list):
        raise ValueError("The mutual-fund search returned an unexpected response.")

    schemes = []
    seen = set()
    for scheme in results:
        code = scheme.get("schemeCode")
        name = scheme.get("schemeName")
        if code and name and code not in seen:
            seen.add(code)
            schemes.append(scheme)
        if len(schemes) >= limit:
            break
    if not schemes:
        raise ValueError(f'No mutual-fund schemes found for "{query}".')

    with ThreadPoolExecutor(max_workers=min(5, len(schemes))) as pool:
        snapshots = list(pool.map(_mutual_fund_snapshot, schemes))
    available = [item for item in snapshots if item is not None][:limit]
    if not available:
        raise ValueError(
            "No matching schemes have a NAV published within the last 30 days. Try another fund name or category."
        )
    return available


def get_mutual_fund_details(scheme_code):
    """Fetch scheme metadata and published NAV history from MFAPI."""
    try:
        code = int(str(scheme_code).strip())
    except (TypeError, ValueError) as error:
        raise ValueError("A valid mutual-fund scheme code is required.") from error
    if code <= 0 or len(str(code)) > 12:
        raise ValueError("A valid mutual-fund scheme code is required.")

    details = _mfapi_json(f"/mf/{code}")
    if not isinstance(details, dict):
        raise ValueError("The mutual-fund details response was unexpected.")
    meta = details.get("meta")
    values = details.get("data")
    if not isinstance(meta, dict) or not isinstance(values, list):
        raise ValueError("The provider did not return scheme details and NAV history.")

    history = []
    for item in values:
        if not isinstance(item, dict):
            continue
        try:
            nav_date = datetime.strptime(str(item.get("date", "")), "%d-%m-%Y")
            nav = float(item.get("nav"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(nav) and nav > 0:
            history.append((nav_date, nav))
    if not history:
        raise ValueError("No valid published NAV history is available for this scheme.")

    history.sort(key=lambda point: point[0])
    latest_date, latest_nav = history[-1]
    return {
        "scheme_code": code,
        "name": meta.get("scheme_name") or "",
        "fund_house": meta.get("fund_house") or "",
        "scheme_type": meta.get("scheme_type") or "",
        "category": meta.get("scheme_category") or "",
        "nav": latest_nav,
        "nav_date": latest_date,
        "nav_age_days": (datetime.now().date() - latest_date.date()).days,
        "history_count": len(history),
        "history": pd.Series(
            [nav for _, nav in history],
            index=pd.DatetimeIndex([date for date, _ in history]),
            name="NAV",
        ),
    }


def read_csv_prices(path):
    return pd.read_csv(path, parse_dates=["Date"], index_col="Date").sort_index()


def make_features(data):
    """Each row uses only information known at that day's close."""
    close = data["Close"]
    f = pd.DataFrame(index=data.index)
    f["return_1d"] = close.pct_change()
    f["return_5d"] = close.pct_change(5)
    f["vs_avg_10d"] = close / close.rolling(10).mean() - 1
    f["vs_avg_50d"] = close / close.rolling(50).mean() - 1
    f["volatility_10d"] = f["return_1d"].rolling(10).std()
    f["volume_vs_avg"] = data["Volume"] / data["Volume"].rolling(20).mean() - 1
    return f.dropna()


def _market_indicators(data, current_price):
    prices = data.copy()
    if current_price is not None:
        prices.loc[prices.index[-1], "Close"] = float(current_price)

    close = prices["Close"].astype(float)
    daily_returns = close.pct_change()
    change_pct = (
        float(close.iloc[-1] / close.iloc[-2] - 1) if len(close) > 1 else 0.0
    )

    delta = close.diff()
    average_gain = delta.clip(lower=0).rolling(14).mean().iloc[-1]
    average_loss = -delta.clip(upper=0).rolling(14).mean().iloc[-1]
    if pd.isna(average_gain) or pd.isna(average_loss):
        rsi = None
    elif average_loss == 0:
        rsi = 100.0
    else:
        rsi = float(100 - 100 / (1 + average_gain / average_loss))

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    macd_signal = macd_line.ewm(span=9, adjust=False).mean()
    volatility = daily_returns.tail(20).std()

    return {
        "price": float(close.iloc[-1]),
        "change_pct": change_pct,
        "rsi14": rsi,
        "sma20": float(close.tail(20).mean()),
        "sma50": float(close.tail(50).mean()),
        "sma200": float(close.tail(200).mean()) if len(close) >= 200 else None,
        "macd": float(macd_line.iloc[-1]),
        "macd_signal": float(macd_signal.iloc[-1]),
        "volatility20": float(volatility * (252 ** 0.5)) if not pd.isna(volatility) else None,
        "low52": float(close.tail(252).min()),
        "high52": float(close.tail(252).max()),
        "avg_volume20": float(prices["Volume"].tail(20).mean()),
    }


def _signal_mix(probability_up, indicators):
    votes = []
    votes.append(
        "buy" if probability_up >= 0.55 else "sell" if probability_up <= 0.45 else "hold"
    )
    for key in ("sma20", "sma50"):
        price = indicators["price"]
        average = indicators[key]
        votes.append("buy" if price > average else "sell" if price < average else "hold")

    rsi = indicators["rsi14"]
    votes.append("buy" if rsi is not None and rsi < 30 else "sell" if rsi is not None and rsi > 70 else "hold")
    votes.append(
        "buy" if indicators["macd"] > indicators["macd_signal"] else "sell"
    )

    counts = {name: votes.count(name) for name in ("buy", "hold", "sell")}
    percentages = {name: counts[name] * 100 // len(votes) for name in counts}
    remainder = 100 - sum(percentages.values())
    remainders = sorted(
        counts,
        key=lambda name: (counts[name] * 100 / len(votes) - percentages[name], name),
        reverse=True,
    )
    for name in remainders[:remainder]:
        percentages[name] += 1
    return percentages


def evaluate(data, current_price=None):
    features = make_features(data)
    target = (data["Close"].shift(-1) > data["Close"]).astype(int).loc[features.index]

    # The last day has no "tomorrow" yet, so keep it out of training and testing.
    X, y = features.iloc[:-1], target.iloc[:-1]
    if len(X) < 200:
        raise ValueError("Not enough price history (need about 250 days or more).")

    # Split by time: train on the older 80%, test on the newest 20%.
    split = int(len(X) * 0.8)
    X_train, X_test = X.iloc[:split], X.iloc[split:]
    y_train, y_test = y.iloc[:split], y.iloc[split:]

    model = RandomForestClassifier(
        n_estimators=300, max_depth=4, min_samples_leaf=20, random_state=42
    )
    model.fit(X_train, y_train)

    # Two simple guesses the model should beat to be worth anything.
    majority = int(y_train.mean() >= 0.5)
    scores = {
        "Model": accuracy_score(y_test, model.predict(X_test)),
        "Always guess common result": accuracy_score(y_test, [majority] * len(y_test)),
        "Same direction as today": accuracy_score(y_test, (X_test["return_1d"] > 0).astype(int)),
    }

    model.fit(X, y)  # retrain on all known days before predicting
    prediction_features = features.iloc[[-1]]
    if current_price is not None:
        live_prices = data.copy()
        live_prices.loc[live_prices.index[-1], "Close"] = float(current_price)
        prediction_features = make_features(live_prices).iloc[[-1]]
    probabilities = model.predict_proba(prediction_features)[0]
    probability_by_class = dict(zip(model.classes_, probabilities))
    probability_up = float(probability_by_class.get(1, 0.0))
    direction = "UP" if probability_up >= 0.5 else "DOWN"
    indicators = _market_indicators(data, current_price)
    return {
        "scores": scores,
        "test_days": len(y_test),
        "direction": direction,
        "probability_up": probability_up,
        "probability_down": 1 - probability_up,
        "signal_mix": _signal_mix(probability_up, indicators),
        "indicators": indicators,
        "last_date": features.index[-1].date(),
    }


def main():
    try:
        if len(sys.argv) > 2 and sys.argv[1] == "--csv":
            data = read_csv_prices(sys.argv[2])
        else:
            data = download_prices(sys.argv[1] if len(sys.argv) > 1 else "RELIANCE.NS")
        result = evaluate(data)
    except Exception as error:
        sys.exit(f"Error: {error}")
    print(f"Test days: {result['test_days']}")
    for name, score in result["scores"].items():
        print(f"{name}: {score:.1%}")
    print(f"Prediction for the day after {result['last_date']}: {result['direction']}")


if __name__ == "__main__":
    main()
