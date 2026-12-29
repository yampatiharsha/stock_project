import tempfile
import unittest
from pathlib import Path

from user_data import UserStore


class UserStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = UserStore(Path(self.temp_dir.name) / "account.sqlite3")

    def test_paper_buys_and_sells_update_cash_holdings_and_activity(self):
        self.store.record_paper_trade(
            "RELIANCE.NS", "Reliance Industries", "BUY", 10, 100, True
        )
        self.store.record_paper_trade(
            "RELIANCE.NS", "Reliance Industries", "SELL", 4, 120, True
        )

        account = self.store.get_account()
        self.assertEqual(account["wallet"]["cash_balance"], 99_480.0)
        self.assertEqual(len(account["portfolio"]), 1)
        self.assertEqual(account["portfolio"][0]["quantity"], 6)
        self.assertEqual(account["portfolio"][0]["average_cost"], 100)
        self.assertEqual([item["action"] for item in account["activity"]], [
            "PAPER SELL",
            "PAPER BUY",
        ])

    def test_rejected_trade_does_not_change_wallet_or_activity(self):
        with self.assertRaisesRegex(ValueError, "Not enough virtual cash"):
            self.store.record_paper_trade(
                "RELIANCE.NS", "Reliance Industries", "BUY", 2000, 100, True
            )
        with self.assertRaisesRegex(ValueError, "INR-only"):
            self.store.record_paper_trade(
                "AAPL", "Apple Inc.", "BUY", 1, 100, False
            )

        account = self.store.get_account()
        self.assertEqual(account["wallet"]["cash_balance"], 100_000.0)
        self.assertEqual(account["activity"], [])
        self.assertEqual(account["portfolio"], [])

    def test_local_profile_and_watchlist_persist(self):
        self.store.update_profile("Yampa", "US")
        self.store.add_watchlist("AAPL", "Apple Inc.", "NASDAQ")

        account = self.store.get_account()
        self.assertEqual(account["profile"]["display_name"], "Yampa")
        self.assertEqual(account["profile"]["preferred_market"], "US")
        self.assertEqual(account["watchlist"][0]["symbol"], "AAPL")


if __name__ == "__main__":
    unittest.main()
