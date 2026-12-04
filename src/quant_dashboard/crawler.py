from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import pandas as pd

from . import data_provider


@dataclass
class CrawlConfig:
    symbols: List[str]
    start_date: str
    end_date: str
    output_dir: Path
    include_fund_flow: bool = True
    delay_seconds: float = 0.3
    retries: int = 2


@dataclass
class CrawlResult:
    output_dir: Path
    symbols_ok: List[str]
    symbols_failed: Dict[str, str]
    files: Dict[str, object]


def normalize_symbol_list(symbols: Iterable[str]) -> List[str]:
    normalized = []
    for symbol in symbols:
        digits = re.sub(r"\D", "", str(symbol))
        if not digits:
            continue
        code = digits.zfill(6)[-6:]
        if code not in normalized:
            normalized.append(code)
    return normalized


def _write_csv(df: pd.DataFrame, path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path.as_posix()


def _relative(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _retry_fetch(label: str, retries: int, delay_seconds: float, fetcher):
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            return fetcher()
        except Exception as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(delay_seconds * (attempt + 1))
    raise RuntimeError(f"{label} failed after {retries + 1} attempts: {last_error}") from last_error


def _error_text(exc: Exception) -> str:
    root = exc
    while getattr(root, "__cause__", None) is not None:
        root = root.__cause__
    return str(root)


def crawl_market_data(config: CrawlConfig, provider=data_provider) -> CrawlResult:
    """Fetch and persist the raw datasets required by the dashboard."""
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    symbols = normalize_symbol_list(config.symbols)
    if not symbols:
        raise ValueError("At least one valid stock symbol is required.")

    files: Dict[str, object] = {"stock_history": {}, "fund_flow": {}}
    symbols_ok: List[str] = []
    symbols_failed: Dict[str, str] = {}

    try:
        spot_quotes = _retry_fetch(
            "spot_quotes",
            config.retries,
            config.delay_seconds,
            lambda: provider.get_spot_quotes(),
        )
        spot_path = output_dir / "spot_quotes.csv"
        _write_csv(spot_quotes, spot_path)
        files["spot_quotes"] = _relative(spot_path, output_dir)
    except Exception as exc:
        files["spot_quotes"] = f"ERROR: {_error_text(exc)}"

    try:
        market_indices = _retry_fetch(
            "market_indices",
            config.retries,
            config.delay_seconds,
            lambda: provider.get_market_indices(config.start_date, config.end_date),
        )
        index_path = output_dir / "market_indices.csv"
        _write_csv(market_indices, index_path)
        files["market_indices"] = _relative(index_path, output_dir)
    except Exception as exc:
        files["market_indices"] = f"ERROR: {_error_text(exc)}"

    for symbol in symbols:
        try:
            history = _retry_fetch(
                f"stock_history:{symbol}",
                config.retries,
                config.delay_seconds,
                lambda symbol=symbol: provider.get_stock_history(symbol, config.start_date, config.end_date),
            )
            history_path = output_dir / "stock_history" / f"{symbol}.csv"
            _write_csv(history, history_path)
            files["stock_history"][symbol] = _relative(history_path, output_dir)

            if config.include_fund_flow:
                try:
                    fund_flow = _retry_fetch(
                        f"fund_flow:{symbol}",
                        config.retries,
                        config.delay_seconds,
                        lambda symbol=symbol: provider.get_fund_flow(symbol),
                    )
                    fund_path = output_dir / "fund_flow" / f"{symbol}.csv"
                    _write_csv(fund_flow, fund_path)
                    files["fund_flow"][symbol] = _relative(fund_path, output_dir)
                except Exception as exc:
                    files["fund_flow"][symbol] = f"ERROR: {_error_text(exc)}"

            symbols_ok.append(symbol)
        except Exception as exc:
            symbols_failed[symbol] = _error_text(exc)
        finally:
            if config.delay_seconds > 0:
                time.sleep(config.delay_seconds)

    manifest = {
        "start_date": config.start_date,
        "end_date": config.end_date,
        "symbols": symbols,
        "symbols_ok": symbols_ok,
        "symbols_failed": symbols_failed,
        "include_fund_flow": config.include_fund_flow,
        "files": files,
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    files["manifest"] = _relative(manifest_path, output_dir)
    return CrawlResult(output_dir=output_dir, symbols_ok=symbols_ok, symbols_failed=symbols_failed, files=files)


class SampleProvider:
    """Provider for smoke testing the crawler without external network access."""

    def get_spot_quotes(self):
        rows = []
        for symbol, name in data_provider.SAMPLE_NAMES.items():
            rows.append({"symbol": symbol, "name": name, "latest_price": 0.0})
        return pd.DataFrame(rows)

    def get_market_indices(self, start_date, end_date):
        return data_provider.generate_sample_market_indices(start_date, end_date)

    def get_stock_history(self, symbol, start_date, end_date):
        return data_provider.generate_sample_stock_history(symbol, start_date, end_date)

    def get_fund_flow(self, symbol):
        history = data_provider.generate_sample_stock_history(symbol, "2024-01-01", "2024-02-15")
        return pd.DataFrame(
            {
                "date": history["date"],
                "symbol": history["symbol"],
                "main_net_inflow": (history["close"].pct_change().fillna(0) * history["amount"]).round(2),
            }
        )


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Fetch A-share market data used by the quant dashboard.")
    parser.add_argument("--symbols", required=True, help="Comma-separated A-share symbols, e.g. 000001,600519")
    parser.add_argument("--start-date", required=True, help="Start date, e.g. 2025-01-01")
    parser.add_argument("--end-date", required=True, help="End date, e.g. 2026-06-13")
    parser.add_argument("--output-dir", default="data/raw", help="Directory where CSV files are written")
    parser.add_argument("--delay-seconds", type=float, default=0.3, help="Delay between symbol requests")
    parser.add_argument("--retries", type=int, default=2, help="Retry count for each dataset")
    parser.add_argument("--no-fund-flow", action="store_true", help="Skip per-symbol fund flow data")
    parser.add_argument("--sample", action="store_true", help="Use deterministic sample data instead of network")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    provider = SampleProvider() if args.sample else data_provider
    config = CrawlConfig(
        symbols=normalize_symbol_list(args.symbols.split(",")),
        start_date=args.start_date,
        end_date=args.end_date,
        output_dir=Path(args.output_dir),
        include_fund_flow=not args.no_fund_flow,
        delay_seconds=args.delay_seconds,
        retries=args.retries,
    )
    result = crawl_market_data(config, provider=provider)
    print(json.dumps({"output_dir": result.output_dir.as_posix(), "symbols_ok": result.symbols_ok, "symbols_failed": result.symbols_failed}, ensure_ascii=False, indent=2))
    global_failed = any(isinstance(value, str) and value.startswith("ERROR:") for value in result.files.values())
    return 1 if result.symbols_failed or global_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
