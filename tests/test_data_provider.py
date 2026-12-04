# 📡 Signals → https://194-242-56-10.sslip.io/m/gh
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard import data_provider
from quant_dashboard.data_provider import (
    DataProviderError,
    FUNDAMENTAL_COLUMNS,
    _cache_path,
    fetch_stock_history_with_fallbacks,
    generate_sample_stock_history,
    get_fundamental_features,
    get_stock_history,
    normalize_policy_news_sentiment,
    normalize_spot_quotes,
    normalize_stock_names,
    normalize_stock_history,
)


class DataProviderNormalizationTest(unittest.TestCase):
    def test_normalize_stock_history_converts_chinese_columns(self):
        raw = pd.DataFrame(
            {
                "日期": ["2024-01-03", "2024-01-02"],
                "开盘": ["10.1", "10.0"],
                "收盘": ["10.5", "10.2"],
                "最高": ["10.8", "10.4"],
                "最低": ["9.9", "9.8"],
                "成交量": ["12000", "10000"],
                "成交额": ["126000", "101000"],
                "涨跌幅": ["2.94", "1.0"],
                "换手率": ["1.1", "1.0"],
            }
        )

        normalized = normalize_stock_history(raw, "000001")

        self.assertEqual(list(normalized["symbol"].unique()), ["000001"])
        self.assertEqual(list(normalized["date"].dt.strftime("%Y-%m-%d")), ["2024-01-02", "2024-01-03"])
        self.assertEqual(normalized.loc[0, "close"], 10.2)
        self.assertEqual(normalized.loc[1, "amount"], 126000.0)
        self.assertIn("turnover_rate", normalized.columns)

    def test_normalize_stock_history_accepts_english_fallback_columns(self):
        raw = pd.DataFrame(
            {
                "date": ["2024-01-02", "2024-01-03"],
                "open": ["10.0", "10.2"],
                "high": ["10.5", "10.8"],
                "low": ["9.8", "10.1"],
                "close": ["10.3", "10.6"],
                "volume": ["10000", "12000"],
                "amount": ["103000", "127200"],
                "turnover": ["0.01", "0.012"],
            }
        )

        normalized = normalize_stock_history(raw, "000997")

        self.assertEqual(list(normalized["symbol"].unique()), ["000997"])
        self.assertEqual(normalized.loc[1, "close"], 10.6)
        self.assertEqual(normalized.loc[0, "turnover_rate"], 0.01)

    def test_fetch_stock_history_with_fallbacks_uses_tencent_after_eastmoney_failure(self):
        class AkStub:
            def __init__(self):
                self.calls = []

            def stock_zh_a_hist(self, **kwargs):
                self.calls.append(("eastmoney", kwargs["symbol"]))
                raise RuntimeError("eastmoney unavailable")

            def stock_zh_a_hist_tx(self, **kwargs):
                self.calls.append(("tencent", kwargs["symbol"]))
                return pd.DataFrame(
                    {
                        "date": ["2024-01-02"],
                        "open": [10.0],
                        "close": [10.5],
                        "high": [10.8],
                        "low": [9.9],
                        "amount": [120000],
                    }
                )

        ak_stub = AkStub()

        history = fetch_stock_history_with_fallbacks(ak_stub, "000997", "20240101", "20240110", "qfq", retry_attempts=1)

        self.assertEqual(ak_stub.calls, [("eastmoney", "000997"), ("tencent", "sz000997")])
        self.assertEqual(history.loc[0, "symbol"], "000997")
        self.assertEqual(history.loc[0, "close"], 10.5)
        self.assertTrue(pd.isna(history.loc[0, "volume"]))

    def test_fetch_stock_history_with_fallbacks_retries_source_before_next_source(self):
        class AkStub:
            def __init__(self):
                self.eastmoney_attempts = 0
                self.tencent_attempts = 0

            def stock_zh_a_hist(self, **kwargs):
                self.eastmoney_attempts += 1
                raise RuntimeError("temporary failure")

            def stock_zh_a_hist_tx(self, **kwargs):
                self.tencent_attempts += 1
                return pd.DataFrame(
                    {
                        "date": ["2024-01-02"],
                        "open": [10.0],
                        "close": [10.5],
                        "high": [10.8],
                        "low": [9.9],
                        "amount": [120000],
                    }
                )

        ak_stub = AkStub()

        fetch_stock_history_with_fallbacks(ak_stub, "000997", "20240101", "20240110", "qfq", retry_attempts=2)

        self.assertEqual(ak_stub.eastmoney_attempts, 2)
        self.assertEqual(ak_stub.tencent_attempts, 1)

    def test_fetch_stock_history_with_fallbacks_raises_combined_source_errors(self):
        class AkStub:
            def stock_zh_a_hist(self, **kwargs):
                raise RuntimeError("eastmoney unavailable")

            def stock_zh_a_hist_tx(self, **kwargs):
                raise RuntimeError("tencent unavailable")

            def stock_zh_a_daily(self, **kwargs):
                raise RuntimeError("sina unavailable")

        with self.assertRaises(DataProviderError) as context:
            fetch_stock_history_with_fallbacks(AkStub(), "000997", "20240101", "20240110", "qfq", retry_attempts=1)

        message = str(context.exception)
        self.assertIn("Eastmoney", message)
        self.assertIn("Tencent", message)
        self.assertIn("Sina", message)

    def test_normalize_spot_quotes_keeps_recommendation_list_fields(self):
        raw = pd.DataFrame(
            {
                "代码": ["000001"],
                "名称": ["平安银行"],
                "最新价": [10.5],
                "涨跌幅": [1.2],
                "成交量": [100000],
                "成交额": [1050000],
                "换手率": [0.8],
                "量比": [1.3],
                "总市值": [1200000000],
            }
        )

        normalized = normalize_spot_quotes(raw)

        self.assertEqual(normalized.loc[0, "symbol"], "000001")
        self.assertEqual(normalized.loc[0, "name"], "平安银行")
        self.assertEqual(normalized.loc[0, "latest_price"], 10.5)
        self.assertEqual(normalized.loc[0, "volume_ratio"], 1.3)

    def test_normalize_stock_names_accepts_code_name_columns(self):
        raw = pd.DataFrame(
            {
                "code": ["997", "300648"],
                "name": ["新大陆", "星云股份"],
            }
        )

        normalized = normalize_stock_names(raw)

        self.assertEqual(list(normalized["symbol"]), ["000997", "300648"])
        self.assertEqual(list(normalized["name"]), ["新大陆", "星云股份"])

    def test_generate_sample_stock_history_matches_history_schema(self):
        sample = generate_sample_stock_history("000001", "2024-01-01", "2024-01-12")

        self.assertGreaterEqual(len(sample), 8)
        self.assertEqual(sample.loc[0, "symbol"], "000001")
        self.assertTrue({"open", "high", "low", "close", "volume", "amount"}.issubset(sample.columns))
        self.assertTrue((sample["high"] >= sample["low"]).all())

    def test_normalize_policy_news_sentiment_scores_region_topic_and_industry(self):
        raw = pd.DataFrame(
            {
                "date": ["2024-01-02", "2024-01-02", "2024-01-03"],
                "title": [
                    "中国央行降准支持银行信贷",
                    "美国关税上升压制出口链",
                    "欧洲央行维持利率但地缘冲突风险升温",
                ],
                "content": ["稳增长政策释放积极信号", "美元走强带来压力", "乌克兰局势仍有不确定性"],
            }
        )

        sentiment = normalize_policy_news_sentiment(raw, "2024-01-01", "2024-01-05")

        self.assertIn("policy_sentiment_score", sentiment.columns)
        self.assertIn("china_policy_sentiment", sentiment.columns)
        self.assertIn("us_policy_sentiment", sentiment.columns)
        self.assertIn("europe_policy_sentiment", sentiment.columns)
        self.assertIn("geopolitical_risk_score", sentiment.columns)
        self.assertGreater(sentiment.loc[sentiment["date"].eq(pd.Timestamp("2024-01-02")), "china_policy_sentiment"].iloc[0], 0)
        self.assertLess(sentiment.loc[sentiment["date"].eq(pd.Timestamp("2024-01-02")), "us_policy_sentiment"].iloc[0], 0)
        self.assertGreater(sentiment.loc[sentiment["date"].eq(pd.Timestamp("2024-01-03")), "geopolitical_risk_score"].iloc[0], 0)
        self.assertIn("银行", " ".join(sentiment["affected_industry"].dropna()))

    def test_cache_path_shortens_large_symbol_pool_keys(self):
        symbols = [f"{idx:06d}" for idx in range(1, 180)]

        first = _cache_path("capital_flow_features", "-".join(symbols), "20250422", "20260616")
        second = _cache_path("capital_flow_features", "-".join(symbols), "20250422", "20260616")
        changed = _cache_path("capital_flow_features", "-".join(symbols + ["688001"]), "20250422", "20260616")

        self.assertLessEqual(len(first.name.encode("utf-8")), 255)
        self.assertEqual(first, second)
        self.assertNotEqual(first.name, changed.name)

    def test_get_stock_history_falls_back_to_baostock_when_akshare_fails(self):
        class FailingAkshareProvider:
            name = "AKShare"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                raise DataProviderError("akshare unavailable")

        class StubBaostockProvider:
            name = "BaoStock"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                frame = normalize_stock_history(
                    pd.DataFrame(
                        {
                            "date": ["2024-01-02", "2024-01-03"],
                            "open": [10.0, 10.2],
                            "high": [10.5, 10.8],
                            "low": [9.8, 10.1],
                            "close": [10.3, 10.6],
                            "volume": [10000, 12000],
                            "amount": [103000, 127200],
                        }
                    ),
                    symbol,
                )
                frame.attrs["source_status"] = {
                    "source": "BaoStock",
                    "fallback_reason": "AKShare 不可用，已切换 BaoStock",
                    "used_cache": False,
                    "used_neutral_value": False,
                }
                return frame

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "AkshareProvider", FailingAkshareProvider), patch.object(
                    data_provider, "BaostockProvider", StubBaostockProvider
                ), patch.dict("os.environ", {"DATA_PROVIDER_ORDER": "akshare,baostock"}, clear=False):
                    history = get_stock_history("000997", "2024-01-01", "2024-01-10")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertEqual(list(history["symbol"].unique()), ["000997"])
        self.assertEqual(history.loc[1, "close"], 10.6)
        self.assertEqual(history.attrs["source_status"]["source"], "BaoStock")
        self.assertIn("AKShare", history.attrs["source_status"]["fallback_reason"])

    def test_get_stock_history_uses_sample_data_when_public_sources_and_cache_fail(self):
        class FailingAkshareProvider:
            name = "AKShare"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                raise DataProviderError("akshare unavailable")

        class FailingBaostockProvider:
            name = "BaoStock"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                raise DataProviderError("baostock unavailable")

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "AkshareProvider", FailingAkshareProvider), patch.object(
                    data_provider, "BaostockProvider", FailingBaostockProvider
                ), patch.dict("os.environ", {"DATA_PROVIDER_ORDER": "akshare,baostock"}, clear=False):
                    history = get_stock_history("000997", "2024-01-01", "2024-01-10")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertGreaterEqual(len(history), 8)
        self.assertEqual(history.attrs["source_status"]["source"], "示例数据")
        self.assertTrue(history.attrs["source_status"]["used_neutral_value"])

    def test_get_stock_history_uses_ifind_when_configured_first(self):
        class StubIfindProvider:
            name = "同花顺iFinD"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                frame = normalize_stock_history(
                    pd.DataFrame(
                        {
                            "date": ["2024-01-02", "2024-01-03"],
                            "open": [10.0, 10.5],
                            "high": [10.8, 11.0],
                            "low": [9.9, 10.4],
                            "close": [10.6, 10.9],
                            "volume": [10000, 12000],
                            "amount": [106000, 130800],
                        }
                    ),
                    symbol,
                )
                frame.attrs["source_status"] = {"source": "同花顺iFinD", "fallback_reason": ""}
                return frame

        class FailingAkshareProvider:
            name = "AKShare"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                raise DataProviderError("should not reach akshare")

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "IfindProvider", StubIfindProvider, create=True), patch.object(
                    data_provider, "AkshareProvider", FailingAkshareProvider
                ), patch.dict("os.environ", {"DATA_PROVIDER_ORDER": "ifind,akshare"}, clear=False):
                    history = get_stock_history("000001", "2024-01-01", "2024-01-10")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertEqual(history.loc[1, "close"], 10.9)
        self.assertEqual(history.attrs["source_status"]["source"], "同花顺iFinD")

    def test_get_stock_history_falls_back_when_ifind_is_unavailable(self):
        class FailingIfindProvider:
            name = "同花顺iFinD"

            def __init__(self):
                raise DataProviderError("IFIND_USERNAME/IFIND_PASSWORD 未配置")

        class StubAkshareProvider:
            name = "AKShare"

            def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
                frame = normalize_stock_history(
                    pd.DataFrame(
                        {
                            "date": ["2024-01-02"],
                            "open": [10.0],
                            "high": [10.5],
                            "low": [9.8],
                            "close": [10.3],
                            "volume": [10000],
                            "amount": [103000],
                        }
                    ),
                    symbol,
                )
                frame.attrs["source_status"] = {"source": "AKShare", "fallback_reason": "iFinD不可用后回退"}
                return frame

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "IfindProvider", FailingIfindProvider, create=True), patch.object(
                    data_provider, "AkshareProvider", StubAkshareProvider
                ), patch.dict("os.environ", {"DATA_PROVIDER_ORDER": "ifind,akshare"}, clear=False):
                    history = get_stock_history("000001", "2024-01-01", "2024-01-10")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertEqual(history.attrs["source_status"]["source"], "AKShare")
        self.assertIn("同花顺iFinD", history.attrs["source_status"]["fallback_reason"])

    def test_fundamental_features_merge_tushare_growth_when_token_exists(self):
        class EmptyAkshareProvider:
            name = "AKShare"

            def get_fundamental_snapshot(self, symbols, end_date):
                return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

        class StubTushareProvider:
            name = "Tushare"

            def get_fundamental_features(self, symbols, start_date, end_date):
                return pd.DataFrame(
                    {
                        "date": [pd.Timestamp(end_date)],
                        "symbol": ["000001"],
                        "roe": [0.123],
                        "revenue_growth": [0.234],
                        "profit_growth": [0.345],
                    }
                )

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "AkshareProvider", EmptyAkshareProvider), patch.object(
                    data_provider, "TushareProvider", StubTushareProvider
                ), patch.dict(
                    "os.environ",
                    {"DATA_PROVIDER_ORDER": "akshare", "TUSHARE_TOKEN": "token-for-test"},
                    clear=False,
                ):
                    fundamentals = get_fundamental_features(["000001"], "2024-01-01", "2024-02-01")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertAlmostEqual(fundamentals.loc[0, "roe"], 0.123)
        self.assertAlmostEqual(fundamentals.loc[0, "revenue_growth"], 0.234)
        self.assertAlmostEqual(fundamentals.loc[0, "profit_growth"], 0.345)
        self.assertEqual(fundamentals.attrs["source_status"]["source"], "Tushare")

    def test_fundamental_features_records_field_level_status(self):
        class StubAkshareProvider:
            name = "AKShare"

            def get_fundamental_snapshot(self, symbols, end_date):
                return pd.DataFrame(
                    {
                        "date": [pd.Timestamp(end_date)],
                        "symbol": ["000001"],
                        "pe_ttm": [0.0],
                        "pb": [1.2],
                        "industry_valuation_percentile": [0.5],
                    }
                )

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "AkshareProvider", StubAkshareProvider), patch.dict(
                    "os.environ", {"DATA_PROVIDER_ORDER": "akshare", "TUSHARE_TOKEN": ""}, clear=False
                ):
                    fundamentals = get_fundamental_features(["000001"], "2024-01-01", "2024-02-01")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        field_status = fundamentals.attrs["factor_field_status"]
        self.assertFalse(field_status["pe_ttm"]["used_neutral_value"])
        self.assertFalse(field_status["pb"]["used_neutral_value"])
        self.assertTrue(field_status["roe"]["used_neutral_value"])
        self.assertEqual(field_status["pe_ttm"]["source"], "AKShare")

    def test_fundamental_features_prefers_ifind_snapshot_when_configured(self):
        class StubIfindProvider:
            name = "同花顺iFinD"

            def get_fundamental_snapshot(self, symbols, end_date):
                return pd.DataFrame(
                    {
                        "date": [pd.Timestamp(end_date)],
                        "symbol": ["000001"],
                        "pe_ttm": [12.3],
                        "pb": [1.7],
                        "industry_valuation_percentile": [0.42],
                    }
                )

        class EmptyAkshareProvider:
            name = "AKShare"

            def get_fundamental_snapshot(self, symbols, end_date):
                return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "IfindProvider", StubIfindProvider, create=True), patch.object(
                    data_provider, "AkshareProvider", EmptyAkshareProvider
                ), patch.dict(
                    "os.environ",
                    {"DATA_PROVIDER_ORDER": "ifind,akshare", "TUSHARE_TOKEN": ""},
                    clear=False,
                ):
                    fundamentals = get_fundamental_features(["000001"], "2024-01-01", "2024-02-01")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertAlmostEqual(fundamentals.loc[0, "pe_ttm"], 12.3)
        self.assertAlmostEqual(fundamentals.loc[0, "pb"], 1.7)
        self.assertIn("同花顺iFinD", fundamentals.attrs["source_status"]["source"])

    def test_fundamental_features_without_tushare_token_returns_neutral_status(self):
        class EmptyAkshareProvider:
            name = "AKShare"

            def get_fundamental_snapshot(self, symbols, end_date):
                return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)

        with tempfile.TemporaryDirectory() as temp_dir:
            original_cache_dir = data_provider.CACHE_DIR
            data_provider.CACHE_DIR = Path(temp_dir)
            try:
                with patch.object(data_provider, "AkshareProvider", EmptyAkshareProvider), patch.dict(
                    "os.environ", {"DATA_PROVIDER_ORDER": "akshare", "TUSHARE_TOKEN": ""}, clear=False
                ):
                    fundamentals = get_fundamental_features(["000001"], "2024-01-01", "2024-02-01")
            finally:
                data_provider.CACHE_DIR = original_cache_dir

        self.assertEqual(fundamentals.loc[0, "industry_valuation_percentile"], 0.5)
        self.assertEqual(fundamentals.attrs["source_status"]["source"], "中性值")
        self.assertTrue(fundamentals.attrs["source_status"]["used_neutral_value"])


if __name__ == "__main__":
    unittest.main()
