import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from quant_dashboard.crawler import CrawlConfig, crawl_market_data, normalize_symbol_list


class FakeProvider:
    def get_spot_quotes(self):
        return pd.DataFrame(
            {
                "symbol": ["000001"],
                "name": ["平安银行"],
                "latest_price": [10.5],
            }
        )

    def get_market_indices(self, start_date, end_date):
        return pd.DataFrame(
            {
                "date": pd.date_range(start_date, periods=2, freq="D"),
                "index_symbol": ["sh000001", "sh000001"],
                "index_name": ["上证指数", "上证指数"],
                "close": [3000, 3010],
            }
        )

    def get_stock_history(self, symbol, start_date, end_date):
        return pd.DataFrame(
            {
                "date": pd.date_range(start_date, periods=2, freq="D"),
                "symbol": [symbol, symbol],
                "open": [10.0, 10.2],
                "high": [10.3, 10.5],
                "low": [9.9, 10.1],
                "close": [10.2, 10.4],
                "volume": [10000, 12000],
            }
        )

    def get_fund_flow(self, symbol):
        return pd.DataFrame(
            {
                "date": pd.date_range("2024-01-01", periods=2, freq="D"),
                "symbol": [symbol, symbol],
                "main_net_inflow": [1000, -500],
            }
        )


class PartiallyFailingProvider(FakeProvider):
    def get_spot_quotes(self):
        raise RuntimeError("spot endpoint unavailable")

    def get_market_indices(self, start_date, end_date):
        raise RuntimeError("index endpoint unavailable")


class CrawlerTest(unittest.TestCase):
    def test_normalize_symbol_list_strips_noise_and_deduplicates(self):
        symbols = normalize_symbol_list(["000001", "sh600519", "000001", " 300750 "])

        self.assertEqual(symbols, ["000001", "600519", "300750"])

    def test_crawl_market_data_writes_required_csv_files_and_manifest(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = CrawlConfig(
                symbols=["000001", "600519"],
                start_date="2024-01-01",
                end_date="2024-01-10",
                output_dir=Path(temp_dir),
                delay_seconds=0,
            )

            result = crawl_market_data(config, provider=FakeProvider())

            self.assertTrue((Path(temp_dir) / "spot_quotes.csv").exists())
            self.assertTrue((Path(temp_dir) / "market_indices.csv").exists())
            self.assertTrue((Path(temp_dir) / "stock_history" / "000001.csv").exists())
            self.assertTrue((Path(temp_dir) / "stock_history" / "600519.csv").exists())
            self.assertTrue((Path(temp_dir) / "fund_flow" / "000001.csv").exists())
            self.assertEqual(result.symbols_ok, ["000001", "600519"])
            self.assertEqual(result.symbols_failed, {})

            manifest = json.loads((Path(temp_dir) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["symbols_ok"], ["000001", "600519"])
            self.assertEqual(manifest["files"]["spot_quotes"], "spot_quotes.csv")
            self.assertEqual(manifest["files"]["stock_history"]["000001"], "stock_history/000001.csv")

    def test_crawl_market_data_records_global_dataset_errors_and_continues(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = CrawlConfig(
                symbols=["000001"],
                start_date="2024-01-01",
                end_date="2024-01-10",
                output_dir=Path(temp_dir),
                delay_seconds=0,
                retries=0,
            )

            result = crawl_market_data(config, provider=PartiallyFailingProvider())

            self.assertEqual(result.symbols_ok, ["000001"])
            self.assertTrue((Path(temp_dir) / "stock_history" / "000001.csv").exists())
            manifest = json.loads((Path(temp_dir) / "manifest.json").read_text(encoding="utf-8"))
            self.assertIn("ERROR: spot endpoint unavailable", manifest["files"]["spot_quotes"])
            self.assertIn("ERROR: index endpoint unavailable", manifest["files"]["market_indices"])


if __name__ == "__main__":
    unittest.main()
