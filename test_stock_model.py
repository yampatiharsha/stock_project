import random
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

from app import page
from stock_model import (
    _mutual_fund_snapshot,
    evaluate,
    get_mutual_fund_details,
    search_mutual_funds,
    search_stock,
)
from user_data import UserStore


class StockModelTests(unittest.TestCase):
    def test_evaluation_uses_latest_quote_and_balances_signal_mix(self):
        rng = random.Random(42)
        prices = [100.0]
        for _ in range(319):
            prices.append(prices[-1] * (1 + rng.gauss(0.0002, 0.01)))
        data = pd.DataFrame(
            {
                "Close": prices,
                "Volume": [rng.randint(100_000, 1_000_000) for _ in prices],
            },
            index=pd.date_range("2024-01-01", periods=len(prices), freq="B"),
        )
        current_price = prices[-1] * 1.01

        result = evaluate(data, current_price=current_price)

        self.assertAlmostEqual(result["indicators"]["price"], current_price)
        self.assertEqual(sum(result["signal_mix"].values()), 100)
        self.assertAlmostEqual(
            result["probability_up"] + result["probability_down"], 1.0
        )

    def test_fund_lookup_returns_published_nav_fields(self):
        def fake_mfapi(path):
            if path.startswith("/mf/search"):
                return [{"schemeCode": 123, "schemeName": "Example Index Fund"}]
            return {
                "meta": {
                    "scheme_name": "Example Index Fund - Direct Growth",
                    "fund_house": "Example Mutual Fund",
                    "scheme_category": "Index Funds",
                },
                "data": [
                    {
                        "date": datetime.now().strftime("%d-%m-%Y"),
                        "nav": "123.4567",
                    }
                ],
            }

        with patch("stock_model._mfapi_json", side_effect=fake_mfapi):
            results = search_mutual_funds("index fund", limit=1)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "Example Index Fund - Direct Growth")
        self.assertEqual(results[0]["nav"], 123.4567)

    def test_fund_lookup_excludes_stale_nav(self):
        stale_date = (datetime.now().date() - timedelta(days=31)).strftime("%d-%m-%Y")
        scheme = {"schemeCode": 123, "schemeName": "Old Fund"}
        response = {
            "meta": {"scheme_name": "Old Fund", "fund_house": "Example"},
            "data": [{"date": stale_date, "nav": "12.34"}],
        }
        with patch("stock_model._mfapi_json", return_value=response):
            self.assertIsNone(_mutual_fund_snapshot(scheme))

    def test_fund_details_include_sorted_nav_history_and_metadata(self):
        today = datetime.now().date()
        yesterday = today - timedelta(days=1)
        response = {
            "meta": {
                "scheme_name": "Example Index Fund - Direct Growth",
                "fund_house": "Example Mutual Fund",
                "scheme_type": "Open Ended Schemes",
                "scheme_category": "Index Funds",
            },
            "data": [
                {"date": today.strftime("%d-%m-%Y"), "nav": "123.45"},
                {"date": yesterday.strftime("%d-%m-%Y"), "nav": "122.30"},
            ],
        }
        with patch("stock_model._mfapi_json", return_value=response) as provider:
            details = get_mutual_fund_details("123")

        provider.assert_called_once_with("/mf/123")
        self.assertEqual(details["name"], "Example Index Fund - Direct Growth")
        self.assertEqual(details["nav"], 123.45)
        self.assertEqual(details["nav_date"].date(), today)
        self.assertEqual(details["history"].tolist(), [122.3, 123.45])

    def test_fund_details_reject_invalid_scheme_code_without_provider_request(self):
        with patch("stock_model._mfapi_json") as provider:
            with self.assertRaisesRegex(ValueError, "valid mutual-fund scheme code"):
                get_mutual_fund_details("not-a-code")

        provider.assert_not_called()

    def test_fund_search_scheme_name_links_to_internal_details(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        fund = {
            "scheme_code": 123,
            "name": "Example Index Fund",
            "fund_house": "Example Mutual Fund",
            "category": "Index Funds",
            "nav": 123.45,
            "nav_date": datetime.now().strftime("%d-%m-%Y"),
        }
        with patch("app._user_store", return_value=store), patch(
            "app.search_mutual_funds", return_value=[fund]
        ):
            funds_page = page("", fund_query="index fund", view="funds")

        self.assertIn(
            'href="?view=fund&amp;scheme_code=123&amp;funds=index+fund"',
            funds_page,
        )
        self.assertIn("Data source: MFAPI.in", funds_page)
        self.assertNotIn('href="https://api.mfapi.in', funds_page)

    def test_fund_details_page_displays_nav_and_links_back_to_search(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        details = {
            "scheme_code": 123,
            "name": "Example Index Fund",
            "fund_house": "Example Mutual Fund",
            "scheme_type": "Open Ended Schemes",
            "category": "Index Funds",
            "nav": 123.45,
            "nav_date": datetime.now(),
            "nav_age_days": 0,
            "history_count": 3,
            "history": pd.Series(
                [121.0, 122.0, 123.45],
                index=pd.date_range("2026-01-01", periods=3),
            ),
        }
        with patch("app._user_store", return_value=store), patch(
            "app.get_mutual_fund_details", return_value=details
        ):
            detail_page = page(
                "",
                fund_query="index fund",
                view="fund",
                scheme_code="123",
            )

        self.assertIn("Example Index Fund", detail_page)
        self.assertIn("Latest published NAV", detail_page)
        self.assertIn("₹123.4500", detail_page)
        self.assertIn("Published NAV history", detail_page)
        self.assertIn("NAV data source: MFAPI.in", detail_page)
        self.assertNotIn('href="https://api.mfapi.in', detail_page)
        self.assertIn('href="?view=funds&amp;funds=index+fund"', detail_page)

    def test_funds_are_a_separate_sidebar_view(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        with patch("app._user_store", return_value=store):
            stock_page = page("")
            funds_page = page("", view="funds")

        self.assertIn('href="/?view=funds" aria-current="page"', funds_page)
        self.assertIn('href="/" aria-current="page"', stock_page)
        self.assertNotIn("fund-search", stock_page)
        self.assertIn("fund-search", funds_page)

    def test_prediction_includes_add_to_wishlist_button_for_analyzed_symbol(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        stock = {
            "symbol": "RELIANCE.NS",
            "name": "Reliance Industries",
            "exchange": "NSE",
        }
        history = pd.DataFrame(
            {"Close": [100, 101, 102], "Volume": [1000, 1100, 1200]},
            index=pd.date_range("2026-01-01", periods=3),
        )
        result = {
            "scores": {"Model": 0.6},
            "test_days": 10,
            "direction": "UP",
            "probability_up": 0.7,
            "signal_mix": {"buy": 60, "hold": 20, "sell": 20},
            "last_date": "2026-01-03",
            "indicators": {
                "price": 102.0,
                "change_pct": 0.01,
                "rsi14": 55.0,
                "sma20": 100.0,
                "sma50": 99.0,
                "sma200": 95.0,
                "macd": 0.5,
                "low52": 80.0,
                "high52": 110.0,
                "volatility20": 0.2,
                "avg_volume20": 1000.0,
            },
        }
        with patch("app._user_store", return_value=store), patch(
            "app.search_stock", return_value=stock
        ), patch("app.download_prices", return_value=history), patch(
            "app.download_intraday", side_effect=ValueError("unavailable")
        ), patch("app.evaluate", return_value=result):
            rendered = page("Reliance")

        self.assertIn('name="action" value="add_watchlist"', rendered)
        self.assertIn('name="return_view" value="stocks"', rendered)
        self.assertIn('name="ticker" value="RELIANCE.NS"', rendered)
        self.assertIn("Add to Wishlist", rendered)

    def test_comparison_tab_accepts_two_stocks_and_shows_model_metrics(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        stocks = {
            "ALPHA": {"symbol": "ALPHA.NS", "name": "Alpha Ltd", "exchange": "NSE"},
            "BETA": {"symbol": "BETA.NS", "name": "Beta Ltd", "exchange": "NSE"},
        }
        history = pd.DataFrame(
            {"Close": [100, 101, 102], "Volume": [1000, 1100, 1200]},
            index=pd.date_range("2026-01-01", periods=3),
        )

        def fake_intraday(symbol):
            return pd.DataFrame(
                {"Close": [110.0 if symbol == "ALPHA.NS" else 90.0]},
                index=pd.date_range("2026-01-04", periods=1),
            )

        def fake_evaluate(_history, current_price=None):
            is_up = current_price == 110.0
            return {
                "direction": "UP" if is_up else "DOWN",
                "probability_up": 0.72 if is_up else 0.31,
                "signal_mix": {"buy": 60, "hold": 20, "sell": 20},
                "scores": {"Model": 0.61},
                "indicators": {
                    "price": current_price,
                    "change_pct": 0.02 if is_up else -0.02,
                    "rsi14": 54.0,
                },
            }

        with patch("app._user_store", return_value=store), patch(
            "app.search_stock",
            side_effect=lambda query, **_kwargs: stocks[query],
        ), patch("app.download_prices", return_value=history), patch(
            "app.download_intraday", side_effect=fake_intraday
        ), patch("app.evaluate", side_effect=fake_evaluate):
            rendered = page(
                "",
                view="compare",
                compare_query="ALPHA, BETA",
            )

        self.assertIn('href="/?view=compare" aria-current="page"', rendered)
        self.assertIn("Alpha Ltd", rendered)
        self.assertIn("Beta Ltd", rendered)
        self.assertIn("72%", rendered)
        self.assertIn("31%", rendered)
        self.assertIn("Buy / hold / sell", rendered)

    def test_comparison_requires_two_to_four_stocks_before_fetching(self):
        store = Mock()
        store.get_account.return_value = {"profile": {"preferred_market": "India"}}
        with patch("app._user_store", return_value=store), patch(
            "app.search_stock"
        ) as search:
            rendered = page("", view="compare", compare_query="AAPL")

        self.assertIn("Enter between 2 and 4 stocks", rendered)
        search.assert_not_called()

    def test_account_and_wishlist_are_separate_views_without_wallet_or_portfolio(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            store = UserStore(Path(temporary_directory) / "account.sqlite3")
            with patch("app._user_store", return_value=store):
                wishlist_page = page("", view="wishlist")
                account_page = page("", view="account")
                removed_portfolio_page = page("", view="portfolio")

        self.assertIn('href="/?view=wishlist" aria-current="page"', wishlist_page)
        self.assertIn("<h3>Wishlist</h3>", wishlist_page)
        self.assertIn("add it from its analysis page", wishlist_page)
        self.assertNotIn('name="action" value="add_watchlist"', wishlist_page)
        self.assertNotIn("Holdings", wishlist_page)
        self.assertNotIn("Virtual cash balance", wishlist_page)
        self.assertNotIn("Paper trading", wishlist_page)

        self.assertIn('href="/?view=account" aria-current="page"', account_page)
        self.assertIn("Account preferences", account_page)
        self.assertNotIn("<h3>Wishlist</h3>", account_page)
        self.assertNotIn("Holdings", account_page)
        self.assertNotIn("wallet", account_page.lower())
        self.assertNotIn("paper trade", account_page.lower())
        self.assertNotIn("Portfolio", removed_portfolio_page)
        self.assertNotIn("Paper trading", removed_portfolio_page)

    def test_company_name_search_prefers_account_market(self):
        quotes = [
            {
                "quoteType": "EQUITY",
                "symbol": "EXAMPLE",
                "shortname": "Example US",
                "exchange": "NMS",
                "exchDisp": "NASDAQ",
            },
            {
                "quoteType": "EQUITY",
                "symbol": "EXAMPLE.NS",
                "shortname": "Example India",
                "exchange": "NSI",
                "exchDisp": "NSE",
            },
        ]
        with patch("yfinance.Search", return_value=Mock(quotes=quotes)):
            indian = search_stock("Example Company", preferred_market="India")
            us = search_stock("Example Company", preferred_market="US")

        self.assertEqual(indian["symbol"], "EXAMPLE.NS")
        self.assertEqual(us["symbol"], "EXAMPLE")


if __name__ == "__main__":
    unittest.main()
