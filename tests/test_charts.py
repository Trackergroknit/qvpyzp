import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.charts import (
    create_drawdown_figure,
    create_equity_figure,
    create_price_volume_figure,
    create_recommendation_figure,
)


class ChartFactoryTest(unittest.TestCase):
    def test_empty_chart_factories_hide_default_axes(self):
        figure = create_price_volume_figure(pd.DataFrame())

        self.assertEqual(len(figure.data), 0)
        self.assertFalse(figure.layout.xaxis.visible)
        self.assertFalse(figure.layout.yaxis.visible)
        self.assertIn("刷新数据后显示图表", figure.layout.annotations[0].text)

    def test_chart_factories_return_non_empty_plotly_figures(self):
        history = pd.DataFrame(
            {
                "date": pd.date_range("2024-01-01", periods=6, freq="D"),
                "open": [10, 10.1, 10.2, 10.4, 10.5, 10.6],
                "high": [10.3, 10.4, 10.6, 10.7, 10.8, 10.9],
                "low": [9.9, 10.0, 10.1, 10.2, 10.3, 10.4],
                "close": [10.1, 10.2, 10.5, 10.6, 10.7, 10.8],
                "volume": [100, 120, 180, 140, 160, 200],
                "buy_score": [50, 65, 82, 78, 58, 90],
                "technical_score": [52, 64, 80, 75, 60, 88],
                "capital_score": [50, 58, 70, 66, 55, 76],
                "fundamental_score": [48, 52, 55, 54, 51, 56],
                "sentiment_score": [50, 50, 53, 52, 49, 54],
            }
        )
        backtest = pd.DataFrame(
            {
                "date": history["date"],
                "strategy_net_value": [1, 1.01, 1.03, 1.02, 1.05, 1.08],
                "benchmark_net_value": [1, 1.005, 1.01, 1.015, 1.02, 1.03],
                "drawdown": [0, 0, 0, -0.01, 0, 0],
            }
        )

        price_volume = create_price_volume_figure(history)
        recommendation = create_recommendation_figure(history)
        equity = create_equity_figure(backtest)
        drawdown = create_drawdown_figure(backtest)

        self.assertGreaterEqual(len(price_volume.data), 2)
        self.assertGreaterEqual(len(recommendation.data), 5)
        self.assertGreaterEqual(len(equity.data), 2)
        self.assertGreaterEqual(len(drawdown.data), 1)


if __name__ == "__main__":
    unittest.main()
