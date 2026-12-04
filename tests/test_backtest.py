import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.backtest import group_performance, run_threshold_backtest
import quant_dashboard.backtest as backtest_module


class BacktestTest(unittest.TestCase):
    def test_run_threshold_backtest_builds_net_value_and_drawdown(self):
        scored = pd.DataFrame(
            {
                "date": pd.date_range("2024-01-01", periods=8, freq="D"),
                "close": [10, 10.4, 10.2, 10.8, 11.0, 10.9, 11.3, 11.5],
                "buy_score": [55, 65, 82, 40, 75, 90, 50, 70],
            }
        )

        result = run_threshold_backtest(scored, threshold=60)

        self.assertIn("strategy_net_value", result.columns)
        self.assertIn("benchmark_net_value", result.columns)
        self.assertIn("drawdown", result.columns)
        self.assertEqual(result.loc[0, "strategy_net_value"], 1.0)
        self.assertLessEqual(result["drawdown"].max(), 0.0)

    def test_group_performance_separates_score_buckets(self):
        scored = pd.DataFrame(
            {
                "buy_score": [85, 75, 45],
                "future_return_5d": [0.08, 0.03, -0.02],
            }
        )

        result = group_performance(scored)

        self.assertEqual(list(result["group"]), ["高分组", "中分组", "低分组"])
        self.assertEqual(list(result["count"]), [1, 1, 1])

    def test_realistic_backtest_applies_costs_and_outputs_metrics(self):
        self.assertTrue(hasattr(backtest_module, "run_realistic_backtest"))
        self.assertTrue(hasattr(backtest_module, "summarize_backtest"))
        scored = pd.DataFrame(
            {
                "date": pd.date_range("2024-01-01", periods=8, freq="D"),
                "close": [10, 10.4, 10.2, 10.8, 11.0, 10.9, 11.3, 11.5],
                "buy_score": [55, 65, 82, 40, 75, 90, 50, 70],
                "amount": [50000000] * 8,
                "is_tradable": [True] * 8,
            }
        )

        simple = run_threshold_backtest(scored, threshold=60)
        realistic = backtest_module.run_realistic_backtest(scored, threshold=60, transaction_cost=0.002, slippage=0.001)
        metrics = backtest_module.summarize_backtest(realistic)

        self.assertIn("transaction_cost", realistic.columns)
        self.assertIn("turnover", realistic.columns)
        self.assertLessEqual(realistic["strategy_net_value"].iloc[-1], simple["strategy_net_value"].iloc[-1])
        for key in [
            "cumulative_return",
            "annualized_return",
            "annualized_volatility",
            "sharpe",
            "max_drawdown",
            "win_rate",
            "turnover",
            "excess_return",
        ]:
            self.assertIn(key, metrics)


if __name__ == "__main__":
    unittest.main()
