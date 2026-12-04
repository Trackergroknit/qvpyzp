# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, Optional, Sequence

import pandas as pd


BUY = "BUY"
SELL = "SELL"
DEFAULT_INITIAL_CASH = 1000000.0


@dataclass(frozen=True)
class PaperTradingConfig:
    commission_rate: float = 0.0003
    stamp_tax_rate: float = 0.0005
    slippage_rate: float = 0.0005
    min_avg_amount_20d: float = 50000000.0
    max_single_position_ratio: float = 0.10
    max_sector_position_ratio: float = 0.30
    cash_warning_ratio: float = 0.10
    min_data_completeness: float = 0.50


class PaperTradingService:
    def __init__(self, db_path: Path | str, config: Optional[PaperTradingConfig] = None):
        self.db_path = Path(db_path)
        self.config = config or PaperTradingConfig()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def get_or_create_default_account(self) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM paper_accounts WHERE name = ?", ("默认模拟账户",)).fetchone()
            if row:
                return dict(row)
            account_id = self._new_id("acct")
            now = self._now()
            conn.execute(
                """
                INSERT INTO paper_accounts
                (id, name, initial_cash, cash, reserved_cash, total_asset, base_currency, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 0, ?, 'CNY', 'ACTIVE', ?, ?)
                """,
                (account_id, "默认模拟账户", DEFAULT_INITIAL_CASH, DEFAULT_INITIAL_CASH, DEFAULT_INITIAL_CASH, now, now),
            )
            self._record_equity(conn, account_id)
            row = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
            return dict(row)

    def get_account(self, account_id: str) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise ValueError(f"模拟账户不存在：{account_id}")
            return dict(row)

    def get_position(self, account_id: str, symbol: str) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM paper_positions WHERE account_id = ? AND symbol = ?",
                (account_id, self._symbol(symbol)),
            ).fetchone()
            if row:
                return dict(row)
            return {
                "account_id": account_id,
                "symbol": self._symbol(symbol),
                "name": "",
                "sector": "",
                "quantity": 0,
                "available_quantity": 0,
                "avg_cost": 0.0,
                "market_price": 0.0,
                "market_value": 0.0,
                "unrealized_pnl": 0.0,
                "realized_pnl": 0.0,
            }

    def create_signal_candidate(
        self,
        account_id: str,
        recommendation: Dict[str, object],
        quantity: int,
        side: Optional[str] = None,
    ) -> Dict[str, object]:
        label = str(recommendation.get("recommendation_label") or "")
        resolved_side = self._normalize_side(side or (BUY if label == "强推荐" else "WATCH"))
        candidate_id = self._new_id("cand")
        now = self._now()
        payload = {
            "id": candidate_id,
            "account_id": account_id,
            "symbol": self._symbol(recommendation.get("symbol", "")),
            "name": str(recommendation.get("name") or ""),
            "side": resolved_side,
            "quantity": self._normalize_quantity(quantity) if resolved_side in {BUY, SELL} else 0,
            "candidate_type": "SIGNAL",
            "signal_source": "recommendation",
            "signal_date": str(recommendation.get("date") or now[:10]),
            "recommendation_label": label,
            "buy_score": self._float(recommendation.get("buy_score")),
            "risk_level": str(recommendation.get("risk_level") or ""),
            "stock_style": str(recommendation.get("stock_style") or ""),
            "data_completeness": self._float(recommendation.get("data_completeness")),
            "limit_reasons_json": json.dumps(recommendation.get("recommendation_limit_reasons") or [], ensure_ascii=False),
            "quote_json": json.dumps(self._candidate_quote_payload(recommendation), ensure_ascii=False),
            "status": "PENDING_REVIEW",
            "reject_reason": "",
            "created_at": now,
            "confirmed_at": "",
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO paper_candidates
                (id, account_id, symbol, name, side, quantity, candidate_type, signal_source, signal_date,
                 recommendation_label, buy_score, risk_level, stock_style, data_completeness,
                 limit_reasons_json, quote_json, status, reject_reason, created_at, confirmed_at)
                VALUES (:id, :account_id, :symbol, :name, :side, :quantity, :candidate_type, :signal_source, :signal_date,
                        :recommendation_label, :buy_score, :risk_level, :stock_style, :data_completeness,
                        :limit_reasons_json, :quote_json, :status, :reject_reason, :created_at, :confirmed_at)
                """,
                payload,
            )
        return self.get_candidate(candidate_id)

    def create_manual_candidate(
        self,
        account_id: str,
        symbol: str,
        side: str,
        quantity: int,
        name: str = "",
        price: float = 0.0,
    ) -> Dict[str, object]:
        return self.create_signal_candidate(
            account_id,
            {
                "symbol": symbol,
                "name": name or self._symbol(symbol),
                "recommendation_label": "手动下单",
                "buy_score": 0,
                "risk_level": "",
                "stock_style": "",
                "data_completeness": 1.0,
                "recommendation_limit_reasons": [f"用户输入价格 {price:.2f}"],
                "paper_quote": {
                    "symbol": self._symbol(symbol),
                    "name": name or self._symbol(symbol),
                    "latest_price": price,
                    "avg_amount_20d": 80000000.0,
                    "board": "主板",
                    "is_st": False,
                    "is_delisting_risk": False,
                    "is_suspended": False,
                    "is_limit_up": False,
                    "is_limit_down": False,
                    "data_completeness": 1.0,
                    "price_source": "manual_latest_available",
                },
            },
            quantity=quantity,
            side=side,
        )

    def get_candidate(self, candidate_id: str) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM paper_candidates WHERE id = ?", (candidate_id,)).fetchone()
            if not row:
                raise ValueError(f"模拟候选单不存在：{candidate_id}")
            return dict(row)

    def confirm_candidate(self, candidate_id: str, quote: Dict[str, object]) -> Dict[str, object]:
        candidate = self.get_candidate(candidate_id)
        if candidate["status"] != "PENDING_REVIEW":
            raise ValueError("候选单不是待确认状态")
        resolved_quote = self._stored_quote(candidate)
        resolved_quote.update({key: value for key, value in (quote or {}).items() if value not in (None, "")})
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE paper_candidates SET status = 'CONFIRMED', confirmed_at = ?, updated_at = ? WHERE id = ?",
                (now, now, candidate_id),
            )
        result = self.place_manual_order(
            str(candidate["account_id"]),
            str(candidate["symbol"]),
            str(candidate["side"]),
            int(candidate["quantity"]),
            resolved_quote,
            candidate_id=candidate_id,
        )
        final_status = "FILLED" if result["status"] == "FILLED" else "REJECTED"
        with self._connect() as conn:
            conn.execute(
                "UPDATE paper_candidates SET status = ?, reject_reason = ?, updated_at = ? WHERE id = ?",
                (final_status, result.get("reject_reason", ""), self._now(), candidate_id),
            )
        return result

    def cancel_candidate(self, candidate_id: str, reason: str = "用户取消") -> Dict[str, object]:
        candidate = self.get_candidate(candidate_id)
        if candidate["status"] != "PENDING_REVIEW":
            raise ValueError("只有待确认候选单可以取消")
        now = self._now()
        with self._connect() as conn:
            conn.execute(
                "UPDATE paper_candidates SET status = 'CANCELLED', reject_reason = ?, updated_at = ? WHERE id = ?",
                (reason, now, candidate_id),
            )
        return self.get_candidate(candidate_id)

    def place_manual_order(
        self,
        account_id: str,
        symbol: str,
        side: str,
        quantity: int,
        quote: Dict[str, object],
        candidate_id: Optional[str] = None,
    ) -> Dict[str, object]:
        normalized_side = self._normalize_side(side)
        normalized_symbol = self._symbol(symbol)
        normalized_quantity = self._normalize_quantity(quantity)
        order_id = self._new_id("ord")
        reject_reason = self._risk_reject_reason(account_id, normalized_symbol, normalized_side, normalized_quantity, quote)
        with self._connect() as conn:
            self._insert_order(
                conn,
                order_id,
                account_id,
                candidate_id,
                normalized_symbol,
                normalized_side,
                normalized_quantity,
                quote,
                "REJECTED" if reject_reason else "ACCEPTED",
                reject_reason,
            )
            if reject_reason:
                return self._order_result(order_id, "REJECTED", reject_reason=reject_reason)
            trade = self._fill_order(conn, order_id, account_id, normalized_symbol, normalized_side, normalized_quantity, quote)
        return trade

    def list_trades(self, account_id: str) -> list[Dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_trades WHERE account_id = ? ORDER BY created_at",
                (account_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_orders(self, account_id: str) -> list[Dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_orders WHERE account_id = ? ORDER BY created_at DESC",
                (account_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_candidates(self, account_id: str) -> list[Dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_candidates WHERE account_id = ? ORDER BY created_at DESC",
                (account_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_positions(self, account_id: str) -> list[Dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM paper_positions
                WHERE account_id = ? AND quantity != 0
                ORDER BY market_value DESC, symbol
                """,
                (account_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_equity_curve(self, account_id: str) -> list[Dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT date, cash, position_value, total_asset, daily_return, max_drawdown, created_at
                FROM paper_equity_curve
                WHERE account_id = ?
                ORDER BY created_at, id
                """,
                (account_id,),
            ).fetchall()
            return [dict(row) for row in rows]

    def account_summary(self, account_id: str) -> Dict[str, object]:
        account = self.get_account(account_id)
        positions = self.list_positions(account_id)
        trades = self.list_trades(account_id)
        position_value = sum(float(position.get("market_value") or 0) for position in positions)
        total_asset = float(account.get("cash") or 0) + position_value
        return {
            "account_id": account_id,
            "cash": float(account.get("cash") or 0),
            "position_value": position_value,
            "total_asset": total_asset,
            "total_return": total_asset / float(account.get("initial_cash") or DEFAULT_INITIAL_CASH) - 1,
            "position_count": len(positions),
            "trade_count": len(trades),
            "warnings": self._account_warnings(float(account.get("cash") or 0), total_asset),
        }

    def build_feedback_metrics(
        self,
        account_id: str,
        price_history: pd.DataFrame,
        windows: Sequence[int] = (5, 20),
    ) -> pd.DataFrame:
        trades = pd.DataFrame(self.list_trades(account_id))
        if trades.empty:
            return pd.DataFrame(
                columns=[
                    "window_days",
                    "group_key",
                    "group_value",
                    "candidate_count",
                    "confirmed_count",
                    "filled_count",
                    "avg_return",
                    "win_rate",
                    "profit_loss_ratio",
                ]
            )
        with self._connect() as conn:
            candidates = pd.read_sql_query("SELECT * FROM paper_candidates WHERE account_id = ?", conn, params=(account_id,))
        merged = trades.merge(candidates, left_on="candidate_id", right_on="id", suffixes=("_trade", "_candidate"))
        if merged.empty:
            return pd.DataFrame()
        prices = price_history.copy()
        prices["symbol"] = prices["symbol"].astype(str).str.zfill(6)
        prices["date"] = pd.to_datetime(prices["date"])
        candidates_for_counts = candidates.copy()
        candidates_for_counts["data_completeness_bucket"] = candidates_for_counts["data_completeness"].apply(
            self._data_completeness_bucket
        )
        group_keys = ["recommendation_label", "stock_style", "risk_level", "data_completeness_bucket"]
        rows = []
        for window in windows:
            evaluated_rows = []
            for _, trade in merged.iterrows():
                symbol_prices = prices[prices["symbol"].eq(str(trade["symbol_trade"]).zfill(6))].sort_values("date")
                if len(symbol_prices) <= window:
                    continue
                exit_price = float(symbol_prices.iloc[window]["close"])
                entry_price = float(trade["trade_price"])
                side_value = trade.get("side_trade", trade.get("side", BUY))
                direction = 1 if str(side_value).upper() == BUY else -1
                evaluated = trade.to_dict()
                evaluated["paper_return"] = direction * (exit_price / entry_price - 1)
                evaluated["data_completeness_bucket"] = self._data_completeness_bucket(
                    evaluated.get("data_completeness")
                )
                evaluated_rows.append(evaluated)
            evaluated_frame = pd.DataFrame(evaluated_rows)
            if evaluated_frame.empty:
                continue
            for group_key in group_keys:
                candidate_counts = (
                    candidates_for_counts.assign(
                        **{group_key: candidates_for_counts[group_key].fillna("").astype(str).replace("", "未分类")}
                    )
                    .groupby(group_key)
                    .size()
                    .to_dict()
                )
                grouped = evaluated_frame.assign(
                    **{group_key: evaluated_frame[group_key].fillna("").astype(str).replace("", "未分类")}
                ).groupby(group_key)
                for group_value, group in grouped:
                    returns = [float(value) for value in group["paper_return"].tolist()]
                    wins = [value for value in returns if value > 0]
                    losses = [value for value in returns if value < 0]
                    rows.append(
                        {
                            "window_days": int(window),
                            "group_key": group_key,
                            "group_value": str(group_value),
                            "candidate_count": int(candidate_counts.get(group_value, len(group))),
                            "confirmed_count": int(len(group)),
                            "filled_count": int(len(group)),
                            "avg_return": float(sum(returns) / len(returns)) if returns else 0.0,
                            "win_rate": float(len(wins) / len(returns)) if returns else 0.0,
                            "profit_loss_ratio": float((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)))
                            if wins and losses
                            else 0.0,
                        }
                    )
        metrics = pd.DataFrame(rows)
        self._persist_feedback(account_id, metrics)
        return metrics

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS paper_accounts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    initial_cash REAL NOT NULL,
                    cash REAL NOT NULL,
                    reserved_cash REAL NOT NULL DEFAULT 0,
                    total_asset REAL NOT NULL,
                    base_currency TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_candidates (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    name TEXT,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    candidate_type TEXT,
                    signal_source TEXT,
                    signal_date TEXT,
                    recommendation_label TEXT,
                    buy_score REAL,
                    risk_level TEXT,
                    stock_style TEXT,
                    data_completeness REAL,
                    limit_reasons_json TEXT,
                    quote_json TEXT,
                    status TEXT NOT NULL,
                    reject_reason TEXT,
                    created_at TEXT NOT NULL,
                    confirmed_at TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS paper_orders (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    candidate_id TEXT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    submitted_price REAL,
                    latest_quote_price REAL,
                    price_source TEXT,
                    status TEXT NOT NULL,
                    risk_check_result_json TEXT,
                    reject_reason TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_trades (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    candidate_id TEXT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    quote_price REAL NOT NULL,
                    trade_price REAL NOT NULL,
                    gross_amount REAL NOT NULL,
                    commission REAL NOT NULL,
                    stamp_tax REAL NOT NULL,
                    slippage_amount REAL NOT NULL,
                    net_amount REAL NOT NULL,
                    trade_date TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_positions (
                    account_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    name TEXT,
                    sector TEXT,
                    quantity INTEGER NOT NULL,
                    available_quantity INTEGER NOT NULL,
                    avg_cost REAL NOT NULL,
                    market_price REAL NOT NULL,
                    market_value REAL NOT NULL,
                    unrealized_pnl REAL NOT NULL,
                    realized_pnl REAL NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (account_id, symbol)
                );
                CREATE TABLE IF NOT EXISTS paper_equity_curve (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    date TEXT NOT NULL,
                    cash REAL NOT NULL,
                    position_value REAL NOT NULL,
                    total_asset REAL NOT NULL,
                    daily_return REAL NOT NULL,
                    max_drawdown REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_feedback_metrics (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    window_days INTEGER NOT NULL,
                    metric_date TEXT NOT NULL,
                    group_key TEXT NOT NULL,
                    group_value TEXT NOT NULL,
                    candidate_count INTEGER NOT NULL,
                    confirmed_count INTEGER NOT NULL,
                    filled_count INTEGER NOT NULL,
                    win_rate REAL NOT NULL,
                    avg_return REAL NOT NULL,
                    profit_loss_ratio REAL NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._ensure_columns(conn, "paper_candidates", {"quote_json": "TEXT"})

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_columns(self, conn: sqlite3.Connection, table: str, columns: Dict[str, str]) -> None:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, definition in columns.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    def _insert_order(
        self,
        conn: sqlite3.Connection,
        order_id: str,
        account_id: str,
        candidate_id: Optional[str],
        symbol: str,
        side: str,
        quantity: int,
        quote: Dict[str, object],
        status: str,
        reject_reason: str,
    ) -> None:
        now = self._now()
        conn.execute(
            """
            INSERT INTO paper_orders
            (id, account_id, candidate_id, symbol, side, order_type, quantity, submitted_price,
             latest_quote_price, price_source, status, risk_check_result_json, reject_reason, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 'MARKET', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                account_id,
                candidate_id,
                symbol,
                side,
                quantity,
                self._float(quote.get("latest_price")),
                self._float(quote.get("latest_price")),
                str(quote.get("price_source") or "latest_quote"),
                status,
                json.dumps({"reject_reason": reject_reason}, ensure_ascii=False),
                reject_reason,
                now,
                now,
            ),
        )

    def _fill_order(
        self,
        conn: sqlite3.Connection,
        order_id: str,
        account_id: str,
        symbol: str,
        side: str,
        quantity: int,
        quote: Dict[str, object],
    ) -> Dict[str, object]:
        quote_price = self._float(quote.get("latest_price"))
        multiplier = 1 + self.config.slippage_rate if side == BUY else 1 - self.config.slippage_rate
        trade_price = quote_price * multiplier
        gross_amount = quantity * trade_price
        commission = gross_amount * self.config.commission_rate
        stamp_tax = gross_amount * self.config.stamp_tax_rate if side == SELL else 0.0
        slippage_amount = abs(trade_price - quote_price) * quantity
        cash_delta = -(gross_amount + commission) if side == BUY else gross_amount - commission - stamp_tax
        net_amount = gross_amount + commission if side == BUY else gross_amount - commission - stamp_tax
        trade_id = self._new_id("trd")
        now = self._now()
        candidate_id = conn.execute("SELECT candidate_id FROM paper_orders WHERE id = ?", (order_id,)).fetchone()["candidate_id"]
        conn.execute(
            """
            INSERT INTO paper_trades
            (id, account_id, order_id, candidate_id, symbol, side, quantity, quote_price, trade_price,
             gross_amount, commission, stamp_tax, slippage_amount, net_amount, trade_date, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trade_id,
                account_id,
                order_id,
                candidate_id,
                symbol,
                side,
                quantity,
                quote_price,
                trade_price,
                gross_amount,
                commission,
                stamp_tax,
                slippage_amount,
                net_amount,
                str(quote.get("trade_date") or now[:10]),
                now,
            ),
        )
        conn.execute("UPDATE paper_orders SET status = 'FILLED', updated_at = ? WHERE id = ?", (now, order_id))
        account = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
        conn.execute(
            "UPDATE paper_accounts SET cash = ?, updated_at = ? WHERE id = ?",
            (float(account["cash"]) + cash_delta, now, account_id),
        )
        self._update_position(conn, account_id, symbol, side, quantity, trade_price, quote)
        self._refresh_account_total(conn, account_id)
        self._record_equity(conn, account_id)
        return {
            "id": trade_id,
            "order_id": order_id,
            "candidate_id": candidate_id,
            "status": "FILLED",
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "quote_price": quote_price,
            "trade_price": trade_price,
            "gross_amount": gross_amount,
            "commission": commission,
            "stamp_tax": stamp_tax,
            "slippage_amount": slippage_amount,
            "net_amount": net_amount,
        }

    def _update_position(
        self,
        conn: sqlite3.Connection,
        account_id: str,
        symbol: str,
        side: str,
        quantity: int,
        trade_price: float,
        quote: Dict[str, object],
    ) -> None:
        row = conn.execute(
            "SELECT * FROM paper_positions WHERE account_id = ? AND symbol = ?",
            (account_id, symbol),
        ).fetchone()
        old_quantity = int(row["quantity"]) if row else 0
        old_avg_cost = float(row["avg_cost"]) if row else 0.0
        old_realized = float(row["realized_pnl"]) if row else 0.0
        if side == BUY:
            new_quantity = old_quantity + quantity
            new_avg_cost = ((old_quantity * old_avg_cost) + (quantity * trade_price)) / max(new_quantity, 1)
            realized = old_realized
        else:
            new_quantity = old_quantity - quantity
            new_avg_cost = old_avg_cost if new_quantity else 0.0
            realized = old_realized + (trade_price - old_avg_cost) * quantity
        market_price = self._float(quote.get("latest_price"))
        market_value = new_quantity * market_price
        unrealized = (market_price - new_avg_cost) * new_quantity if new_quantity else 0.0
        conn.execute(
            """
            INSERT INTO paper_positions
            (account_id, symbol, name, sector, quantity, available_quantity, avg_cost, market_price, market_value,
             unrealized_pnl, realized_pnl, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_id, symbol) DO UPDATE SET
                name = excluded.name,
                sector = excluded.sector,
                quantity = excluded.quantity,
                available_quantity = excluded.available_quantity,
                avg_cost = excluded.avg_cost,
                market_price = excluded.market_price,
                market_value = excluded.market_value,
                unrealized_pnl = excluded.unrealized_pnl,
                realized_pnl = excluded.realized_pnl,
                updated_at = excluded.updated_at
            """,
            (
                account_id,
                symbol,
                str(quote.get("name") or ""),
                str(quote.get("sector") or ""),
                new_quantity,
                new_quantity,
                new_avg_cost,
                market_price,
                market_value,
                unrealized,
                realized,
                self._now(),
            ),
        )

    def _risk_reject_reason(
        self,
        account_id: str,
        symbol: str,
        side: str,
        quantity: int,
        quote: Dict[str, object],
    ) -> str:
        quote_price = self._float(quote.get("latest_price"))
        if quote_price <= 0:
            return "最新可用行情价缺失"
        if bool(quote.get("is_st")) or bool(quote.get("is_delisting_risk")):
            return "ST或退市风险标的默认过滤"
        if str(quote.get("board") or "") in {"北交所", "科创板", "创业板"}:
            return "上市板块不在默认模拟交易范围"
        if self._float(quote.get("avg_amount_20d")) < self.config.min_avg_amount_20d:
            return "近20日平均成交额过低"
        if bool(quote.get("is_suspended")):
            return "停牌不可交易"
        if side == BUY and bool(quote.get("is_limit_up")):
            return "涨停不可买入"
        if side == SELL and bool(quote.get("is_limit_down")):
            return "跌停不可卖出"
        if self._float(quote.get("data_completeness"), default=1.0) < self.config.min_data_completeness:
            return "数据完整度不足"
        account = self.get_account(account_id)
        trade_price = quote_price * (1 + self.config.slippage_rate if side == BUY else 1 - self.config.slippage_rate)
        gross = trade_price * quantity
        commission = gross * self.config.commission_rate
        if side == BUY:
            cash_required = gross + commission
            if cash_required > float(account["cash"]):
                return "可用现金不足"
            if cash_required > float(account["total_asset"]) * self.config.max_single_position_ratio:
                return "单股仓位超过10%上限"
            sector = str(quote.get("sector") or "")
            if sector:
                with self._connect() as conn:
                    current_sector_value = conn.execute(
                        """
                        SELECT COALESCE(SUM(market_value), 0) AS value
                        FROM paper_positions
                        WHERE account_id = ? AND sector = ?
                        """,
                        (account_id, sector),
                    ).fetchone()["value"]
                if float(current_sector_value or 0) + gross > float(account["total_asset"]) * self.config.max_sector_position_ratio:
                    return "单行业仓位超过30%上限"
        else:
            position = self.get_position(account_id, symbol)
            if int(position["available_quantity"]) < quantity:
                return "可用持仓不足"
        return ""

    def _account_warnings(self, cash: float, total_asset: float) -> list[str]:
        if total_asset > 0 and cash / total_asset < self.config.cash_warning_ratio:
            return ["现金低于10%提醒"]
        return []

    def _refresh_account_total(self, conn: sqlite3.Connection, account_id: str) -> None:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
        position_value = conn.execute(
            "SELECT COALESCE(SUM(market_value), 0) AS value FROM paper_positions WHERE account_id = ?",
            (account_id,),
        ).fetchone()["value"]
        total_asset = float(account["cash"]) + float(position_value or 0)
        conn.execute(
            "UPDATE paper_accounts SET total_asset = ?, updated_at = ? WHERE id = ?",
            (total_asset, self._now(), account_id),
        )

    def _record_equity(self, conn: sqlite3.Connection, account_id: str) -> None:
        account = conn.execute("SELECT * FROM paper_accounts WHERE id = ?", (account_id,)).fetchone()
        if not account:
            return
        position_value = conn.execute(
            "SELECT COALESCE(SUM(market_value), 0) AS value FROM paper_positions WHERE account_id = ?",
            (account_id,),
        ).fetchone()["value"]
        today = self._now()[:10]
        previous = conn.execute(
            "SELECT total_asset, max_drawdown FROM paper_equity_curve WHERE account_id = ? ORDER BY created_at DESC LIMIT 1",
            (account_id,),
        ).fetchone()
        total_asset = float(account["cash"]) + float(position_value or 0)
        previous_asset = float(previous["total_asset"]) if previous else total_asset
        daily_return = total_asset / previous_asset - 1 if previous_asset else 0.0
        max_drawdown = min(float(previous["max_drawdown"]) if previous else 0.0, daily_return)
        conn.execute(
            """
            INSERT INTO paper_equity_curve
            (id, account_id, date, cash, position_value, total_asset, daily_return, max_drawdown, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                self._new_id("eq"),
                account_id,
                today,
                float(account["cash"]),
                float(position_value or 0),
                total_asset,
                daily_return,
                max_drawdown,
                self._now(),
            ),
        )

    def _persist_feedback(self, account_id: str, metrics: pd.DataFrame) -> None:
        if metrics.empty:
            return
        with self._connect() as conn:
            for row in metrics.to_dict("records"):
                conn.execute(
                    """
                    INSERT INTO paper_feedback_metrics
                    (id, account_id, window_days, metric_date, group_key, group_value, candidate_count,
                     confirmed_count, filled_count, win_rate, avg_return, profit_loss_ratio, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._new_id("fb"),
                        account_id,
                        int(row["window_days"]),
                        self._now()[:10],
                        str(row["group_key"]),
                        str(row["group_value"]),
                        int(row["candidate_count"]),
                        int(row["confirmed_count"]),
                        int(row["filled_count"]),
                        float(row["win_rate"]),
                        float(row["avg_return"]),
                        float(row["profit_loss_ratio"]),
                        self._now(),
                    ),
                )

    def _order_result(self, order_id: str, status: str, reject_reason: str = "") -> Dict[str, object]:
        return {"order_id": order_id, "status": status, "reject_reason": reject_reason}

    @staticmethod
    def _new_id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:16]}"

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _symbol(value: object) -> str:
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())
        return digits.zfill(6)[-6:] if digits else str(value or "")

    @staticmethod
    def _float(value: object, default: float = 0.0) -> float:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return default
        return numeric

    @staticmethod
    def _normalize_quantity(value: object) -> int:
        quantity = int(float(value))
        if quantity <= 0:
            raise ValueError("交易数量必须为正数")
        lot_quantity = (quantity // 100) * 100
        if lot_quantity <= 0:
            raise ValueError("交易数量必须至少为100股")
        return lot_quantity

    @staticmethod
    def _normalize_side(value: object) -> str:
        side = str(value or "").upper()
        if side in {"BUY", "SELL", "WATCH"}:
            return side
        if side in {"买入", "B"}:
            return BUY
        if side in {"卖出", "S"}:
            return SELL
        raise ValueError(f"不支持的交易方向：{value}")

    @staticmethod
    def _data_completeness_bucket(value: object) -> str:
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = 0.0
        if numeric >= 0.8:
            return "高完整度"
        if numeric >= 0.5:
            return "中完整度"
        return "低完整度"

    def _candidate_quote_payload(self, recommendation: Dict[str, object]) -> Dict[str, object]:
        raw_quote = recommendation.get("paper_quote")
        if isinstance(raw_quote, dict):
            return raw_quote
        return {
            "symbol": self._symbol(recommendation.get("symbol", "")),
            "name": str(recommendation.get("name") or self._symbol(recommendation.get("symbol", ""))),
            "latest_price": self._float(recommendation.get("latest_price") or recommendation.get("close")),
            "avg_amount_20d": self._float(recommendation.get("avg_amount_20d") or recommendation.get("amount"), 80000000.0),
            "board": str(recommendation.get("board") or "主板"),
            "is_st": bool(recommendation.get("is_st", False)),
            "is_delisting_risk": bool(recommendation.get("is_delisting_risk", False)),
            "is_suspended": bool(recommendation.get("is_suspended", False)),
            "is_limit_up": bool(recommendation.get("is_limit_up", False)),
            "is_limit_down": bool(recommendation.get("is_limit_down", False)),
            "data_completeness": self._float(recommendation.get("data_completeness"), 1.0),
            "price_source": str(recommendation.get("price_source") or "latest_available"),
        }

    def _stored_quote(self, candidate: Dict[str, object]) -> Dict[str, object]:
        try:
            quote = json.loads(str(candidate.get("quote_json") or "{}"))
        except json.JSONDecodeError:
            quote = {}
        if not isinstance(quote, dict):
            quote = {}
        quote.setdefault("symbol", self._symbol(candidate.get("symbol", "")))
        quote.setdefault("name", str(candidate.get("name") or quote["symbol"]))
        quote.setdefault("sector", "")
        quote.setdefault("latest_price", 0.0)
        quote.setdefault("avg_amount_20d", 80000000.0)
        quote.setdefault("board", "主板")
        quote.setdefault("is_st", False)
        quote.setdefault("is_delisting_risk", False)
        quote.setdefault("is_suspended", False)
        quote.setdefault("is_limit_up", False)
        quote.setdefault("is_limit_down", False)
        quote.setdefault("data_completeness", self._float(candidate.get("data_completeness"), 1.0))
        quote.setdefault("price_source", "latest_available")
        return quote
