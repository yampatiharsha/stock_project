"""Local account and saved-stock persistence; existing paper data is preserved."""
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


STARTING_PAPER_CASH = 100_000.0
MAX_WATCHLIST_ITEMS = 10


def default_database_path():
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / ".local" / "share"
    return base / "StockDirectionAI" / "user_data.sqlite3"


class UserStore:
    def __init__(self, database_path=None):
        self.database_path = Path(database_path or default_database_path())
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self):
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    display_name TEXT NOT NULL DEFAULT 'Investor',
                    preferred_market TEXT NOT NULL DEFAULT 'India'
                );
                CREATE TABLE IF NOT EXISTS wallet (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    cash_balance REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS watchlist (
                    symbol TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT '',
                    added_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS portfolio (
                    symbol TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    quantity REAL NOT NULL CHECK (quantity > 0),
                    average_cost REAL NOT NULL CHECK (average_cost >= 0),
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS activity (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action TEXT NOT NULL,
                    symbol TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    quantity REAL,
                    price REAL,
                    amount REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO profile (id) VALUES (1);
                INSERT OR IGNORE INTO wallet (id, cash_balance) VALUES (1, 100000.0);
                """
            )

    @staticmethod
    def _timestamp():
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _positive_number(value, field_name):
        try:
            number = float(value)
        except (TypeError, ValueError) as error:
            raise ValueError(f"{field_name} must be a positive number.") from error
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"{field_name} must be a positive number.")
        return number

    def get_account(self):
        with self._connection() as connection:
            profile = dict(connection.execute("SELECT * FROM profile WHERE id = 1").fetchone())
            wallet = dict(connection.execute("SELECT * FROM wallet WHERE id = 1").fetchone())
            watchlist = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM watchlist ORDER BY added_at DESC"
                )
            ]
            portfolio = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM portfolio ORDER BY symbol"
                )
            ]
            activity = [
                dict(row) for row in connection.execute(
                    "SELECT * FROM activity ORDER BY id DESC LIMIT 25"
                )
            ]
        return {
            "profile": profile,
            "wallet": wallet,
            "watchlist": watchlist,
            "portfolio": portfolio,
            "activity": activity,
        }

    def update_profile(self, display_name, preferred_market):
        display_name = display_name.strip()
        if not display_name or len(display_name) > 40:
            raise ValueError("Display name must be between 1 and 40 characters.")
        if preferred_market not in ("India", "US"):
            raise ValueError("Choose India or US as your preferred market.")
        with self._connection() as connection:
            connection.execute(
                "UPDATE profile SET display_name = ?, preferred_market = ? WHERE id = 1",
                (display_name, preferred_market),
            )

    def add_watchlist(self, symbol, name, exchange):
        symbol = symbol.strip().upper()
        if not symbol or len(symbol) > 30:
            raise ValueError("A valid stock symbol is required.")
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM watchlist WHERE symbol = ?", (symbol,)
            ).fetchone()
            if exists:
                raise ValueError(f"{symbol} is already in your wishlist.")
            count = connection.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0]
            if count >= MAX_WATCHLIST_ITEMS:
                raise ValueError(f"Your wishlist can contain up to {MAX_WATCHLIST_ITEMS} stocks.")
            connection.execute(
                "INSERT INTO watchlist (symbol, name, exchange, added_at) VALUES (?, ?, ?, ?)",
                (symbol, name, exchange, self._timestamp()),
            )

    def remove_watchlist(self, symbol):
        with self._connection() as connection:
            connection.execute("DELETE FROM watchlist WHERE symbol = ?", (symbol.upper(),))

    def add_virtual_cash(self, amount):
        amount = round(self._positive_number(amount, "Amount"), 2)
        if amount < 0.01:
            raise ValueError("Virtual funds must be at least ₹0.01.")
        if amount > 100_000_000:
            raise ValueError("A single virtual top-up cannot exceed 100,000,000.")
        with self._connection() as connection:
            connection.execute(
                "UPDATE wallet SET cash_balance = cash_balance + ? WHERE id = 1",
                (amount,),
            )
            connection.execute(
                "INSERT INTO activity (action, amount, created_at) VALUES (?, ?, ?)",
                ("VIRTUAL TOP-UP", amount, self._timestamp()),
            )

    def record_paper_trade(self, symbol, name, side, quantity, price, is_inr):
        symbol = symbol.strip().upper()
        side = side.strip().upper()
        quantity = self._positive_number(quantity, "Quantity")
        price = self._positive_number(price, "Price")
        if side not in ("BUY", "SELL"):
            raise ValueError("Choose a paper buy or paper sell.")
        if not is_inr:
            raise ValueError("The paper wallet is INR-only and supports NSE/BSE stocks.")
        amount = round(quantity * price, 2)
        if amount < 0.01:
            raise ValueError("Trade value must be at least ₹0.01.")
        now = self._timestamp()

        with self._connection() as connection:
            wallet = connection.execute(
                "SELECT cash_balance FROM wallet WHERE id = 1"
            ).fetchone()
            holding = connection.execute(
                "SELECT quantity, average_cost FROM portfolio WHERE symbol = ?",
                (symbol,),
            ).fetchone()
            cash = float(wallet["cash_balance"])

            if side == "BUY":
                if amount > cash:
                    raise ValueError("Not enough virtual cash for this paper trade.")
                if not holding:
                    holding_count = connection.execute(
                        "SELECT COUNT(*) FROM portfolio"
                    ).fetchone()[0]
                    if holding_count >= MAX_WATCHLIST_ITEMS:
                        raise ValueError(
                            f"Your paper portfolio can contain up to {MAX_WATCHLIST_ITEMS} stocks."
                        )
                old_quantity = float(holding["quantity"]) if holding else 0.0
                old_cost = float(holding["average_cost"]) if holding else 0.0
                total_quantity = old_quantity + quantity
                average_cost = (old_quantity * old_cost + quantity * price) / total_quantity
                connection.execute(
                    """
                    INSERT INTO portfolio (symbol, name, quantity, average_cost, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        name = excluded.name,
                        quantity = excluded.quantity,
                        average_cost = excluded.average_cost,
                        updated_at = excluded.updated_at
                    """,
                    (symbol, name, total_quantity, average_cost, now),
                )
                cash -= amount
            else:
                if not holding or quantity > float(holding["quantity"]) + 1e-9:
                    raise ValueError("You do not have enough shares for this paper sell.")
                remaining = float(holding["quantity"]) - quantity
                if remaining <= 1e-9:
                    connection.execute("DELETE FROM portfolio WHERE symbol = ?", (symbol,))
                else:
                    connection.execute(
                        "UPDATE portfolio SET quantity = ?, updated_at = ? WHERE symbol = ?",
                        (remaining, now, symbol),
                    )
                cash += amount

            connection.execute(
                "UPDATE wallet SET cash_balance = ? WHERE id = 1",
                (round(cash, 2),),
            )
            connection.execute(
                """
                INSERT INTO activity
                    (action, symbol, name, quantity, price, amount, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (f"PAPER {side}", symbol, name, quantity, price, amount, now),
            )
        return round(cash, 2)
