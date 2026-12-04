import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard import features as features_module
from quant_dashboard.features import DEFAULT_FEATURE_COLUMNS, add_technical_indicators, build_feature_frame, generate_labels


def sample_history(days=80, symbol="000001"):
    dates = pd.date_range("2024-01-01", periods=days, freq="D")
    close = pd.Series(np.linspace(10, 18, days) + np.sin(np.arange(days) / 3) * 0.2)
    return pd.DataFrame(
        {
            "date": dates,
            "symbol": symbol,
            "open": close - 0.1,
            "high": close + 0.3,
            "low": close - 0.3,
            "close": close,
            "volume": np.linspace(10000, 22000, days),
            "amount": np.linspace(100000, 260000, days),
            "pct_change": close.pct_change().fillna(0) * 100,
            "turnover_rate": np.linspace(0.8, 1.6, days),
        }
    )


class FeatureEngineeringTest(unittest.TestCase):
    def test_add_technical_indicators_calculates_core_fields(self):
        history = sample_history()

        features = add_technical_indicators(history)

        self.assertIn("return_5d", features.columns)
        self.assertIn("ma_20", features.columns)
        self.assertIn("rsi_14", features.columns)
        self.assertIn("max_drawdown_20", features.columns)
        self.assertIn("volume_ratio_5", features.columns)
        expected_return = history.loc[5, "close"] / history.loc[0, "close"] - 1
        self.assertAlmostEqual(features.loc[5, "return_5d"], expected_return)
        self.assertTrue(features["rsi_14"].dropna().between(0, 100).all())

    def test_generate_labels_uses_future_horizon_without_feature_leakage(self):
        history = add_technical_indicators(sample_history(days=40))
        benchmark = pd.DataFrame(
            {
                "date": history["date"],
                "close": np.linspace(10, 10.2, len(history)),
            }
        )

        labeled = generate_labels(history, benchmark, horizon=5, max_drawdown_threshold=-0.2)

        self.assertEqual(labeled.loc[0, "target_buy"], 1)
        self.assertTrue(labeled.tail(5)["target_buy"].isna().all())
        self.assertIn("future_return_5d", labeled.columns)
        self.assertNotIn("future_return_5d", DEFAULT_FEATURE_COLUMNS)
        self.assertNotIn("target_buy", DEFAULT_FEATURE_COLUMNS)

    def test_build_feature_frame_merges_v11_enhanced_factors(self):
        class V11Provider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

            def get_market_indices(self, start_date, end_date):
                dates = pd.date_range(start_date, periods=40, freq="D")
                return pd.DataFrame(
                    {
                        "date": dates,
                        "index_symbol": ["sh000300"] * len(dates),
                        "index_name": ["沪深300"] * len(dates),
                        "close": np.linspace(3000, 3060, len(dates)),
                    }
                )

            def get_stock_history(self, symbol, start_date, end_date):
                return sample_history(days=40, symbol=symbol)

            def get_capital_flow_features(self, symbols, start_date, end_date):
                dates = pd.date_range(start_date, periods=40, freq="D")
                return pd.DataFrame(
                    {
                        "date": dates,
                        "symbol": ["000001"] * len(dates),
                        "main_net_inflow": np.linspace(1000, 5000, len(dates)),
                        "main_net_inflow_ratio": np.linspace(0.01, 0.05, len(dates)),
                        "northbound_net_buy": np.linspace(1000000, 2000000, len(dates)),
                        "margin_balance_change": np.linspace(0.001, 0.004, len(dates)),
                        "margin_buy_amount": np.linspace(200000, 300000, len(dates)),
                        "amount_spike": np.linspace(-0.1, 0.2, len(dates)),
                    }
                )

            def get_fundamental_features(self, symbols, start_date, end_date):
                return pd.DataFrame(
                    {
                        "date": [pd.Timestamp(start_date)],
                        "symbol": ["000001"],
                        "pe_ttm": [8.5],
                        "pb": [0.9],
                        "roe": [0.118],
                        "revenue_growth": [0.07],
                        "profit_growth": [0.09],
                        "industry_valuation_percentile": [0.32],
                    }
                )

            def get_policy_news_sentiment(self, start_date, end_date):
                dates = pd.date_range(start_date, periods=40, freq="D")
                return pd.DataFrame(
                    {
                        "date": dates,
                        "sentiment_score": [0.25] * len(dates),
                        "policy_sentiment_score": [0.25] * len(dates),
                        "china_policy_sentiment": [0.3] * len(dates),
                        "us_policy_sentiment": [-0.1] * len(dates),
                        "europe_policy_sentiment": [0.0] * len(dates),
                        "geopolitical_risk_score": [0.05] * len(dates),
                        "region": ["中国"] * len(dates),
                        "affected_industry": ["银行"] * len(dates),
                        "topic": ["宏观政策"] * len(dates),
                    }
                )

        frame = build_feature_frame(["000001"], "2024-01-01", "2024-02-09", provider=V11Provider())

        for column in [
            "main_net_inflow_ratio",
            "northbound_net_buy",
            "margin_balance_change",
            "pe_ttm",
            "pb",
            "roe",
            "revenue_growth",
            "profit_growth",
            "industry_valuation_percentile",
            "policy_sentiment_score",
            "china_policy_sentiment",
            "us_policy_sentiment",
            "europe_policy_sentiment",
            "geopolitical_risk_score",
        ]:
            self.assertIn(column, frame.columns)
            self.assertIn(column, DEFAULT_FEATURE_COLUMNS)
        self.assertAlmostEqual(frame.loc[0, "pe_ttm"], 8.5)
        self.assertAlmostEqual(frame.loc[10, "industry_valuation_percentile"], 0.32)
        self.assertAlmostEqual(frame.loc[5, "policy_sentiment_score"], 0.25)
        self.assertEqual(frame.attrs.get("enhancement_warnings"), [])

    def test_build_feature_frame_neutralizes_missing_v11_sources(self):
        class MissingV11Provider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                return sample_history(days=35, symbol=symbol)

        frame = build_feature_frame(["000001"], "2024-01-01", "2024-02-04", provider=MissingV11Provider())

        self.assertTrue((frame["main_net_inflow_ratio"] == 0).all())
        self.assertTrue((frame["policy_sentiment_score"] == 0).all())
        self.assertTrue((frame["industry_valuation_percentile"] == 0.5).all())
        warnings = " ".join(frame.attrs.get("enhancement_warnings", []))
        self.assertIn("资金面因子不可用", warnings)
        self.assertIn("基本面/估值因子不可用", warnings)
        self.assertIn("政策新闻情绪不可用", warnings)

    def test_factor_group_availability_reports_missing_enhanced_groups(self):
        self.assertTrue(hasattr(features_module, "factor_group_availability"))
        frame = build_feature_frame(
            ["000001"],
            "2024-01-01",
            "2024-02-04",
            provider=type(
                "MissingV11Provider",
                (),
                {
                    "get_spot_quotes": lambda self: pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]}),
                    "get_market_indices": lambda self, start_date, end_date: pd.DataFrame(),
                    "get_stock_history": lambda self, symbol, start_date, end_date: sample_history(days=35, symbol=symbol),
                },
            )(),
        )

        availability = features_module.factor_group_availability(frame)

        self.assertGreater(availability["technical"], 0.8)
        self.assertGreater(availability["capital"], 0.0)
        self.assertLess(availability["capital"], 1.0)
        self.assertEqual(availability["fundamental"], 0.0)
        self.assertEqual(availability["policy"], 0.0)
        self.assertNotIn("资金面", availability["missing_groups"])
        self.assertIn("基本面/估值", availability["missing_groups"])
        self.assertIn("政策新闻情绪", availability["missing_groups"])
        self.assertGreaterEqual(availability["overall"], 0)
        self.assertLessEqual(availability["overall"], 1)

    def test_factor_group_availability_counts_real_zero_values_as_available(self):
        frame = pd.DataFrame(
            {
                "return_1d": [0.01, 0.02],
                "return_5d": [0.03, 0.04],
                "main_net_inflow": [0.0, 0.0],
                "main_net_inflow_ratio": [0.0, 0.0],
                "northbound_net_buy": [0.0, 0.0],
                "margin_balance_change": [0.0, 0.0],
                "margin_buy_amount": [0.0, 0.0],
                "amount_spike": [0.0, 0.0],
                "pe_ttm": [0.0, 0.0],
                "pb": [0.0, 0.0],
                "roe": [0.0, 0.0],
                "revenue_growth": [0.0, 0.0],
                "profit_growth": [0.0, 0.0],
                "industry_valuation_percentile": [0.5, 0.5],
                "policy_sentiment_score": [0.0, 0.0],
                "china_policy_sentiment": [0.0, 0.0],
                "us_policy_sentiment": [0.0, 0.0],
                "europe_policy_sentiment": [0.0, 0.0],
                "geopolitical_risk_score": [0.0, 0.0],
            }
        )
        frame.attrs["factor_field_status"] = {
            column: {"source": "东财直连", "used_neutral_value": False, "used_cache": False}
            for column in features_module.CAPITAL_FLOW_FEATURE_COLUMNS
        }

        availability = features_module.factor_group_availability(frame)

        self.assertEqual(availability["capital"], 1.0)
        self.assertEqual(availability["fundamental"], 0.0)
        self.assertNotIn("资金面", availability["missing_groups"])
        self.assertIn("基本面/估值", availability["missing_groups"])

    def test_build_feature_frame_derives_amount_spike_from_history_when_capital_source_missing(self):
        class MissingCapitalProvider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                return sample_history(days=35, symbol=symbol)

        frame = build_feature_frame(["000001"], "2024-01-01", "2024-02-04", provider=MissingCapitalProvider())
        availability = features_module.factor_group_availability(frame)

        self.assertGreater(availability["capital"], 0.0)
        self.assertLess(availability["capital"], 1.0)
        self.assertTrue(frame["amount_spike"].notna().all())

    def test_build_feature_frame_skips_failed_symbol_without_sample_fallback(self):
        class PartiallyFailingHistoryProvider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["600519"], "name": ["贵州茅台"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                if symbol == "000997":
                    raise RuntimeError("symbol endpoint unavailable")
                history = sample_history(days=35, symbol=symbol)
                history["close"] = np.linspace(1200, 1291.91, len(history))
                return history

        frame = build_feature_frame(["600519", "000997"], "2024-01-01", "2024-02-04", provider=PartiallyFailingHistoryProvider())

        self.assertEqual(set(frame["symbol"]), {"600519"})
        self.assertEqual(frame["name"].iloc[0], "贵州茅台")
        self.assertAlmostEqual(frame.sort_values("date").iloc[-1]["close"], 1291.91)
        warnings = " ".join(frame.attrs.get("enhancement_warnings", []))
        self.assertIn("000997 行情数据不可用", warnings)
        self.assertIn("已跳过", warnings)

    def test_build_feature_frame_uses_stock_name_fallback_when_spot_quotes_fail(self):
        class NameFallbackProvider:
            def get_spot_quotes(self):
                raise RuntimeError("spot quotes unavailable")

            def get_stock_names(self):
                return pd.DataFrame({"symbol": ["000997", "300648"], "name": ["新大陆", "星云股份"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                return sample_history(days=35, symbol=symbol)

        frame = build_feature_frame(["000997", "300648"], "2024-01-01", "2024-02-04", provider=NameFallbackProvider())

        latest_names = set(frame.sort_values("date").groupby("symbol").tail(1)["name"])
        self.assertEqual(latest_names, {"新大陆", "星云股份"})

    def test_build_feature_frame_deduplicates_enhancement_warning_groups(self):
        class DuplicateWarningProvider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                return sample_history(days=35, symbol=symbol)

            def get_capital_flow_features(self, symbols, start_date, end_date):
                raise RuntimeError("File name too long")

        frame = build_feature_frame(["000001"], "2024-01-01", "2024-02-04", provider=DuplicateWarningProvider())

        warnings = frame.attrs.get("enhancement_warnings", [])
        capital_warnings = [warning for warning in warnings if warning.startswith("资金面因子不可用")]
        self.assertEqual(capital_warnings, ["资金面因子不可用"])

    def test_build_feature_frame_records_factor_source_status(self):
        class SourceStatusProvider:
            def get_spot_quotes(self):
                return pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"]})

            def get_market_indices(self, start_date, end_date):
                return pd.DataFrame()

            def get_stock_history(self, symbol, start_date, end_date):
                history = sample_history(days=35, symbol=symbol)
                history.attrs["source_status"] = {"source": "BaoStock", "fallback_reason": "AKShare 不可用"}
                return history

            def get_capital_flow_features(self, symbols, start_date, end_date):
                frame = pd.DataFrame(
                    {
                        "date": pd.date_range(start_date, periods=35, freq="D"),
                        "symbol": ["000001"] * 35,
                        "main_net_inflow": np.linspace(1000, 3000, 35),
                        "main_net_inflow_ratio": np.linspace(0.01, 0.03, 35),
                        "northbound_net_buy": np.linspace(100000, 300000, 35),
                        "margin_balance_change": np.linspace(0.001, 0.003, 35),
                        "margin_buy_amount": np.linspace(10000, 30000, 35),
                        "amount_spike": np.linspace(-0.1, 0.1, 35),
                    }
                )
                frame.attrs["source_status"] = {"source": "东财直连", "fallback_reason": ""}
                return frame

            def get_fundamental_features(self, symbols, start_date, end_date):
                frame = pd.DataFrame(
                    {
                        "date": [pd.Timestamp(end_date)],
                        "symbol": ["000001"],
                        "pe_ttm": [8.5],
                        "pb": [0.9],
                        "roe": [0.118],
                        "revenue_growth": [0.07],
                        "profit_growth": [0.09],
                        "industry_valuation_percentile": [0.32],
                    }
                )
                frame.attrs["source_status"] = {"source": "Tushare", "fallback_reason": "TUSHARE_TOKEN 已配置"}
                return frame

            def get_policy_news_sentiment(self, start_date, end_date):
                frame = pd.DataFrame()
                frame.attrs["source_status"] = {
                    "source": "中性值",
                    "fallback_reason": "公开源不可用",
                    "used_neutral_value": True,
                }
                return frame

        frame = build_feature_frame(["000001"], "2024-01-01", "2024-02-04", provider=SourceStatusProvider())

        status = frame.attrs.get("data_source_status", {})
        self.assertEqual(status["历史行情"], "BaoStock")
        self.assertEqual(status["资金面"], "东财直连")
        self.assertEqual(status["基本面/估值"], "Tushare")
        self.assertEqual(status["政策新闻情绪"], "中性值")


if __name__ == "__main__":
    unittest.main()
