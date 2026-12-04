from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.daily_recommendation import (
    DailyRecommendationService,
    MarketDataStore,
    apply_daily_recommendation_filters,
    backfill_full_market_history,
    generate_daily_recommendation,
    run_backfill_cli,
    run_generate_cli,
    run_update_cli,
    score_daily_candidates,
    update_daily_market_history,
)


def history(symbol: str, start: str = "2026-05-01", days: int = 22, drift: float = 0.01, amount: float = 120000000):
    dates = pd.bdate_range(start, periods=days)
    base = 10.0
    rows = []
    for index, date in enumerate(dates):
        close = base * (1 + drift) ** index
        open_price = close * 0.995
        rows.append(
            {
                "date": date,
                "symbol": symbol,
                "open": open_price,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": 1000000 + index * 1000,
                "amount": amount,
                "pct_change": drift * 100,
                "turnover_rate": 1.2,
            }
        )
    return pd.DataFrame(rows)


class FakeProvider:
    def __init__(self, spot: pd.DataFrame, histories: dict[str, pd.DataFrame], failures: set[str] | None = None):
        self.spot = spot
        self.histories = histories
        self.failures = failures or set()
        self.history_calls = []

    def get_spot_quotes(self):
        return self.spot.copy()

    def get_stock_history(self, symbol, start_date, end_date, adjust="qfq"):
        normalized = str(symbol).zfill(6)[-6:]
        self.history_calls.append((normalized, str(pd.to_datetime(start_date).date()), str(pd.to_datetime(end_date).date())))
        if normalized in self.failures:
            raise RuntimeError(f"{normalized} unavailable")
        frame = self.histories.get(normalized, pd.DataFrame()).copy()
        if frame.empty:
            return frame
        frame["date"] = pd.to_datetime(frame["date"])
        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)
        return frame[(frame["date"] >= start) & (frame["date"] <= end)].copy()


class DailyRecommendationTest(unittest.TestCase):
    def test_store_initializes_schema_and_upserts_unique_rows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)

            spot = pd.DataFrame(
                {
                    "symbol": ["000001", "000001"],
                    "name": ["平安银行", "平安银行更新"],
                    "latest_price": [12.0, 12.5],
                    "amount": [120000000, 130000000],
                }
            )
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001", days=2))
            store.upsert_history("000001", history("000001", days=2, drift=0.02))

            universe = store.get_universe(active_only=False)
            stored_history = store.get_history("000001")

            self.assertEqual(len(universe), 1)
            self.assertEqual(universe.iloc[0]["name"], "平安银行更新")
            self.assertEqual(len(stored_history), 2)
            self.assertIn("trade_date", stored_history.columns)

    def test_backfill_writes_universe_history_and_records_partial_failures(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            spot = pd.DataFrame(
                {
                    "symbol": ["000001", "600519", "000002"],
                    "name": ["平安银行", "贵州茅台", "万科A"],
                    "amount": [120000000, 150000000, 90000000],
                    "latest_price": [12.0, 1800.0, 8.0],
                }
            )
            provider = FakeProvider(
                spot,
                {"000001": history("000001"), "600519": history("600519")},
                failures={"000002"},
            )

            summary = backfill_full_market_history(db_path, provider, "2026-05-01", "2026-06-15")
            store = MarketDataStore(db_path)

            self.assertEqual(summary["universe_count"], 3)
            self.assertEqual(summary["success_count"], 2)
            self.assertEqual(summary["failed_count"], 1)
            self.assertEqual(summary["status"], "PARTIAL_SUCCESS")
            self.assertEqual(len(store.get_history("000001")), 22)
            latest_run = store.latest_sync_run()
            self.assertIn("000002", latest_run["failures_json"])
            self.assertIn("待重试", latest_run["message"])

    def test_incremental_update_only_adds_missing_dates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"], "amount": [120000000]})
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001", days=20))
            provider = FakeProvider(spot, {"000001": history("000001", days=22)})

            summary = update_daily_market_history(db_path, provider, "2026-06-15")

            self.assertEqual(summary["success_count"], 1)
            self.assertEqual(len(store.get_history("000001")), 22)
            self.assertEqual(len(provider.history_calls), 1)
            self.assertEqual(store.latest_sync_run()["sync_type"], "incremental")

    def test_sync_run_snapshot_exposes_progress_symbol_status_and_retry_counts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            spot = pd.DataFrame(
                {
                    "symbol": ["000001", "600519", "000002"],
                    "name": ["平安银行", "贵州茅台", "万科A"],
                    "amount": [120000000, 150000000, 90000000],
                    "latest_price": [12.0, 1800.0, 8.0],
                }
            )
            provider = FakeProvider(
                spot,
                {"000001": history("000001"), "600519": history("600519")},
                failures={"000002"},
            )

            summary = backfill_full_market_history(
                db_path,
                provider,
                "2026-05-01",
                "2026-06-15",
                max_workers=2,
                retry_attempts=3,
            )
            snapshot = MarketDataStore(db_path).get_market_sync_snapshot(limit=10)
            statuses = {row["symbol"]: row for row in snapshot["symbol_statuses"]}

            self.assertEqual(summary["status"], "PARTIAL_SUCCESS")
            self.assertEqual(summary["progress_percent"], 66.67)
            self.assertEqual(snapshot["progress_percent"], 66.67)
            self.assertEqual(snapshot["latest_run"]["retry_count"], 3)
            self.assertEqual(statuses["000001"]["status"], "SUCCESS")
            self.assertEqual(statuses["000002"]["status"], "FAILED")
            self.assertEqual(statuses["000002"]["retry_count"], 3)
            self.assertIn("unavailable", statuses["000002"]["error_reason"])
            self.assertEqual(len(snapshot["failures"]), 1)

    def test_backfill_resume_skips_existing_complete_symbol_range(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"], "amount": [120000000]})
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001", start="2026-05-01", days=22))
            provider = FakeProvider(spot, {"000001": history("000001", start="2026-05-01", days=22)})

            summary = backfill_full_market_history(
                db_path,
                provider,
                "2026-05-01",
                "2026-05-29",
                max_workers=1,
                resume=True,
            )
            snapshot = MarketDataStore(db_path).get_market_sync_snapshot(limit=10)

            self.assertEqual(summary["skipped_count"], 1)
            self.assertEqual(summary["progress_percent"], 100.0)
            self.assertEqual(len(provider.history_calls), 0)
            self.assertEqual(snapshot["symbol_statuses"][0]["status"], "SKIPPED")

    def test_cli_fixture_outputs_sync_and_recommendation_without_real_provider(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "daily.sqlite3")

            backfill = run_backfill_cli(
                [
                    "--db-path",
                    db_path,
                    "--start-date",
                    "2026-05-01",
                    "--end-date",
                    "2026-06-15",
                    "--fixture",
                    "--max-workers",
                    "2",
                    "--retry-attempts",
                    "2",
                ]
            )
            update = run_update_cli(
                [
                    "--db-path",
                    db_path,
                    "--as-of-date",
                    "2026-06-15",
                    "--fixture",
                    "--max-workers",
                    "2",
                    "--retry-attempts",
                    "2",
                ]
            )
            generated = run_generate_cli(["--db-path", db_path, "--recommendation-date", "2026-06-15"])

            self.assertIn(backfill["status"], {"SUCCESS", "PARTIAL_SUCCESS"})
            self.assertIn("progress_percent", backfill)
            self.assertIn(update["status"], {"SUCCESS", "PARTIAL_SUCCESS"})
            self.assertIn("progress_percent", update)
            self.assertEqual(generated["status"], "READY")
            self.assertEqual(generated["symbol"], "000001")
            self.assertEqual(generated["name"], "平安银行")

    def test_generate_uses_incremental_run_when_backfill_and_update_share_timestamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"], "amount": [120000000]})
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001", start="2026-05-01", days=22))
            same_second = "2026-06-15T17:30:00"
            store.record_sync_run(
                "backfill",
                "2026-05-01",
                "2026-06-14",
                "SUCCESS",
                1,
                1,
                0,
                [],
                started_at=same_second,
                finished_at=same_second,
            )
            store.record_sync_run(
                "incremental",
                "2026-06-15",
                "2026-06-15",
                "SUCCESS",
                1,
                1,
                0,
                [],
                started_at=same_second,
                finished_at=same_second,
            )

            latest = store.latest_sync_run()
            result = generate_daily_recommendation(db_path, "2026-06-15")

            self.assertEqual(latest["sync_type"], "incremental")
            self.assertEqual(result["status"], "READY")
            self.assertNotEqual(result.get("reason_code"), "DATA_NOT_UPDATED")

    def test_generates_single_top_pick_from_recent_month_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame(
                {
                    "symbol": ["000001", "600519", "000002"],
                    "name": ["平安银行", "贵州茅台", "万科A"],
                    "amount": [120000000, 160000000, 90000000],
                    "latest_price": [12.0, 1800.0, 8.0],
                }
            )
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001", drift=0.012))
            store.upsert_history("600519", history("600519", drift=0.004))
            store.upsert_history("000002", history("000002", drift=-0.006))

            result = generate_daily_recommendation(db_path, "2026-06-15")
            latest = DailyRecommendationService(db_path).get_latest_daily_recommendation()

            self.assertEqual(result["status"], "READY")
            self.assertEqual(result["symbol"], "000001")
            self.assertEqual(latest["symbol"], "000001")
            self.assertIn("趋势", result["reason"])
            self.assertIn("成交量/流动性", result["reason"])
            self.assertIn("波动风险", result["reason"])
            self.assertIn("收益回撤", result["reason"])
            self.assertGreater(result["score"], 0)
            self.assertIn("daily_score", result)
            self.assertIn("trend_score", result)
            self.assertIn("liquidity_score", result)
            self.assertIn("risk_score", result)
            self.assertIn("momentum_score", result)
            self.assertEqual(result["payload"]["top_candidates"][0]["symbol"], "000001")

    def test_filters_excluded_board_low_liquidity_and_short_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame(
                {
                    "symbol": ["300001", "688001", "000001", "600519"],
                    "name": ["创业样本", "科创样本", "低流动", "短历史"],
                    "amount": [200000000, 200000000, 10000000, 200000000],
                }
            )
            store.upsert_universe(spot)
            for symbol in ["300001", "688001"]:
                store.upsert_history(symbol, history(symbol, drift=0.02, amount=200000000))
            store.upsert_history("000001", history("000001", drift=0.02, amount=10000000))
            store.upsert_history("600519", history("600519", days=10, drift=0.02, amount=200000000))

            result = generate_daily_recommendation(db_path, "2026-06-15")

            self.assertEqual(result["status"], "NO_RECOMMENDATION")
            self.assertIn("创业板", result["filter_summary"])
            self.assertIn("科创板", result["filter_summary"])
            self.assertIn("成交额过低", result["filter_summary"])
            self.assertIn("历史不足", result["filter_summary"])

    def test_all_filtered_persists_empty_recommendation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame({"symbol": ["000001"], "name": ["ST样本"], "amount": [120000000], "is_st": [True]})
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001"))

            result = generate_daily_recommendation(db_path, "2026-06-15")
            latest = DailyRecommendationService(db_path).get_latest_daily_recommendation()

            self.assertEqual(result["status"], "NO_RECOMMENDATION")
            self.assertEqual(latest["status"], "NO_RECOMMENDATION")
            self.assertIn("ST", latest["filter_summary"])

    def test_score_daily_candidates_does_not_use_future_data(self):
        spot = pd.DataFrame(
            {
                "symbol": ["000001", "600519"],
                "name": ["平安银行", "贵州茅台"],
                "amount": [120000000, 160000000],
            }
        )
        histories = {
            "000001": history("000001", drift=0.012),
            "600519": history("600519", drift=0.004),
        }
        baseline = score_daily_candidates(spot, histories, "2026-06-15")
        future_row = history("600519", start="2026-06-16", days=1, drift=0.50).assign(
            close=9999.0,
            amount=300000000,
        )
        histories_with_future = {**histories, "600519": pd.concat([histories["600519"], future_row], ignore_index=True)}

        result = score_daily_candidates(spot, histories_with_future, "2026-06-15")

        self.assertEqual(result["symbol"], baseline["symbol"])
        self.assertAlmostEqual(result["daily_score"], baseline["daily_score"], places=6)

    def test_low_top_score_returns_no_recommendation(self):
        spot = pd.DataFrame(
            {
                "symbol": ["000001", "600519"],
                "name": ["平安银行", "贵州茅台"],
                "amount": [120000000, 160000000],
            }
        )
        histories = {
            "000001": history("000001", drift=-0.004, amount=80000000),
            "600519": history("600519", drift=-0.003, amount=90000000),
        }

        result = score_daily_candidates(spot, histories, "2026-06-15")

        self.assertEqual(result["status"], "NO_RECOMMENDATION")
        self.assertEqual(result["reason_code"], "TOP_SCORE_BELOW_THRESHOLD")
        self.assertIn("未达到最低阈值", result["reason"])

    def test_data_not_updated_persists_empty_recommendation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "daily.sqlite3"
            store = MarketDataStore(db_path)
            spot = pd.DataFrame({"symbol": ["000001"], "name": ["平安银行"], "amount": [120000000]})
            store.upsert_universe(spot)
            store.upsert_history("000001", history("000001"))
            store.record_sync_run("incremental", "2026-06-01", "2026-06-01", "SUCCESS", 1, 1, 0, [])

            result = generate_daily_recommendation(db_path, "2026-06-15")
            latest = DailyRecommendationService(db_path).get_latest_daily_recommendation()

            self.assertEqual(result["status"], "NO_RECOMMENDATION")
            self.assertEqual(result["reason_code"], "DATA_NOT_UPDATED")
            self.assertEqual(latest["status"], "NO_RECOMMENDATION")
            self.assertIn("数据未更新", latest["filter_summary"])

    def test_daily_filter_rules_emit_confirmed_reason_codes(self):
        candidates = pd.DataFrame(
            [
                {"symbol": "000001", "name": "主板达标", "board": "主板", "avg_amount_20d": 50000000, "data_quality": 0.45, "effective_trade_days": 18, "risk_score": 45},
                {"symbol": "000002", "name": "低成交额", "board": "主板", "avg_amount_20d": 49999999, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "300001", "name": "创业板", "board": "创业板", "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "688001", "name": "科创板", "board": "科创板", "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "830001", "name": "北交所", "board": "北交所", "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600001", "name": "ST样本", "board": "主板", "is_st": True, "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600002", "name": "退市样本", "board": "主板", "is_delisting_risk": True, "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600003", "name": "停牌", "board": "主板", "is_suspended": True, "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600004", "name": "涨停", "board": "主板", "is_limit_up": True, "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600005", "name": "跌停", "board": "主板", "is_limit_down": True, "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600006", "name": "数据不足", "board": "主板", "avg_amount_20d": 80000000, "data_quality": 0.44, "effective_trade_days": 20, "risk_score": 80},
                {"symbol": "600007", "name": "交易日不足", "board": "主板", "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 17, "risk_score": 80},
                {"symbol": "600008", "name": "风险分不足", "board": "主板", "avg_amount_20d": 80000000, "data_quality": 0.9, "effective_trade_days": 20, "risk_score": 44},
            ]
        )

        filtered, summary = apply_daily_recommendation_filters(candidates, as_of_date="2026-07-01")

        eligible = filtered.set_index("symbol")
        self.assertTrue(bool(eligible.loc["000001", "is_top_pick_eligible"]))
        self.assertIn("LOW_AVG_AMOUNT_20D", eligible.loc["000002", "filter_reasons"])
        self.assertIn("EXCLUDED_BOARD_CHINEXT", eligible.loc["300001", "filter_reasons"])
        self.assertIn("EXCLUDED_BOARD_STAR", eligible.loc["688001", "filter_reasons"])
        self.assertIn("EXCLUDED_BOARD_BSE", eligible.loc["830001", "filter_reasons"])
        self.assertIn("ST_OR_SPECIAL_TREATMENT", eligible.loc["600001", "filter_reasons"])
        self.assertIn("DELISTING_RISK", eligible.loc["600002", "filter_reasons"])
        self.assertIn("SUSPENDED", eligible.loc["600003", "filter_reasons"])
        self.assertIn("LIMIT_UP_CANNOT_BUY", eligible.loc["600004", "filter_reasons"])
        self.assertIn("LIMIT_DOWN_CANNOT_SELL", eligible.loc["600005", "filter_reasons"])
        self.assertIn("INSUFFICIENT_DATA_QUALITY", eligible.loc["600006", "filter_reasons"])
        self.assertIn("INSUFFICIENT_EFFECTIVE_TRADE_DAYS", eligible.loc["600007", "filter_reasons"])
        self.assertIn("LOW_RISK_SCORE_FOR_TOP_PICK", eligible.loc["600008", "filter_reasons"])
        self.assertEqual(summary["reason_counts"]["LOW_AVG_AMOUNT_20D"], 1)
        self.assertIn("仅作量化分析辅助", summary["summary_text"])

    def test_data_source_failure_blocks_new_daily_recommendation(self):
        candidates = pd.DataFrame([{"symbol": "000001", "name": "平安银行", "board": "主板"}])

        filtered, summary = apply_daily_recommendation_filters(candidates, data_source_ok=False, as_of_date="2026-07-01")

        self.assertTrue(filtered.empty)
        self.assertFalse(summary["data_source_ok"])
        self.assertEqual(summary["reason_counts"], {"DATA_SOURCE_FAILED": 1})
        self.assertIn("数据未更新", summary["summary_text"])


if __name__ == "__main__":
    unittest.main()
