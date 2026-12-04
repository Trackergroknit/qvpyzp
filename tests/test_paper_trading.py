# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.paper_trading import PaperTradingService


def tradable_quote(**overrides):
    quote = {
        "symbol": "000001",
        "name": "平安银行",
        "sector": "银行",
        "latest_price": 10.0,
        "avg_amount_20d": 80000000,
        "board": "主板",
        "is_st": False,
        "is_delisting_risk": False,
        "is_suspended": False,
        "is_limit_up": False,
        "is_limit_down": False,
        "data_completeness": 0.9,
    }
    quote.update(overrides)
    return quote


class PaperTradingServiceTest(unittest.TestCase):
    def test_default_account_is_created_and_persisted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"

            service = PaperTradingService(db_path)
            account = service.get_or_create_default_account()
            reloaded = PaperTradingService(db_path).get_account(account["id"])

            self.assertEqual(account["initial_cash"], 1000000.0)
            self.assertEqual(reloaded["cash"], 1000000.0)
            self.assertEqual(reloaded["total_asset"], 1000000.0)

    def test_manual_buy_and_sell_apply_slippage_commission_and_stamp_tax(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            buy = service.place_manual_order(account["id"], "000001", "BUY", 100, tradable_quote())
            after_buy = service.get_account(account["id"])
            position = service.get_position(account["id"], "000001")

            self.assertEqual(buy["status"], "FILLED")
            self.assertAlmostEqual(buy["trade_price"], 10.005, places=3)
            self.assertAlmostEqual(buy["commission"], 0.30015, places=5)
            self.assertAlmostEqual(after_buy["cash"], 1000000.0 - 100 * 10.005 - 0.30015, places=4)
            self.assertEqual(position["quantity"], 100)

            sell = service.place_manual_order(account["id"], "000001", "SELL", 100, tradable_quote(latest_price=11.0))
            after_sell = service.get_account(account["id"])

            self.assertEqual(sell["status"], "FILLED")
            self.assertAlmostEqual(sell["trade_price"], 10.9945, places=4)
            self.assertAlmostEqual(sell["commission"], 0.329835, places=5)
            self.assertAlmostEqual(sell["stamp_tax"], 0.549725, places=5)
            self.assertEqual(service.get_position(account["id"], "000001")["quantity"], 0)
            self.assertGreater(after_sell["cash"], after_buy["cash"])

    def test_signal_candidate_does_not_trade_until_user_confirms(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            candidate = service.create_signal_candidate(
                account["id"],
                {
                    "symbol": "000001",
                    "name": "平安银行",
                    "recommendation_label": "强推荐",
                    "buy_score": 86,
                    "risk_level": "低",
                    "stock_style": "低估值高股息",
                    "data_completeness": 0.9,
                },
                quantity=100,
            )

            self.assertEqual(candidate["status"], "PENDING_REVIEW")
            self.assertEqual(service.list_trades(account["id"]), [])

            trade = service.confirm_candidate(candidate["id"], tradable_quote())

            self.assertEqual(trade["status"], "FILLED")
            self.assertEqual(service.get_candidate(candidate["id"])["status"], "FILLED")
            self.assertEqual(service.get_position(account["id"], "000001")["quantity"], 100)

    def test_candidate_confirmation_uses_captured_latest_quote(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            candidate = service.create_manual_candidate(account["id"], "000001", "买入", 100, price=12.34)
            trade = service.confirm_candidate(candidate["id"], {})

            self.assertEqual(trade["status"], "FILLED")
            self.assertAlmostEqual(trade["quote_price"], 12.34, places=2)
            self.assertAlmostEqual(trade["trade_price"], 12.34 * 1.0005, places=4)

    def test_quantity_below_one_lot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            with self.assertRaises(ValueError):
                service.create_manual_candidate(account["id"], "000001", "买入", 50, price=10.0)

    def test_lists_account_candidates_positions_and_trades_for_dashboard(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()
            candidate = service.create_signal_candidate(
                account["id"],
                {
                    "symbol": "000001",
                    "name": "平安银行",
                    "recommendation_label": "强推荐",
                    "buy_score": 86,
                    "risk_level": "低",
                    "stock_style": "低估值高股息",
                    "data_completeness": 0.9,
                },
                quantity=100,
            )

            service.confirm_candidate(candidate["id"], tradable_quote())
            summary = service.account_summary(account["id"])
            candidates = service.list_candidates(account["id"])
            positions = service.list_positions(account["id"])
            trades = service.list_trades(account["id"])

            self.assertEqual(summary["position_count"], 1)
            self.assertEqual(summary["trade_count"], 1)
            self.assertEqual(candidates[0]["status"], "FILLED")
            self.assertEqual(positions[0]["symbol"], "000001")
            self.assertEqual(trades[0]["symbol"], "000001")

    def test_equity_curve_is_listed_for_dashboard_visualization(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            service.place_manual_order(account["id"], "000001", "BUY", 100, tradable_quote())
            curve = service.list_equity_curve(account["id"])

            self.assertGreaterEqual(len(curve), 2)
            self.assertIn("date", curve[0])
            self.assertIn("total_asset", curve[0])
            self.assertIn("max_drawdown", curve[0])

    def test_default_filters_reject_excluded_board_low_liquidity_and_limit_up_buy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            for quote in [
                tradable_quote(board="创业板"),
                tradable_quote(is_st=True),
                tradable_quote(avg_amount_20d=30000000),
                tradable_quote(is_limit_up=True),
            ]:
                result = service.place_manual_order(account["id"], "000001", "BUY", 100, quote)

                self.assertEqual(result["status"], "REJECTED")
                self.assertTrue(result["reject_reason"])

    def test_sector_limit_rejects_buy_when_sector_would_exceed_30_percent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            for symbol in ["000001", "600036", "601398"]:
                result = service.place_manual_order(
                    account["id"],
                    symbol,
                    "BUY",
                    9900,
                    tradable_quote(symbol=symbol, name=symbol, sector="银行"),
                )
                self.assertEqual(result["status"], "FILLED")

            rejected = service.place_manual_order(
                account["id"],
                "601939",
                "BUY",
                9900,
                tradable_quote(symbol="601939", name="建设银行", sector="银行"),
            )

            self.assertEqual(rejected["status"], "REJECTED")
            self.assertIn("单行业仓位超过30%上限", rejected["reject_reason"])

    def test_account_summary_warns_when_cash_falls_below_10_percent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()

            for index in range(10):
                symbol = f"6009{index:02d}"
                result = service.place_manual_order(
                    account["id"],
                    symbol,
                    "BUY",
                    9900,
                    tradable_quote(symbol=symbol, name=symbol, sector=f"行业{index}"),
                )
                self.assertEqual(result["status"], "FILLED")

            summary = service.account_summary(account["id"])

            self.assertLess(summary["cash"] / summary["total_asset"], 0.10)
            self.assertIn("现金低于10%提醒", summary["warnings"])

    def test_feedback_metrics_group_filled_trades_by_signal_window(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()
            candidate = service.create_signal_candidate(
                account["id"],
                {
                    "symbol": "000001",
                    "name": "平安银行",
                    "recommendation_label": "强推荐",
                    "buy_score": 86,
                    "risk_level": "低",
                    "stock_style": "低估值高股息",
                    "data_completeness": 0.92,
                },
                quantity=100,
            )
            service.confirm_candidate(candidate["id"], tradable_quote())
            price_history = pd.DataFrame(
                {
                    "symbol": ["000001"] * 21,
                    "date": pd.date_range("2024-01-01", periods=21, freq="D"),
                    "close": [10.0, 10.1, 10.2, 10.3, 10.4, 10.8] + [11.0] * 15,
                }
            )

            metrics = service.build_feedback_metrics(account["id"], price_history, windows=(5, 20))

            self.assertEqual(set(metrics["window_days"]), {5, 20})
            self.assertIn("强推荐", set(metrics["group_value"]))
            self.assertIn("recommendation_label", set(metrics["group_key"]))
            self.assertTrue((metrics["filled_count"] == 1).all())
            self.assertTrue((metrics["avg_return"] > 0).all())

    def test_feedback_metrics_group_by_signal_attributes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            service = PaperTradingService(Path(temp_dir) / "paper.sqlite3")
            account = service.get_or_create_default_account()
            first = service.create_signal_candidate(
                account["id"],
                {
                    "symbol": "000001",
                    "name": "平安银行",
                    "recommendation_label": "强推荐",
                    "risk_level": "低",
                    "stock_style": "低估值高股息",
                    "data_completeness": 0.92,
                },
                quantity=100,
                side="BUY",
            )
            second = service.create_signal_candidate(
                account["id"],
                {
                    "symbol": "600519",
                    "name": "贵州茅台",
                    "recommendation_label": "观察",
                    "risk_level": "中",
                    "stock_style": "消费白马",
                    "data_completeness": 0.62,
                },
                quantity=100,
                side="BUY",
            )
            service.confirm_candidate(first["id"], tradable_quote(symbol="000001", name="平安银行", sector="银行"))
            service.confirm_candidate(
                second["id"],
                tradable_quote(symbol="600519", name="贵州茅台", sector="食品饮料", latest_price=20.0),
            )
            price_history = pd.DataFrame(
                {
                    "symbol": ["000001"] * 6 + ["600519"] * 6,
                    "date": list(pd.date_range("2024-01-01", periods=6, freq="D")) * 2,
                    "close": [10, 10.1, 10.2, 10.3, 10.4, 10.8, 20, 20.1, 20.2, 20.3, 20.4, 20.5],
                }
            )

            metrics = service.build_feedback_metrics(account["id"], price_history, windows=(5,))

            self.assertIn("recommendation_label", set(metrics["group_key"]))
            self.assertIn("stock_style", set(metrics["group_key"]))
            self.assertIn("risk_level", set(metrics["group_key"]))
            self.assertIn("data_completeness_bucket", set(metrics["group_key"]))
            self.assertIn("强推荐", set(metrics["group_value"]))
            self.assertIn("低估值高股息", set(metrics["group_value"]))
            self.assertIn("低", set(metrics["group_value"]))


if __name__ == "__main__":
    unittest.main()
