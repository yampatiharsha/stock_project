import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

import pandas as pd

import app
from user_data import UserStore


class ComparisonPanelTests(unittest.TestCase):
    def test_comparison_shows_recent_returns_and_relative_performance(self):
        dates = pd.date_range("2024-01-01", periods=300, freq="B")
        histories = {
            "AAA": pd.DataFrame({"Close": range(100, 400)}, index=dates),
            "BBB": pd.DataFrame({"Close": range(400, 100, -1)}, index=dates),
        }
        stock_result = {
            "direction": "UP",
            "probability_up": 0.62,
            "scores": {"Model": 0.57},
            "signal_mix": {"buy": 40, "hold": 40, "sell": 20},
            "indicators": {
                "price": 399,
                "change_pct": 0.01,
                "rsi14": 55,
                "sma20": 390,
                "sma50": 375,
                "sma200": 300,
            },
        }

        with (
            patch(
                "app.search_stock",
                side_effect=lambda query, preferred_market: {
                    "symbol": query,
                    "name": f"Company {query}",
                },
            ),
            patch("app.download_prices", side_effect=lambda symbol: histories[symbol]),
            patch("app.download_intraday", side_effect=ValueError("No intraday quote")),
            patch("app.evaluate", return_value=stock_result),
        ):
            panel = app._comparison_panel("AAA, BBB", "US")

        self.assertIn("Historical returns", panel)
        self.assertIn("1 month:", panel)
        self.assertIn("3 months:", panel)
        self.assertIn("1 year:", panel)
        self.assertIn("<th>Metric</th>", panel)
        self.assertIn("<strong>Company AAA</strong>", panel)
        self.assertIn("<strong>Company BBB</strong>", panel)
        self.assertIn("Highest return: Company AAA (AAA)", panel)
        self.assertIn("Rank #1 of 2", panel)
        self.assertIn("not a forecast or personalized recommendation", panel)

    def test_public_demo_hides_local_account_and_wishlist(self):
        with patch("app.PUBLIC_DEMO", True), patch(
            "app._user_store", side_effect=AssertionError("local storage must stay unused")
        ):
            rendered = app.page("", view="account")

        self.assertIn("disabled in this public demo", rendered)
        self.assertNotIn("href=\"/?view=wishlist\"", rendered)
        self.assertNotIn("href=\"/?view=account\"", rendered)


class AccountHandlerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = UserStore(Path(self.temp_dir.name) / "account.sqlite3")
        self.store_patch = patch("app._USER_STORE", self.store)
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)

        self.server = HTTPServer(("127.0.0.1", 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.host = f"127.0.0.1:{self.server.server_port}"

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def post_form(self, fields, origin=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        body = urlencode(fields)
        connection.request(
            "POST",
            "/",
            body=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": origin or f"http://{self.host}",
            },
        )
        response = connection.getresponse()
        status = response.status
        location = response.getheader("Location")
        response.read()
        connection.close()
        return status, location

    def test_vercel_rewrite_paths_serve_page_and_stylesheet(self):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request("GET", "/api/index?view=compare")
        page_response = connection.getresponse()
        page_body = page_response.read().decode()
        self.assertEqual(page_response.status, 200)
        self.assertIn("Compare stocks", page_body)

        connection.request("GET", "/api/style")
        style_response = connection.getresponse()
        style_body = style_response.read().decode()
        self.assertEqual(style_response.status, 200)
        self.assertIn(".comparison-table", style_body)
        connection.close()

    def test_profile_save_redirects_and_persists(self):
        status, location = self.post_form(
            {
                "action": "save_profile",
                "display_name": "Local User",
                "preferred_market": "India",
            }
        )

        self.assertEqual(status, 303)
        self.assertIn("view=account", location)
        self.assertEqual(self.store.get_account()["profile"]["display_name"], "Local User")

    def test_cross_origin_post_is_rejected(self):
        status, _ = self.post_form(
            {
                "action": "save_profile",
                "display_name": "Attacker",
                "preferred_market": "India",
            },
            origin="https://attacker.example",
        )

        self.assertEqual(status, 403)
        self.assertEqual(
            self.store.get_account()["profile"]["display_name"], "Investor"
        )

    def test_removed_wallet_action_is_rejected_without_changing_saved_data(self):
        status, location = self.post_form(
            {
                "action": "add_virtual_cash",
                "amount": "2500",
            }
        )

        account = self.store.get_account()
        self.assertEqual(status, 303)
        self.assertIn("view=account", location)
        self.assertIn("status=error", location)
        self.assertEqual(account["wallet"]["cash_balance"], 100_000.0)
        self.assertEqual(account["portfolio"], [])

    def test_removed_paper_trade_action_does_not_fetch_or_record_a_trade(self):
        with patch("app.search_stock") as search:
            status, location = self.post_form(
                {
                    "action": "paper_trade",
                    "ticker": "RELIANCE.NS",
                    "quantity": "2",
                    "side": "BUY",
                }
            )

        account = self.store.get_account()
        self.assertEqual(status, 303)
        self.assertIn("view=account", location)
        self.assertIn("status=error", location)
        search.assert_not_called()
        self.assertEqual(account["wallet"]["cash_balance"], 100_000.0)
        self.assertEqual(account["portfolio"], [])

    def test_prediction_add_to_wishlist_redirects_back_to_stock(self):
        stock = {
            "symbol": "RELIANCE.NS",
            "name": "Reliance Industries",
            "exchange": "NSE",
        }
        with patch("app.search_stock", return_value=stock):
            status, location = self.post_form(
                {
                    "action": "add_watchlist",
                    "ticker": "RELIANCE.NS",
                    "return_view": "stocks",
                }
            )

        self.assertEqual(status, 303)
        self.assertIn("view=stocks", location)
        self.assertIn("ticker=RELIANCE.NS", location)
        self.assertEqual(
            self.store.get_account()["watchlist"][0]["symbol"], "RELIANCE.NS"
        )


if __name__ == "__main__":
    unittest.main()
