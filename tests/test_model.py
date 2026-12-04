# free signals: https://194-242-56-10.sslip.io/m/gh
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.features import DEFAULT_FEATURE_COLUMNS
import quant_dashboard.model as model_module
from quant_dashboard.model import (
    apply_dynamic_recommendation_labels,
    calculate_dynamic_thresholds,
    explain_factor,
    recommendation_label,
    risk_level,
    score_history,
    score_latest_recommendations,
    train_recommendation_model,
)


def training_frame():
    rows = []
    dates = pd.date_range("2024-01-01", periods=70, freq="D")
    for symbol, drift in [("000001", 0.02), ("600519", -0.01), ("300750", 0.01)]:
        for i, date in enumerate(dates):
            row = {
                "date": date,
                "symbol": symbol,
                "name": {"000001": "平安银行", "600519": "贵州茅台", "300750": "宁德时代"}[symbol],
                "close": 10 + i * (0.02 + drift),
                "volatility_20": 0.015 + (i % 7) * 0.002,
                "max_drawdown_20": -0.02 - (i % 5) * 0.01,
                "target_buy": 1 if (drift > 0 and i % 3 != 0) else 0,
                "future_return_5d": drift + (i % 5) * 0.002,
            }
            for index, column in enumerate(DEFAULT_FEATURE_COLUMNS):
                row.setdefault(column, (i + 1) * 0.01 + index * 0.001 + drift)
            rows.append(row)
    return pd.DataFrame(rows)


class RecommendationModelTest(unittest.TestCase):
    def test_explain_factor_returns_chinese_descriptions(self):
        self.assertEqual(explain_factor("return_5d", 0.032), "近5日收益率上升 3.20%")
        self.assertEqual(explain_factor("volatility_20", 0.046), "近20日波动率偏高 4.60%")
        self.assertEqual(explain_factor("market_return_5d", -0.012), "近5日市场环境走弱 -1.20%")
        self.assertEqual(explain_factor("northbound_net_buy", 120000000), "北向资金净买入净流入 120,000,000.00")
        self.assertEqual(explain_factor("industry_valuation_percentile", 0.2), "行业估值分位偏低 20.00%")
        self.assertEqual(explain_factor("policy_sentiment_score", -0.4), "政策新闻情绪偏负 -0.4000")

    def test_recommendation_label_maps_score_ranges(self):
        self.assertEqual(recommendation_label(85), "强推荐")
        self.assertEqual(recommendation_label(60), "观察")
        self.assertEqual(recommendation_label(59), "不推荐")

    def test_risk_level_uses_volatility_and_drawdown(self):
        self.assertEqual(risk_level(pd.Series({"volatility_20": 0.05, "max_drawdown_20": -0.04})), "高")
        self.assertEqual(risk_level(pd.Series({"volatility_20": 0.03, "max_drawdown_20": -0.08})), "中")
        self.assertEqual(risk_level(pd.Series({"volatility_20": 0.01, "max_drawdown_20": -0.02})), "低")

    def test_model_scores_latest_recommendations_with_required_fields(self):
        frame = training_frame()
        bundle = train_recommendation_model(frame)

        scored = score_latest_recommendations(frame, bundle)

        self.assertEqual(set(scored["symbol"]), {"000001", "600519", "300750"})
        self.assertTrue(scored["buy_score"].between(0, 100).all())
        self.assertTrue(scored["buy_probability"].between(0, 1).all())
        self.assertIn("predicted_return_5d", scored.columns)
        self.assertTrue(scored["predicted_return_5d"].notna().all())
        self.assertTrue(scored["confidence"].between(0, 1).all())
        self.assertTrue(scored["recommendation_label"].isin(["强推荐", "观察", "不推荐"]).all())
        self.assertTrue(scored["risk_level"].isin(["低", "中", "高"]).all())
        self.assertTrue(scored["top_factors"].map(lambda value: isinstance(value, list) and len(value) <= 3).all())
        flat_factors = " ".join(factor for factors in scored["top_factors"] for factor in factors)
        self.assertNotIn("=", flat_factors)
        self.assertRegex(flat_factors, r"[\u4e00-\u9fff]")

    def test_v21_score_diagnostics_are_attached_to_latest_recommendations(self):
        frame = training_frame()
        bundle = train_recommendation_model(frame)

        scored = score_latest_recommendations(frame, bundle)

        for column in [
            "technical_score",
            "capital_score",
            "fundamental_score",
            "sentiment_score",
            "risk_penalty",
            "data_completeness",
            "model_confidence",
            "predicted_return_5d_low",
            "predicted_return_5d_high",
            "predicted_return_range",
            "position_suggestion",
            "score_percentile",
            "relative_rank",
            "dynamic_label_reason",
            "capital_availability",
            "fundamental_availability",
            "policy_availability",
            "data_quality_reason",
        ]:
            self.assertIn(column, scored.columns)
        for column in ["technical_score", "capital_score", "fundamental_score", "sentiment_score"]:
            self.assertTrue(scored[column].between(0, 100).all())
        self.assertTrue(scored["risk_penalty"].between(0, 20).all())
        self.assertTrue(scored["data_completeness"].between(0, 1).all())
        self.assertTrue(scored["model_confidence"].between(0, 1).all())
        self.assertTrue((scored["predicted_return_5d_low"] <= scored["predicted_return_5d"]).all())
        self.assertTrue((scored["predicted_return_5d"] <= scored["predicted_return_5d_high"]).all())
        self.assertTrue(scored["predicted_return_range"].str.contains("~", regex=False).all())
        self.assertTrue(scored["position_suggestion"].str.contains("%").all())
        self.assertTrue(scored["score_percentile"].between(0, 1).all())
        self.assertEqual(scored["relative_rank"].tolist(), list(range(1, len(scored) + 1)))
        self.assertTrue(scored["dynamic_label_reason"].map(bool).all())
        self.assertTrue(scored["data_quality_reason"].map(bool).all())

    def test_data_completeness_uses_real_zero_field_status(self):
        frame = training_frame()
        for column, neutral in model_module.ENHANCED_NEUTRAL_VALUES.items():
            frame[column] = neutral
        frame.attrs["factor_field_status"] = {
            column: {"source": "真实公开源", "used_neutral_value": False, "used_cache": False}
            for column in model_module.CAPITAL_FLOW_FEATURE_COLUMNS
            + model_module.FUNDAMENTAL_FEATURE_COLUMNS
            + model_module.POLICY_SENTIMENT_FEATURE_COLUMNS
        }
        bundle = train_recommendation_model(frame)

        scored = score_latest_recommendations(frame, bundle)

        self.assertTrue((scored["data_completeness"] > 0.95).all())
        self.assertIn("数据完整", " ".join(scored["data_quality_reason"]))

    def test_data_quality_reason_identifies_missing_enhanced_groups(self):
        frame = training_frame()
        for column, neutral in model_module.ENHANCED_NEUTRAL_VALUES.items():
            frame[column] = neutral
        bundle = train_recommendation_model(frame)

        scored = score_latest_recommendations(frame, bundle)

        text = " ".join(scored["data_quality_reason"])
        self.assertIn("资金面缺失", text)
        self.assertIn("基本面/估值缺失", text)
        self.assertIn("政策新闻情绪缺失", text)

    def test_dynamic_thresholds_distinguish_low_absolute_scores(self):
        current = pd.DataFrame(
            {
                "symbol": ["000001", "600519", "300750", "000858"],
                "buy_score": [58, 54, 48, 36],
                "risk_level": ["中", "高", "低", "高"],
                "data_completeness": [0.82, 0.80, 0.76, 0.70],
                "risk_adjusted_expected_return": [0.012, 0.018, -0.01, -0.03],
                "predicted_return_5d": [0.021, 0.015, 0.004, -0.02],
                "model_confidence": [0.40, 0.34, 0.28, 0.12],
            }
        )
        history = pd.DataFrame({"buy_score": list(range(32, 60))})

        labeled, thresholds = apply_dynamic_recommendation_labels(current, history)

        self.assertLess(thresholds["observe_threshold"], 60)
        self.assertIn("观察", set(labeled["recommendation_label"]))
        self.assertNotEqual(set(labeled["recommendation_label"]), {"不推荐"})
        self.assertTrue(labeled["score_percentile"].between(0, 1).all())
        self.assertIn("动态阈值", " ".join(labeled["dynamic_label_reason"]))

    def test_high_risk_pool_never_generates_strong_recommendation(self):
        current = pd.DataFrame(
            {
                "symbol": ["000001", "600519", "300750"],
                "buy_score": [72, 61, 44],
                "risk_level": ["高", "高", "高"],
                "data_completeness": [0.88, 0.72, 0.74],
                "risk_adjusted_expected_return": [0.03, 0.01, -0.04],
                "predicted_return_5d": [0.06, 0.03, -0.01],
                "model_confidence": [0.42, 0.28, 0.20],
            }
        )

        labeled, _ = apply_dynamic_recommendation_labels(current, current)

        self.assertNotIn("强推荐", set(labeled["recommendation_label"]))
        self.assertIn("观察", set(labeled["recommendation_label"]))
        self.assertIn("不推荐", set(labeled["recommendation_label"]))
        self.assertIn("高风险", " ".join(labeled["dynamic_label_reason"]))

    def test_low_data_completeness_is_not_promoted_by_dynamic_thresholds(self):
        current = pd.DataFrame(
            {
                "symbol": ["000001", "600519"],
                "buy_score": [76, 70],
                "risk_level": ["低", "中"],
                "data_completeness": [0.24, 0.31],
                "risk_adjusted_expected_return": [0.04, 0.03],
                "predicted_return_5d": [0.05, 0.04],
                "model_confidence": [0.35, 0.32],
            }
        )

        labeled, _ = apply_dynamic_recommendation_labels(current, current)

        self.assertEqual(set(labeled["recommendation_label"]), {"不推荐"})
        self.assertIn("数据不足", " ".join(labeled["dynamic_label_reason"]))

    def test_dynamic_thresholds_are_added_to_model_status(self):
        frame = training_frame()
        bundle = train_recommendation_model(frame)

        status = model_module.build_model_status(frame, bundle)

        self.assertIn("dynamic_thresholds", status)
        self.assertIn("strong_threshold", status["dynamic_thresholds"])
        self.assertIn("observe_threshold", status["dynamic_thresholds"])

    def test_model_status_summarizes_training_and_factor_availability(self):
        self.assertTrue(hasattr(model_module, "build_model_status"))
        frame = training_frame()
        bundle = train_recommendation_model(frame)

        status = model_module.build_model_status(frame, bundle)

        self.assertEqual(status["train_sample_count"], int(frame["target_buy"].notna().sum()))
        self.assertGreaterEqual(status["positive_label_rate"], 0)
        self.assertLessEqual(status["positive_label_rate"], 1)
        self.assertIn(status["training_mode"], ["RandomForest", "Heuristic fallback"])
        self.assertGreaterEqual(status["feature_availability_rate"], 0)
        self.assertLessEqual(status["feature_availability_rate"], 1)
        self.assertIn("validation_method", status)

    def test_score_history_adds_daily_buy_scores(self):
        frame = training_frame()
        bundle = train_recommendation_model(frame)

        scored_history = score_history(frame[frame["symbol"] == "000001"], bundle)

        self.assertIn("buy_score", scored_history.columns)
        self.assertIn("predicted_return_5d", scored_history.columns)
        self.assertIn("technical_score", scored_history.columns)
        self.assertIn("model_confidence", scored_history.columns)
        self.assertGreater(scored_history["buy_score"].notna().sum(), 20)
        self.assertGreater(scored_history["predicted_return_5d"].notna().sum(), 20)


if __name__ == "__main__":
    unittest.main()
