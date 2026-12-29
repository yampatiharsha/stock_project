"""Factual comparison of stocks/funds, plus a general guide to fund types."""

def metrics(close):
    """Figures for roughly the last one year (252 trading days)."""
    close = close.dropna().tail(253)
    if len(close) < 200:
        raise ValueError("less than about a year of history")
    return {"return": close.iloc[-1] / close.iloc[0] - 1,
            "volatility": close.pct_change().std() * 252 ** 0.5,
            "worst_fall": (close / close.cummax() - 1).min()}


def fund_guide(years, risk):
    if years == "short":
        return ("Liquid or short-duration debt funds",
                "With under 3 years, a market fall may not have time to recover. These usually move less, but can still lose money.")
    if risk == "low":
        return ("Conservative hybrid funds", "Mostly debt with some shares, so smaller swings are typical.")
    if risk == "medium":
        return ("Broad index funds or balanced advantage funds", "Spread across many companies or a mix of assets.")
    return ("Flexi-cap or mid-cap equity funds", "Higher possible growth, with bigger and longer falls.")
