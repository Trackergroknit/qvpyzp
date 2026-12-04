# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

import numpy as np
import pandas as pd


CACHE_DIR = Path("data/cache")
CACHE_PART_MAX_LENGTH = 64
DEFAULT_DATA_PROVIDER_ORDER = ["akshare", "eastmoney", "baostock"]
FACTOR_FIELD_STATUS_ATTR = "factor_field_status"

STOCK_HISTORY_COLUMNS = [
    "date",
    "symbol",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "pct_change",
    "turnover_rate",
]

SPOT_QUOTE_COLUMNS = [
    "symbol",
    "name",
    "latest_price",
    "pct_change",
    "volume",
    "amount",
    "turnover_rate",
    "volume_ratio",
    "market_cap",
]

CAPITAL_FLOW_COLUMNS = [
    "date",
    "symbol",
    "main_net_inflow",
    "main_net_inflow_ratio",
    "northbound_net_buy",
    "margin_balance_change",
    "margin_buy_amount",
    "amount_spike",
]

FUNDAMENTAL_COLUMNS = [
    "date",
    "symbol",
    "pe_ttm",
    "pb",
    "roe",
    "revenue_growth",
    "profit_growth",
    "industry_valuation_percentile",
]

POLICY_SENTIMENT_COLUMNS = [
    "date",
    "sentiment_score",
    "policy_sentiment_score",
    "china_policy_sentiment",
    "us_policy_sentiment",
    "europe_policy_sentiment",
    "geopolitical_risk_score",
    "region",
    "affected_industry",
    "topic",
]

SAMPLE_NAMES = {
    "000001": "平安银行",
    "600519": "贵州茅台",
    "300750": "宁德时代",
    "601318": "中国平安",
    "000858": "五粮液",
    "600036": "招商银行",
    "002594": "比亚迪",
    "600900": "长江电力",
    "601398": "工商银行",
    "300059": "东方财富",
}

MAX_DETAILED_FUNDAMENTAL_SYMBOLS = 3
STOCK_HISTORY_RETRY_ATTEMPTS = 2


class DataProviderError(RuntimeError):
    """Raised when a market data source is unavailable or malformed."""


def _load_akshare():
    try:
        import akshare as ak  # type: ignore
    except ImportError as exc:
        raise DataProviderError("AKShare is not installed. Run pip install -r requirements.txt first.") from exc
    return ak


def _normalize_symbol(symbol: object) -> str:
    text = re.sub(r"\D", "", str(symbol))
    return text.zfill(6)[-6:] if text else ""


def _date_token(value: object) -> str:
    return pd.to_datetime(value).strftime("%Y%m%d")


def _cache_path(namespace: str, *parts: object) -> Path:
    safe_parts = [_short_cache_part(part) for part in parts if part is not None]
    filename = "_".join(safe_parts) if safe_parts else "default"
    return CACHE_DIR / namespace / f"{filename}.csv"


def _short_cache_part(part: object, max_length: int = CACHE_PART_MAX_LENGTH) -> str:
    safe = re.sub(r"[^0-9A-Za-z_-]+", "_", str(part)).strip("_")
    if not safe:
        return "empty"
    if len(safe.encode("utf-8")) <= max_length:
        return safe
    digest = hashlib.sha1(safe.encode("utf-8")).hexdigest()[:16]
    prefix_length = max(max_length - len(digest) - 1, 0)
    prefix = safe[:prefix_length].rstrip("_-")
    return f"{prefix}_{digest}" if prefix else digest


def _read_cached(path: Path) -> Optional[pd.DataFrame]:
    if not path.exists():
        return None
    df = pd.read_csv(path)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
    return df


def _write_cached(path: Path, df: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)


def _rename_columns(df: pd.DataFrame, mapping: Dict[str, str]) -> pd.DataFrame:
    normalized = df.rename(columns={source: target for source, target in mapping.items() if source in df.columns}).copy()
    normalized.columns = [str(column).strip() for column in normalized.columns]
    return normalized


def _coerce_numeric(df: pd.DataFrame, columns: Iterable[str]) -> pd.DataFrame:
    for column in columns:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")
    return df


def _normalize_symbols(symbols: Iterable[object]) -> List[str]:
    normalized = []
    for symbol in symbols:
        code = _normalize_symbol(symbol)
        if code and code not in normalized:
            normalized.append(code)
    return normalized


def _numeric_value(value: object) -> float:
    if pd.isna(value):
        return np.nan
    text = str(value).strip().replace(",", "").replace("%", "")
    multiplier = 1.0
    if text.endswith("亿"):
        multiplier = 100000000.0
        text = text[:-1]
    elif text.endswith("万"):
        multiplier = 10000.0
        text = text[:-1]
    try:
        return float(text) * multiplier
    except ValueError:
        return np.nan


def _first_matching_column(columns: Iterable[object], patterns: Iterable[str]) -> Optional[str]:
    names = [str(column) for column in columns]
    for pattern in patterns:
        for name in names:
            if pattern in name:
                return name
    return None


def _as_rate(value: object) -> float:
    numeric = _numeric_value(value)
    if pd.isna(numeric):
        return np.nan
    return numeric / 100 if abs(numeric) > 1.5 else numeric


def normalize_stock_history(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Convert AKShare A-share daily history columns into the dashboard schema."""
    mapping = {
        "日期": "date",
        "股票代码": "symbol",
        "code": "symbol",
        "开盘": "open",
        "最高": "high",
        "最低": "low",
        "收盘": "close",
        "成交量": "volume",
        "成交额": "amount",
        "涨跌幅": "pct_change",
        "pctChg": "pct_change",
        "换手率": "turnover_rate",
        "turnover": "turnover_rate",
        "turn": "turnover_rate",
    }
    df = _rename_columns(raw, mapping)
    if "date" not in df.columns:
        raise DataProviderError("Stock history data is missing the date column.")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["symbol"] = _normalize_symbol(symbol)
    for column in STOCK_HISTORY_COLUMNS:
        if column not in df.columns:
            df[column] = np.nan
    df = _coerce_numeric(
        df,
        ["open", "high", "low", "close", "volume", "amount", "pct_change", "turnover_rate"],
    )
    return df[STOCK_HISTORY_COLUMNS].dropna(subset=["date", "close"]).sort_values("date").reset_index(drop=True)


def normalize_spot_quotes(raw: pd.DataFrame) -> pd.DataFrame:
    """Convert AKShare realtime quote columns into recommendation-list fields."""
    mapping = {
        "代码": "symbol",
        "名称": "name",
        "最新价": "latest_price",
        "涨跌幅": "pct_change",
        "成交量": "volume",
        "成交额": "amount",
        "换手率": "turnover_rate",
        "量比": "volume_ratio",
        "总市值": "market_cap",
    }
    df = _rename_columns(raw, mapping)
    for column in SPOT_QUOTE_COLUMNS:
        if column not in df.columns:
            df[column] = np.nan
    df["symbol"] = df["symbol"].map(_normalize_symbol)
    df["name"] = df["name"].fillna(df["symbol"])
    df = _coerce_numeric(
        df,
        ["latest_price", "pct_change", "volume", "amount", "turnover_rate", "volume_ratio", "market_cap"],
    )
    return df[SPOT_QUOTE_COLUMNS].dropna(subset=["symbol"]).reset_index(drop=True)


def normalize_stock_names(raw: pd.DataFrame) -> pd.DataFrame:
    """Convert AKShare stock code/name tables into a simple symbol-name map."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["symbol", "name"])

    df = raw.copy()
    symbol_column = None
    name_column = None
    for column in df.columns:
        column_text = str(column).strip()
        column_lower = column_text.lower()
        if symbol_column is None and (column_lower in {"symbol", "code"} or "代码" in column_text):
            symbol_column = column
        if name_column is None and (column_lower == "name" or "名称" in column_text):
            name_column = column
    if symbol_column is None:
        return pd.DataFrame(columns=["symbol", "name"])

    normalized = pd.DataFrame({"symbol": df[symbol_column].map(_normalize_symbol)})
    if name_column is not None:
        normalized["name"] = df[name_column].astype(str).str.strip()
        normalized.loc[normalized["name"].isin(["", "nan", "None"]), "name"] = normalized["symbol"]
    else:
        normalized["name"] = normalized["symbol"]
    normalized = normalized[normalized["symbol"].ne("")]
    return normalized[["symbol", "name"]].drop_duplicates(subset=["symbol"], keep="last").reset_index(drop=True)


def normalize_fund_flow(raw: pd.DataFrame, symbol: str) -> pd.DataFrame:
    mapping = {
        "日期": "date",
        "主力净流入-净额": "main_net_inflow",
        "超大单净流入-净额": "extra_large_net_inflow",
        "大单净流入-净额": "large_net_inflow",
        "中单净流入-净额": "medium_net_inflow",
        "小单净流入-净额": "small_net_inflow",
    }
    df = _rename_columns(raw, mapping)
    if "date" not in df.columns:
        return pd.DataFrame(columns=["date", "symbol", "main_net_inflow", "extra_large_net_inflow", "large_net_inflow"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["symbol"] = _normalize_symbol(symbol)
    numeric_columns = [column for column in df.columns if column.endswith("_inflow")]
    df = _coerce_numeric(df, numeric_columns)
    return df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)


def normalize_index_history(raw: pd.DataFrame, index_symbol: str, index_name: str) -> pd.DataFrame:
    mapping = {
        "日期": "date",
        "开盘": "open",
        "最高": "high",
        "最低": "low",
        "收盘": "close",
        "成交量": "volume",
        "成交额": "amount",
    }
    df = _rename_columns(raw, mapping)
    if "date" not in df.columns and raw.index.name:
        df = df.reset_index().rename(columns={raw.index.name: "date"})
    if "date" not in df.columns:
        raise DataProviderError(f"Index history for {index_name} is missing the date column.")
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df["index_symbol"] = index_symbol
    df["index_name"] = index_name
    for column in ["open", "high", "low", "close", "volume", "amount"]:
        if column not in df.columns:
            df[column] = np.nan
    df = _coerce_numeric(df, ["open", "high", "low", "close", "volume", "amount"])
    return df[["date", "index_symbol", "index_name", "open", "high", "low", "close", "volume", "amount"]].dropna(
        subset=["date", "close"]
    )


POSITIVE_POLICY_KEYWORDS = [
    "降准",
    "降息",
    "宽松",
    "支持",
    "稳增长",
    "减税",
    "补贴",
    "利好",
    "复苏",
    "增持",
    "提振",
]

NEGATIVE_POLICY_KEYWORDS = [
    "加息",
    "关税",
    "制裁",
    "冲突",
    "通胀",
    "紧缩",
    "风险",
    "下滑",
    "压制",
    "打压",
    "禁令",
    "衰退",
]

GEOPOLITICAL_KEYWORDS = ["地缘", "冲突", "战争", "乌克兰", "俄罗斯", "中东", "制裁"]

REGION_KEYWORDS = {
    "中国": ["中国", "央行", "人民银行", "人民币", "A股", "财政", "证监会", "稳增长"],
    "美国": ["美国", "美联储", "美元", "关税", "白宫", "FDA", "SEC"],
    "欧洲": ["欧洲", "欧元", "欧央行", "欧洲央行", "ECB", "欧盟", "乌克兰"],
}

INDUSTRY_KEYWORDS = {
    "银行": ["银行", "信贷", "融资"],
    "出口链": ["出口", "关税", "外贸"],
    "半导体": ["半导体", "芯片", "算力"],
    "新能源": ["新能源", "光伏", "锂电", "电动车"],
    "房地产": ["房地产", "地产", "房贷"],
    "医药": ["医药", "医疗", "创新药"],
    "军工": ["军工", "国防"],
    "消费": ["消费", "零售", "旅游"],
}


def _detect_region(text: str) -> str:
    for region, keywords in REGION_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return region
    return "全球"


def _detect_industry(text: str) -> str:
    matched = [industry for industry, keywords in INDUSTRY_KEYWORDS.items() if any(keyword in text for keyword in keywords)]
    return ",".join(matched) if matched else "全市场"


def _detect_topic(text: str) -> str:
    if any(keyword in text for keyword in ["利率", "加息", "降息", "美联储", "欧央行", "欧洲央行"]):
        return "利率政策"
    if "关税" in text:
        return "关税贸易"
    if any(keyword in text for keyword in GEOPOLITICAL_KEYWORDS):
        return "地缘风险"
    if any(keyword in text for keyword in ["央行", "财政", "稳增长", "降准"]):
        return "宏观政策"
    if any(keyword in text for keyword in ["汇率", "美元", "人民币", "欧元"]):
        return "汇率"
    return "综合新闻"


def _score_policy_text(text: str) -> float:
    positive = sum(1 for keyword in POSITIVE_POLICY_KEYWORDS if keyword in text)
    negative = sum(1 for keyword in NEGATIVE_POLICY_KEYWORDS if keyword in text)
    denominator = max(positive + negative, 1)
    return float(np.clip((positive - negative) / denominator, -1, 1))


def normalize_policy_news_sentiment(raw: pd.DataFrame, start_date: object, end_date: object) -> pd.DataFrame:
    """Convert public policy/news rows into daily structured sentiment factors."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=POLICY_SENTIMENT_COLUMNS)

    frame = raw.copy()
    date_column = _first_matching_column(frame.columns, ["date", "日期", "时间", "发布时间"])
    if date_column:
        frame["date"] = pd.to_datetime(frame[date_column], errors="coerce")
    else:
        frame["date"] = pd.to_datetime(end_date)
    frame["date"] = frame["date"].fillna(pd.to_datetime(end_date)).dt.normalize()

    text_columns = [
        column
        for column in frame.columns
        if str(column).lower() in {"title", "content", "summary"}
        or any(token in str(column) for token in ["标题", "内容", "摘要", "新闻"])
    ]
    if not text_columns:
        text_columns = [column for column in frame.columns if frame[column].dtype == object]

    rows = []
    start = pd.to_datetime(start_date)
    end = pd.to_datetime(end_date)
    for _, row in frame.iterrows():
        date_value = row["date"]
        if pd.isna(date_value) or date_value < start.normalize() or date_value > end.normalize():
            continue
        text = " ".join(str(row.get(column, "")) for column in text_columns)
        score = _score_policy_text(text)
        rows.append(
            {
                "date": date_value,
                "sentiment_score": score,
                "region": _detect_region(text),
                "affected_industry": _detect_industry(text),
                "topic": _detect_topic(text),
                "geopolitical_risk_score": 1.0 if any(keyword in text for keyword in GEOPOLITICAL_KEYWORDS) else 0.0,
            }
        )

    if not rows:
        return pd.DataFrame(columns=POLICY_SENTIMENT_COLUMNS)

    article_frame = pd.DataFrame(rows)
    daily_rows = []
    for day, group in article_frame.groupby("date", sort=True):
        region_scores = {}
        for region in ["中国", "美国", "欧洲"]:
            region_group = group[group["region"].eq(region)]
            region_scores[region] = float(region_group["sentiment_score"].mean()) if not region_group.empty else 0.0
        daily_rows.append(
            {
                "date": day,
                "sentiment_score": float(group["sentiment_score"].mean()),
                "policy_sentiment_score": float(group["sentiment_score"].mean()),
                "china_policy_sentiment": region_scores["中国"],
                "us_policy_sentiment": region_scores["美国"],
                "europe_policy_sentiment": region_scores["欧洲"],
                "geopolitical_risk_score": float(group["geopolitical_risk_score"].max()),
                "region": ",".join(sorted(set(group["region"]))),
                "affected_industry": ",".join(sorted(set(group["affected_industry"]))),
                "topic": ",".join(sorted(set(group["topic"]))),
            }
        )
    return pd.DataFrame(daily_rows).reindex(columns=POLICY_SENTIMENT_COLUMNS)


def _cached_fetch(path: Path, fetcher: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    cached = _read_cached(path)
    if cached is not None:
        return cached
    try:
        fetched = fetcher()
    except Exception as exc:
        cached = _read_cached(path)
        if cached is not None:
            return cached
        raise DataProviderError(str(exc)) from exc
    _write_cached(path, fetched)
    return fetched


def _market_prefixed_symbol(symbol: str) -> str:
    symbol = _normalize_symbol(symbol)
    if symbol.startswith("6"):
        return f"sh{symbol}"
    if symbol.startswith(("4", "8")):
        return f"bj{symbol}"
    return f"sz{symbol}"


def _normalize_non_empty_history(raw: pd.DataFrame, symbol: str, source_name: str) -> pd.DataFrame:
    normalized = normalize_stock_history(raw, symbol)
    if normalized.empty:
        raise DataProviderError(f"{source_name} returned empty stock history for {symbol}.")
    return normalized


def _call_with_retries(fetcher: Callable[[], pd.DataFrame], source_name: str, retry_attempts: int) -> pd.DataFrame:
    attempts = max(int(retry_attempts or 1), 1)
    last_error: Optional[Exception] = None
    for _ in range(attempts):
        try:
            return fetcher()
        except Exception as exc:
            last_error = exc
    raise DataProviderError(f"{source_name} failed after {attempts} attempt(s): {last_error}") from last_error


def _source_status(
    source: str,
    fallback_reason: str = "",
    used_cache: bool = False,
    used_neutral_value: bool = False,
) -> dict:
    return {
        "source": source,
        "fallback_reason": fallback_reason,
        "used_cache": bool(used_cache),
        "used_neutral_value": bool(used_neutral_value),
    }


def _field_status(source: str, fallback_reason: str = "", used_cache: bool = False, used_neutral_value: bool = False) -> dict:
    return _source_status(source, fallback_reason, used_cache=used_cache, used_neutral_value=used_neutral_value)


def _with_source_status(
    frame: pd.DataFrame,
    source: str,
    fallback_reason: str = "",
    used_cache: bool = False,
    used_neutral_value: bool = False,
    warnings: Optional[List[str]] = None,
    field_status: Optional[Dict[str, dict]] = None,
) -> pd.DataFrame:
    frame.attrs["source_status"] = _source_status(source, fallback_reason, used_cache, used_neutral_value)
    if warnings is not None:
        frame.attrs["warnings"] = sorted(set(str(warning) for warning in warnings if warning))
    if field_status is not None:
        frame.attrs[FACTOR_FIELD_STATUS_ATTR] = field_status
    return frame


def _configured_provider_names(default: Optional[List[str]] = None) -> List[str]:
    raw = os.getenv("DATA_PROVIDER_ORDER", "")
    names = [part.strip().lower() for part in raw.split(",") if part.strip()] if raw else list(default or [])
    if not names:
        names = list(default or DEFAULT_DATA_PROVIDER_ORDER)
    deduped = []
    for name in names:
        if name not in deduped:
            deduped.append(name)
    return deduped


def _load_baostock():
    try:
        import baostock as bs  # type: ignore
    except ImportError as exc:
        raise DataProviderError("BaoStock is not installed. Install baostock to enable this fallback source.") from exc
    return bs


def _load_tushare():
    try:
        import tushare as ts  # type: ignore
    except ImportError as exc:
        raise DataProviderError("Tushare is not installed. Install tushare to enable token-based fundamentals.") from exc
    return ts


def _load_ifind():
    try:
        import iFinDPy as ifind  # type: ignore
    except ImportError as exc:
        raise DataProviderError("同花顺 iFinD Python SDK 未安装，已跳过 iFinD 数据源。") from exc
    return ifind


def _provider_display_name(name: str) -> str:
    normalized = str(name).strip().lower()
    if normalized in {"ifind", "ths", "tonghuashun", "同花顺", "同花顺ifind"}:
        return "同花顺iFinD"
    if normalized in {"akshare", "ak"}:
        return "AKShare"
    if normalized in {"eastmoney", "eastmoneydirect", "em", "东财", "东财直连"}:
        return "东财直连"
    if normalized in {"baostock", "bao"}:
        return "BaoStock"
    if normalized in {"tushare", "ts"}:
        return "Tushare"
    return str(name)


def _prefixed_baostock_symbol(symbol: str) -> str:
    symbol = _normalize_symbol(symbol)
    market = "sh" if symbol.startswith("6") else "bj" if symbol.startswith(("4", "8")) else "sz"
    return f"{market}.{symbol}"


def _tushare_symbol(symbol: str) -> str:
    symbol = _normalize_symbol(symbol)
    market = "SH" if symbol.startswith("6") else "BJ" if symbol.startswith(("4", "8")) else "SZ"
    return f"{symbol}.{market}"


def _ifind_symbol(symbol: str) -> str:
    symbol = _normalize_symbol(symbol)
    market = "SH" if symbol.startswith("6") else "BJ" if symbol.startswith(("4", "8")) else "SZ"
    return f"{symbol}.{market}"


def _baostock_result_to_frame(result: object) -> pd.DataFrame:
    fields = list(getattr(result, "fields", []) or [])
    rows = []
    while result.next():
        rows.append(result.get_row_data())
    return pd.DataFrame(rows, columns=fields)


def _ifind_result_to_frame(result: object) -> pd.DataFrame:
    if isinstance(result, pd.DataFrame):
        return result.copy()
    data = getattr(result, "data", None)
    if isinstance(data, pd.DataFrame):
        return data.copy()
    if isinstance(data, list):
        columns = list(getattr(result, "columns", []) or [])
        return pd.DataFrame(data, columns=columns or None)
    if isinstance(result, dict):
        data = result.get("data", result)
        if isinstance(data, pd.DataFrame):
            return data.copy()
        if isinstance(data, list):
            return pd.DataFrame(data)
    raise DataProviderError("iFinD 返回数据格式无法识别。")


class AkshareProvider:
    name = "AKShare"

    def get_stock_history(self, symbol: str, start_date: object, end_date: object, adjust: str = "qfq") -> pd.DataFrame:
        start_token = _date_token(start_date)
        end_token = _date_token(end_date)
        frame = fetch_stock_history_with_fallbacks(_load_akshare(), symbol, start_token, end_token, adjust)
        return _with_source_status(frame, self.name)

    def get_spot_quotes(self) -> pd.DataFrame:
        return _with_source_status(normalize_spot_quotes(_load_akshare().stock_zh_a_spot_em()), self.name)

    def get_stock_names(self) -> pd.DataFrame:
        return _with_source_status(normalize_stock_names(_load_akshare().stock_info_a_code_name()), self.name)

    def get_fund_flow(self, symbol: str) -> pd.DataFrame:
        symbol = _normalize_symbol(symbol)
        ak = _load_akshare()
        market_candidates = ["sh", "沪市"] if symbol.startswith("6") else ["sz", "深市"]
        last_error: Optional[Exception] = None
        for market in market_candidates:
            try:
                frame = normalize_fund_flow(ak.stock_individual_fund_flow(stock=symbol, market=market), symbol)
                return _with_source_status(frame, "AKShare/东财直连")
            except Exception as exc:
                last_error = exc
        raise DataProviderError(f"Fund flow is unavailable for {symbol}: {last_error}")

    def get_fundamental_snapshot(self, symbols: Iterable[str], end_date: object) -> pd.DataFrame:
        normalized_symbols = set(_normalize_symbols(symbols))
        raw_spot = _load_akshare().stock_zh_a_spot_em()
        symbol_column = _first_matching_column(raw_spot.columns, ["代码"])
        pe_column = _first_matching_column(raw_spot.columns, ["市盈率-动态", "市盈率(TTM)", "市盈率"])
        pb_column = _first_matching_column(raw_spot.columns, ["市净率"])
        if symbol_column is None:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime(end_date).normalize(),
                "symbol": raw_spot[symbol_column].map(_normalize_symbol),
                "pe_ttm": raw_spot[pe_column].map(_numeric_value) if pe_column else np.nan,
                "pb": raw_spot[pb_column].map(_numeric_value) if pb_column else np.nan,
            }
        )
        frame = frame[frame["symbol"].isin(normalized_symbols)].copy()
        if frame.empty:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        pe_rank = frame["pe_ttm"].replace(0, np.nan).rank(pct=True)
        frame["industry_valuation_percentile"] = pe_rank.fillna(0.5)
        return _with_source_status(frame, self.name)

    def get_financial_indicators(self, symbols: Iterable[str], start_date: object, end_date: object) -> pd.DataFrame:
        rows = []
        ak = _load_akshare()
        for symbol in _normalize_symbols(symbols):
            raw_indicator = ak.stock_financial_analysis_indicator(
                symbol=symbol,
                start_year=str(pd.to_datetime(start_date).year),
            )
            if raw_indicator is None or raw_indicator.empty:
                continue
            latest = raw_indicator.tail(1).iloc[0]
            roe_column = _first_matching_column(raw_indicator.columns, ["净资产收益率", "ROE"])
            revenue_column = _first_matching_column(raw_indicator.columns, ["主营业务收入增长率", "营业收入同比增长率", "营业收入增长率"])
            profit_column = _first_matching_column(raw_indicator.columns, ["净利润增长率", "净利润同比增长率", "扣非净利润增长率"])
            rows.append(
                {
                    "date": pd.to_datetime(end_date).normalize(),
                    "symbol": symbol,
                    "roe": _as_rate(latest.get(roe_column)) if roe_column else np.nan,
                    "revenue_growth": _as_rate(latest.get(revenue_column)) if revenue_column else np.nan,
                    "profit_growth": _as_rate(latest.get(profit_column)) if profit_column else np.nan,
                }
            )
        frame = pd.DataFrame(rows)
        return _with_source_status(frame, self.name)


class BaostockProvider:
    name = "BaoStock"

    def _with_login(self, callback: Callable[[object], pd.DataFrame]) -> pd.DataFrame:
        bs = _load_baostock()
        login = bs.login()
        if str(getattr(login, "error_code", "0")) != "0":
            raise DataProviderError(f"BaoStock login failed: {getattr(login, 'error_msg', '')}")
        try:
            return callback(bs)
        finally:
            try:
                bs.logout()
            except Exception:
                pass

    def get_stock_history(self, symbol: str, start_date: object, end_date: object, adjust: str = "qfq") -> pd.DataFrame:
        symbol = _normalize_symbol(symbol)
        adjust_flag = "2" if adjust == "qfq" else "1" if adjust == "hfq" else "3"
        fields = "date,code,open,high,low,close,volume,amount,pctChg,turn,peTTM,pbMRQ,isST"

        def fetch(bs: object) -> pd.DataFrame:
            result = bs.query_history_k_data_plus(
                _prefixed_baostock_symbol(symbol),
                fields,
                start_date=pd.to_datetime(start_date).strftime("%Y-%m-%d"),
                end_date=pd.to_datetime(end_date).strftime("%Y-%m-%d"),
                frequency="d",
                adjustflag=adjust_flag,
            )
            if str(getattr(result, "error_code", "0")) != "0":
                raise DataProviderError(f"BaoStock query failed: {getattr(result, 'error_msg', '')}")
            raw = _baostock_result_to_frame(result)
            normalized = normalize_stock_history(raw, symbol)
            if normalized.empty:
                raise DataProviderError(f"BaoStock returned empty stock history for {symbol}.")
            return normalized

        return _with_source_status(self._with_login(fetch), self.name)

    def get_fundamental_snapshot(self, symbols: Iterable[str], end_date: object) -> pd.DataFrame:
        normalized_symbols = _normalize_symbols(symbols)

        def fetch(bs: object) -> pd.DataFrame:
            rows = []
            for symbol in normalized_symbols:
                result = bs.query_history_k_data_plus(
                    _prefixed_baostock_symbol(symbol),
                    "date,code,peTTM,pbMRQ,isST",
                    start_date=(pd.to_datetime(end_date) - pd.Timedelta(days=14)).strftime("%Y-%m-%d"),
                    end_date=pd.to_datetime(end_date).strftime("%Y-%m-%d"),
                    frequency="d",
                    adjustflag="3",
                )
                if str(getattr(result, "error_code", "0")) != "0":
                    continue
                raw = _baostock_result_to_frame(result)
                if raw.empty:
                    continue
                latest = raw.tail(1).iloc[0]
                rows.append(
                    {
                        "date": pd.to_datetime(latest.get("date", end_date)),
                        "symbol": symbol,
                        "pe_ttm": _numeric_value(latest.get("peTTM")),
                        "pb": _numeric_value(latest.get("pbMRQ")),
                    }
                )
            frame = pd.DataFrame(rows)
            if not frame.empty:
                pe_rank = frame["pe_ttm"].replace(0, np.nan).rank(pct=True)
                frame["industry_valuation_percentile"] = pe_rank.fillna(0.5)
            return frame

        return _with_source_status(self._with_login(fetch), self.name)


class EastmoneyDirectProvider:
    name = "东财直连"

    def _request_json(self, url: str) -> dict:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            return json.loads(response.read().decode("utf-8", "ignore"))

    def get_spot_quotes(self) -> pd.DataFrame:
        fields = "f12,f14,f2,f3,f5,f6,f8,f10,f20"
        url = (
            "https://push2.eastmoney.com/api/qt/clist/get"
            "?pn=1&pz=6000&po=1&np=1&fltt=2&invt=2&fid=f3"
            "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
            f"&fields={fields}"
        )
        data = self._request_json(url)
        rows = ((data.get("data") or {}).get("diff") or [])
        raw = pd.DataFrame(rows).rename(
            columns={
                "f12": "代码",
                "f14": "名称",
                "f2": "最新价",
                "f3": "涨跌幅",
                "f5": "成交量",
                "f6": "成交额",
                "f8": "换手率",
                "f10": "量比",
                "f20": "总市值",
            }
        )
        return _with_source_status(normalize_spot_quotes(raw), self.name)

    def get_fundamental_snapshot(self, symbols: Iterable[str], end_date: object) -> pd.DataFrame:
        normalized_symbols = set(_normalize_symbols(symbols))
        fields = "f12,f9,f23"
        url = (
            "https://push2.eastmoney.com/api/qt/clist/get"
            "?pn=1&pz=6000&po=1&np=1&fltt=2&invt=2&fid=f3"
            "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
            f"&fields={fields}"
        )
        data = self._request_json(url)
        rows = ((data.get("data") or {}).get("diff") or [])
        raw = pd.DataFrame(rows)
        if raw.empty or "f12" not in raw.columns:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        frame = pd.DataFrame(
            {
                "date": pd.to_datetime(end_date).normalize(),
                "symbol": raw["f12"].map(_normalize_symbol),
                "pe_ttm": raw.get("f9", pd.Series(dtype=float)).map(_numeric_value),
                "pb": raw.get("f23", pd.Series(dtype=float)).map(_numeric_value),
            }
        )
        frame = frame[frame["symbol"].isin(normalized_symbols)].copy()
        if frame.empty:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        pe_rank = frame["pe_ttm"].replace(0, np.nan).rank(pct=True)
        frame["industry_valuation_percentile"] = pe_rank.fillna(0.5)
        return _with_source_status(frame, self.name)


class IfindProvider:
    name = "同花顺iFinD"

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        module: Optional[object] = None,
    ):
        self.username = username or os.getenv("IFIND_USERNAME") or os.getenv("IFIND_USER") or ""
        self.password = password or os.getenv("IFIND_PASSWORD") or os.getenv("IFIND_PASS") or ""
        if not self.username or not self.password:
            raise DataProviderError("IFIND_USERNAME/IFIND_PASSWORD 未配置。")
        self.ifind = module or _load_ifind()
        self._login()

    def _login(self) -> None:
        login = getattr(self.ifind, "THS_iFinDLogin", None)
        if login is None:
            raise DataProviderError("iFinD SDK 缺少 THS_iFinDLogin。")
        result = login(self.username, self.password)
        if isinstance(result, int) and result != 0:
            raise DataProviderError(f"iFinD 登录失败，错误码：{result}")
        error_code = getattr(result, "errorcode", getattr(result, "error_code", 0))
        try:
            error_code = int(error_code)
        except (TypeError, ValueError):
            error_code = 0
        if error_code != 0:
            message = getattr(result, "errmsg", getattr(result, "error_msg", ""))
            raise DataProviderError(f"iFinD 登录失败：{message or error_code}")

    def _call(self, function_name: str, *args: object) -> pd.DataFrame:
        function = getattr(self.ifind, function_name, None)
        if function is None:
            raise DataProviderError(f"iFinD SDK 缺少 {function_name}。")
        result = function(*args)
        error_code = getattr(result, "errorcode", getattr(result, "error_code", 0))
        try:
            error_code = int(error_code)
        except (TypeError, ValueError):
            error_code = 0
        if error_code != 0:
            message = getattr(result, "errmsg", getattr(result, "error_msg", ""))
            raise DataProviderError(f"iFinD {function_name} 调用失败：{message or error_code}")
        return _ifind_result_to_frame(result)

    def get_stock_history(self, symbol: str, start_date: object, end_date: object, adjust: str = "qfq") -> pd.DataFrame:
        raw = self._call(
            "THS_HQ",
            _ifind_symbol(symbol),
            "open;high;low;close;volume;amount;pct_chg;turnover_ratio",
            "period:D,Fill:Previous",
            pd.to_datetime(start_date).strftime("%Y-%m-%d"),
            pd.to_datetime(end_date).strftime("%Y-%m-%d"),
        )
        renamed = raw.rename(
            columns={
                "time": "date",
                "datetime": "date",
                "thscode": "symbol",
                "ths_code": "symbol",
                "pct_chg": "pct_change",
                "turnover_ratio": "turnover_rate",
            }
        )
        if "date" not in renamed.columns and renamed.index.name:
            renamed = renamed.reset_index().rename(columns={renamed.index.name: "date"})
        normalized = normalize_stock_history(renamed, symbol)
        if normalized.empty:
            raise DataProviderError(f"iFinD returned empty stock history for {_normalize_symbol(symbol)}.")
        return _with_source_status(normalized, self.name)

    def get_fundamental_snapshot(self, symbols: Iterable[str], end_date: object) -> pd.DataFrame:
        normalized_symbols = _normalize_symbols(symbols)
        if not normalized_symbols:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        raw = self._call(
            "THS_BD",
            ",".join(_ifind_symbol(symbol) for symbol in normalized_symbols),
            "ths_pe_ttm_stock;ths_pb_mrq_stock",
            pd.to_datetime(end_date).strftime("%Y-%m-%d"),
        )
        frame = raw.rename(
            columns={
                "thscode": "symbol",
                "ths_code": "symbol",
                "ths_pe_ttm_stock": "pe_ttm",
                "ths_pb_mrq_stock": "pb",
            }
        )
        if "symbol" not in frame.columns:
            frame["symbol"] = normalized_symbols[: len(frame)]
        frame["symbol"] = frame["symbol"].map(_normalize_symbol)
        frame["date"] = pd.to_datetime(end_date).normalize()
        for column in ["pe_ttm", "pb"]:
            if column not in frame.columns:
                frame[column] = np.nan
        frame = frame[frame["symbol"].isin(normalized_symbols)].copy()
        if frame.empty:
            return pd.DataFrame(columns=FUNDAMENTAL_COLUMNS)
        pe_rank = frame["pe_ttm"].replace(0, np.nan).rank(pct=True)
        frame["industry_valuation_percentile"] = pe_rank.fillna(0.5)
        return _with_source_status(frame[["date", "symbol", "pe_ttm", "pb", "industry_valuation_percentile"]], self.name)


class TushareProvider:
    name = "Tushare"

    def __init__(self, token: Optional[str] = None):
        self.token = token or os.getenv("TUSHARE_TOKEN", "")
        if not self.token:
            raise DataProviderError("TUSHARE_TOKEN is not configured.")

    def get_fundamental_features(self, symbols: Iterable[str], start_date: object, end_date: object) -> pd.DataFrame:
        ts = _load_tushare()
        pro = ts.pro_api(self.token)
        rows = []
        for symbol in _normalize_symbols(symbols):
            raw = pro.fina_indicator(
                ts_code=_tushare_symbol(symbol),
                start_date=_date_token(start_date),
                end_date=_date_token(end_date),
            )
            if raw is None or raw.empty:
                continue
            latest = raw.sort_values(raw.columns[0]).tail(1).iloc[0]
            roe_column = _first_matching_column(raw.columns, ["roe_dt", "roe"])
            revenue_column = _first_matching_column(raw.columns, ["q_sales_yoy", "or_yoy", "revenue"])
            profit_column = _first_matching_column(raw.columns, ["q_profit_yoy", "netprofit_yoy", "profit"])
            rows.append(
                {
                    "date": pd.to_datetime(end_date).normalize(),
                    "symbol": symbol,
                    "roe": _as_rate(latest.get(roe_column)) if roe_column else np.nan,
                    "revenue_growth": _as_rate(latest.get(revenue_column)) if revenue_column else np.nan,
                    "profit_growth": _as_rate(latest.get(profit_column)) if profit_column else np.nan,
                }
            )
        return _with_source_status(pd.DataFrame(rows), self.name)


def _provider_for_name(name: str) -> object:
    normalized = name.strip().lower()
    if normalized in {"ifind", "ths", "tonghuashun", "同花顺", "同花顺ifind"}:
        return IfindProvider()
    if normalized in {"akshare", "ak"}:
        return AkshareProvider()
    if normalized in {"eastmoney", "eastmoneydirect", "em", "东财", "东财直连"}:
        return EastmoneyDirectProvider()
    if normalized in {"baostock", "bao"}:
        return BaostockProvider()
    if normalized in {"tushare", "ts"}:
        return TushareProvider()
    raise DataProviderError(f"Unknown data provider: {name}")


def fetch_stock_history_with_fallbacks(
    ak: object,
    symbol: str,
    start_token: str,
    end_token: str,
    adjust: str = "qfq",
    retry_attempts: int = STOCK_HISTORY_RETRY_ATTEMPTS,
) -> pd.DataFrame:
    """Fetch A-share daily history with Eastmoney, Tencent, then Sina fallbacks."""
    symbol = _normalize_symbol(symbol)
    market_symbol = _market_prefixed_symbol(symbol)
    errors = []

    source_fetchers = [
        (
            "Eastmoney",
            lambda: _normalize_non_empty_history(
                ak.stock_zh_a_hist(
                    symbol=symbol,
                    period="daily",
                    start_date=start_token,
                    end_date=end_token,
                    adjust=adjust,
                ),
                symbol,
                "Eastmoney",
            ),
        ),
        (
            "Tencent",
            lambda: _normalize_non_empty_history(
                ak.stock_zh_a_hist_tx(
                    symbol=market_symbol,
                    start_date=start_token,
                    end_date=end_token,
                    adjust=adjust,
                ),
                symbol,
                "Tencent",
            ),
        ),
        (
            "Sina",
            lambda: _normalize_non_empty_history(
                ak.stock_zh_a_daily(
                    symbol=market_symbol,
                    start_date=start_token,
                    end_date=end_token,
                    adjust=adjust,
                ),
                symbol,
                "Sina",
            ),
        ),
    ]

    for source_name, fetcher in source_fetchers:
        try:
            return _call_with_retries(fetcher, source_name, retry_attempts)
        except Exception as exc:
            errors.append(f"{source_name}: {exc}")
    raise DataProviderError(f"All stock history sources failed for {symbol}. " + " | ".join(errors))


def get_stock_history(symbol: str, start_date: object, end_date: object, adjust: str = "qfq") -> pd.DataFrame:
    symbol = _normalize_symbol(symbol)
    start_token = _date_token(start_date)
    end_token = _date_token(end_date)
    path = _cache_path("stock_history", symbol, start_token, end_token, adjust)
    errors = []
    for provider_name in _configured_provider_names(["akshare", "baostock"]):
        if provider_name in {"eastmoney", "eastmoneydirect", "em", "东财", "东财直连", "tushare", "ts"}:
            continue
        provider_label = _provider_display_name(provider_name)
        try:
            provider = _provider_for_name(provider_name)
            provider_label = getattr(provider, "name", provider_label)
            if not hasattr(provider, "get_stock_history"):
                continue
            frame = provider.get_stock_history(symbol, start_date, end_date, adjust)
            normalized = normalize_stock_history(frame, symbol) if not set(STOCK_HISTORY_COLUMNS).issubset(frame.columns) else frame
            if normalized.empty:
                raise DataProviderError(f"{getattr(provider, 'name', provider_name)} returned empty stock history.")
            status = dict(getattr(frame, "attrs", {}).get("source_status", {}))
            source = status.get("source") or getattr(provider, "name", provider_name)
            fallback_parts = [*errors]
            if status.get("fallback_reason"):
                fallback_parts.append(str(status["fallback_reason"]))
            fallback_reason = "；".join(part for part in fallback_parts if part)
            normalized = _with_source_status(normalized, str(source), fallback_reason)
            _write_cached(path, normalized)
            return normalized
        except Exception as exc:
            errors.append(f"{provider_label}：{exc}")

    cached = _read_cached(path)
    if cached is not None and not cached.empty:
        return _with_source_status(cached, "缓存", "；".join(errors), used_cache=True)

    sample = generate_sample_stock_history(symbol, start_date, end_date)
    return _with_source_status(
        sample,
        "示例数据",
        "；".join(errors) or "公开源不可用且无缓存",
        used_neutral_value=True,
        warnings=[f"{symbol} 行情公开源不可用，已使用示例数据"],
    )


def get_spot_quotes() -> pd.DataFrame:
    path = _cache_path("spot_quotes", pd.Timestamp.utcnow().strftime("%Y%m%d"))
    errors = []
    for provider_name in _configured_provider_names(["akshare", "eastmoney"]):
        provider_label = _provider_display_name(provider_name)
        try:
            provider = _provider_for_name(provider_name)
            provider_label = getattr(provider, "name", provider_label)
            if not hasattr(provider, "get_spot_quotes"):
                continue
            frame = provider.get_spot_quotes()
            if frame.empty:
                raise DataProviderError(f"{getattr(provider, 'name', provider_name)} returned empty spot quotes.")
            _write_cached(path, frame)
            return frame
        except Exception as exc:
            errors.append(f"{provider_label}：{exc}")

    cached = _read_cached(path)
    if cached is not None and not cached.empty:
        return _with_source_status(cached, "缓存", "；".join(errors), used_cache=True)

    sample = pd.DataFrame(
        {
            "symbol": list(SAMPLE_NAMES.keys()),
            "name": list(SAMPLE_NAMES.values()),
            "latest_price": np.nan,
            "pct_change": np.nan,
            "volume": np.nan,
            "amount": np.nan,
            "turnover_rate": np.nan,
            "volume_ratio": np.nan,
            "market_cap": np.nan,
        }
    )
    return _with_source_status(sample[SPOT_QUOTE_COLUMNS], "示例数据", "；".join(errors), used_neutral_value=True)


def get_stock_names() -> pd.DataFrame:
    path = _cache_path("stock_names", pd.Timestamp.utcnow().strftime("%Y%m%d"))
    errors = []
    try:
        frame = AkshareProvider().get_stock_names()
        if not frame.empty:
            _write_cached(path, frame)
            return frame
    except Exception as exc:
        errors.append(f"AKShare：{exc}")

    cached = _read_cached(path)
    if cached is not None and not cached.empty:
        return _with_source_status(cached, "缓存", "；".join(errors), used_cache=True)

    sample = pd.DataFrame({"symbol": list(SAMPLE_NAMES.keys()), "name": list(SAMPLE_NAMES.values())})
    return _with_source_status(sample, "示例数据", "；".join(errors), used_neutral_value=True)


def get_fund_flow(symbol: str) -> pd.DataFrame:
    symbol = _normalize_symbol(symbol)
    path = _cache_path("fund_flow", symbol, pd.Timestamp.utcnow().strftime("%Y%m%d"))
    try:
        frame = AkshareProvider().get_fund_flow(symbol)
        _write_cached(path, frame)
        return frame
    except Exception as exc:
        cached = _read_cached(path)
        if cached is not None:
            return _with_source_status(cached, "缓存", f"AKShare/东财直连：{exc}", used_cache=True)
        raise DataProviderError(f"Fund flow is unavailable for {symbol}: {exc}") from exc


def _normalize_northbound_flow(raw: pd.DataFrame, start_date: object, end_date: object) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["date", "northbound_net_buy"])
    df = raw.copy()
    date_column = _first_matching_column(df.columns, ["日期", "date"])
    value_column = _first_matching_column(df.columns, ["当日成交净买额", "净买额", "资金净流入", "净流入"])
    if date_column is None or value_column is None:
        return pd.DataFrame(columns=["date", "northbound_net_buy"])
    df["date"] = pd.to_datetime(df[date_column], errors="coerce")
    df["northbound_net_buy"] = df[value_column].map(_numeric_value)
    mask = (df["date"] >= pd.to_datetime(start_date)) & (df["date"] <= pd.to_datetime(end_date))
    return df.loc[mask, ["date", "northbound_net_buy"]].dropna(subset=["date"]).sort_values("date")


def _normalize_margin_detail(raw: pd.DataFrame, market: str, date_value: pd.Timestamp) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["date", "symbol", "margin_balance", "margin_buy_amount"])
    df = raw.copy()
    symbol_column = _first_matching_column(df.columns, ["证券代码", "股票代码", "标的证券代码", "代码"])
    balance_column = _first_matching_column(df.columns, ["融资余额"])
    buy_column = _first_matching_column(df.columns, ["融资买入额", "融资买入"])
    if symbol_column is None:
        return pd.DataFrame(columns=["date", "symbol", "margin_balance", "margin_buy_amount"])
    df["date"] = date_value.normalize()
    df["symbol"] = df[symbol_column].map(_normalize_symbol)
    df["margin_balance"] = df[balance_column].map(_numeric_value) if balance_column else np.nan
    df["margin_buy_amount"] = df[buy_column].map(_numeric_value) if buy_column else np.nan
    return df[["date", "symbol", "margin_balance", "margin_buy_amount"]].dropna(subset=["symbol"])


def get_capital_flow_features(symbols: Iterable[str], start_date: object, end_date: object) -> pd.DataFrame:
    symbols = _normalize_symbols(symbols)
    start_token = _date_token(start_date)
    end_token = _date_token(end_date)
    path = _cache_path("capital_flow_features", "-".join(symbols), start_token, end_token)

    def fetch() -> pd.DataFrame:
        warnings: List[str] = []
        frames = []
        main_flow_available = False
        for symbol in symbols:
            try:
                history = get_stock_history(symbol, start_date, end_date)
                frame = history[["date", "symbol", "amount"]].copy()
                rolling_amount = frame["amount"].rolling(20, min_periods=2).mean()
                frame["amount_spike"] = frame["amount"] / rolling_amount - 1
                try:
                    fund_flow = get_fund_flow(symbol)
                    if not fund_flow.empty:
                        frame = frame.merge(fund_flow[["date", "symbol", "main_net_inflow"]], on=["date", "symbol"], how="left")
                        main_flow_available = True
                    else:
                        warnings.append(f"{symbol} 主力资金流不可用")
                except Exception as exc:
                    warnings.append(f"{symbol} 主力资金流不可用：{exc}")
                if "main_net_inflow" not in frame.columns:
                    frame["main_net_inflow"] = 0.0
                frame["main_net_inflow"] = pd.to_numeric(frame["main_net_inflow"], errors="coerce").fillna(0.0)
                frame["main_net_inflow_ratio"] = frame["main_net_inflow"] / frame["amount"].replace(0, np.nan)
                frames.append(frame[["date", "symbol", "main_net_inflow", "main_net_inflow_ratio", "amount_spike"]])
            except Exception as exc:
                warnings.append(f"{symbol} 资金面基础数据不可用：{exc}")

        output = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=CAPITAL_FLOW_COLUMNS)

        northbound_available = False
        try:
            ak = _load_akshare()
            northbound = _normalize_northbound_flow(ak.stock_hsgt_hist_em(symbol="北向资金"), start_date, end_date)
            if not northbound.empty and not output.empty:
                output = output.merge(northbound, on="date", how="left")
                northbound_available = True
            else:
                warnings.append("北向资金不可用")
        except Exception as exc:
            warnings.append(f"北向资金不可用：{exc}")

        margin_available = False
        try:
            ak = _load_akshare()
            margin_frames = []
            recent_dates = pd.date_range(pd.to_datetime(end_date) - pd.Timedelta(days=7), pd.to_datetime(end_date), freq="B")
            for day in recent_dates[-2:]:
                token = day.strftime("%Y%m%d")
                try:
                    margin_frames.append(_normalize_margin_detail(ak.stock_margin_detail_sse(date=token), "sse", day))
                except Exception:
                    pass
                try:
                    margin_frames.append(_normalize_margin_detail(ak.stock_margin_detail_szse(date=token), "szse", day))
                except Exception:
                    pass
            margins = pd.concat([frame for frame in margin_frames if not frame.empty], ignore_index=True) if margin_frames else pd.DataFrame()
            if not margins.empty and not output.empty:
                margins = margins.sort_values(["symbol", "date"])
                margins["margin_balance_change"] = margins.groupby("symbol")["margin_balance"].pct_change().fillna(0.0)
                margins = margins[["date", "symbol", "margin_balance_change", "margin_buy_amount"]]
                output = output.merge(margins, on=["date", "symbol"], how="left")
                margin_available = True
            else:
                warnings.append("融资融券不可用")
        except Exception as exc:
            warnings.append(f"融资融券不可用：{exc}")

        for column in CAPITAL_FLOW_COLUMNS:
            if column not in output.columns:
                output[column] = 0.0 if column not in {"date", "symbol"} else np.nan
        output = _coerce_numeric(
            output,
            [
                "main_net_inflow",
                "main_net_inflow_ratio",
                "northbound_net_buy",
                "margin_balance_change",
                "margin_buy_amount",
                "amount_spike",
            ],
        )
        output = output.reindex(columns=CAPITAL_FLOW_COLUMNS).sort_values(["symbol", "date"]).reset_index(drop=True)
        neutral_columns = ["main_net_inflow", "main_net_inflow_ratio", "northbound_net_buy", "margin_balance_change", "margin_buy_amount", "amount_spike"]
        all_neutral = output.empty or np.isclose(
            output[neutral_columns].apply(pd.to_numeric, errors="coerce").fillna(0.0).to_numpy(dtype=float),
            0.0,
        ).all()
        source = "中性值" if all_neutral else "AKShare/东财直连"
        field_status = {
            "main_net_inflow": _field_status("AKShare/东财直连", used_neutral_value=not main_flow_available),
            "main_net_inflow_ratio": _field_status("AKShare/东财直连", used_neutral_value=not main_flow_available),
            "northbound_net_buy": _field_status("AKShare", used_neutral_value=not northbound_available),
            "margin_balance_change": _field_status("AKShare", used_neutral_value=not margin_available),
            "margin_buy_amount": _field_status("AKShare", used_neutral_value=not margin_available),
            "amount_spike": _field_status(
                "历史行情推导",
                used_neutral_value=bool(output.empty or output["amount_spike"].isna().all()),
            ),
        }
        return _with_source_status(
            output,
            source,
            "；".join(sorted(set(warnings))),
            used_neutral_value=bool(all_neutral),
            warnings=warnings,
            field_status=field_status,
        )

    fetched = _cached_fetch(path, fetch)
    if "source_status" not in fetched.attrs:
        fetched = _with_source_status(fetched, "缓存", used_cache=True)
    return fetched


def get_fundamental_features(symbols: Iterable[str], start_date: object, end_date: object) -> pd.DataFrame:
    symbols = _normalize_symbols(symbols)
    end = pd.to_datetime(end_date)
    path = _cache_path("fundamental_features", "-".join(symbols), _date_token(end_date))

    def fetch() -> pd.DataFrame:
        warnings: List[str] = []
        source_parts: List[str] = []
        output = pd.DataFrame({"date": [end.normalize()] * len(symbols), "symbol": symbols})
        field_status = {
            column: _field_status("中性值", "字段暂未获取", used_neutral_value=True)
            for column in FUNDAMENTAL_COLUMNS
            if column not in {"date", "symbol"}
        }
        for column in FUNDAMENTAL_COLUMNS:
            if column not in output.columns:
                output[column] = 0.5 if column == "industry_valuation_percentile" else 0.0

        valuation_frame = pd.DataFrame()
        for provider_name in _configured_provider_names(["akshare", "eastmoney", "baostock"]):
            if provider_name in {"tushare", "ts"}:
                continue
            provider_label = _provider_display_name(provider_name)
            try:
                provider = _provider_for_name(provider_name)
                provider_label = getattr(provider, "name", provider_label)
                if not hasattr(provider, "get_fundamental_snapshot"):
                    continue
                candidate = provider.get_fundamental_snapshot(symbols, end_date)
                if candidate is not None and not candidate.empty:
                    valuation_frame = candidate.copy()
                    source_parts.append(str(provider_label))
                    break
            except Exception as exc:
                warnings.append(f"{provider_label}估值快照不可用：{exc}")

        if not valuation_frame.empty:
            valuation_frame["symbol"] = valuation_frame["symbol"].map(_normalize_symbol)
            update_columns = [column for column in ["pe_ttm", "pb", "industry_valuation_percentile"] if column in valuation_frame.columns]
            if update_columns:
                output = output.set_index("symbol")
                updates = valuation_frame.drop_duplicates(subset=["symbol"], keep="last").set_index("symbol")
                for column in update_columns:
                    output.loc[updates.index.intersection(output.index), column] = updates.loc[
                        updates.index.intersection(output.index), column
                    ]
                    if updates[column].notna().any():
                        field_status[column] = _field_status(str(provider_label), used_neutral_value=False)
                output = output.reset_index()

        growth_frame = pd.DataFrame()
        token = os.getenv("TUSHARE_TOKEN", "")
        if token:
            try:
                try:
                    tushare_provider = TushareProvider(token)
                except TypeError:
                    tushare_provider = TushareProvider()
                growth_frame = tushare_provider.get_fundamental_features(symbols, start_date, end_date)
                if growth_frame is not None and not growth_frame.empty:
                    source_parts.append("Tushare")
            except Exception as exc:
                warnings.append(f"Tushare 财务成长因子不可用：{exc}")
        elif len(symbols) <= MAX_DETAILED_FUNDAMENTAL_SYMBOLS:
            try:
                provider = AkshareProvider()
                growth_frame = provider.get_financial_indicators(symbols, start_date, end_date)
                if growth_frame is not None and not growth_frame.empty:
                    source_parts.append("AKShare")
            except Exception as exc:
                warnings.append(f"AKShare 财务成长因子不可用：{exc}")
        else:
            warnings.append("财务增长因子批量请求较慢，已使用中性值")

        if not growth_frame.empty:
            growth_frame["symbol"] = growth_frame["symbol"].map(_normalize_symbol)
            update_columns = [column for column in ["roe", "revenue_growth", "profit_growth"] if column in growth_frame.columns]
            if update_columns:
                output = output.set_index("symbol")
                updates = growth_frame.drop_duplicates(subset=["symbol"], keep="last").set_index("symbol")
                for column in update_columns:
                    output.loc[updates.index.intersection(output.index), column] = updates.loc[
                        updates.index.intersection(output.index), column
                    ]
                    if updates[column].notna().any():
                        growth_source = "Tushare" if token else "AKShare"
                        field_status[column] = _field_status(growth_source, used_neutral_value=False)
                output = output.reset_index()

        for column in FUNDAMENTAL_COLUMNS:
            if column not in output.columns:
                output[column] = 0.5 if column == "industry_valuation_percentile" else 0.0
        output = _coerce_numeric(output, [column for column in FUNDAMENTAL_COLUMNS if column not in {"date", "symbol"}])
        output["industry_valuation_percentile"] = output["industry_valuation_percentile"].fillna(0.5)
        output = output.fillna(0.0).reindex(columns=FUNDAMENTAL_COLUMNS)
        numeric = output[[column for column in FUNDAMENTAL_COLUMNS if column not in {"date", "symbol"}]].copy()
        neutral = (
            np.isclose(numeric[["pe_ttm", "pb", "roe", "revenue_growth", "profit_growth"]].to_numpy(dtype=float), 0.0).all()
            and np.isclose(output["industry_valuation_percentile"].astype(float).to_numpy(), 0.5).all()
        )
        source = " + ".join(dict.fromkeys(source_parts)) if source_parts and not neutral else "中性值"
        if neutral and not warnings:
            warnings.append("基本面/估值因子不可用，已使用中性值")
        return _with_source_status(
            output,
            source,
            "；".join(sorted(set(warnings))),
            used_neutral_value=bool(neutral),
            warnings=warnings,
            field_status=field_status,
        )

    fetched = _cached_fetch(path, fetch)
    if "source_status" not in fetched.attrs:
        fetched = _with_source_status(fetched, "缓存", used_cache=True)
    return fetched


def get_policy_news_sentiment(start_date: object, end_date: object) -> pd.DataFrame:
    path = _cache_path("policy_news_sentiment", _date_token(start_date), _date_token(end_date))

    def fetch() -> pd.DataFrame:
        warnings: List[str] = []
        frames = []
        ak = _load_akshare()
        recent_dates = pd.date_range(pd.to_datetime(end_date) - pd.Timedelta(days=2), pd.to_datetime(end_date), freq="D")
        for day in recent_dates:
            token = day.strftime("%Y%m%d")
            try:
                frames.append(ak.news_cctv(date=token))
            except Exception as exc:
                warnings.append(f"{token} CCTV 新闻不可用：{exc}")
            try:
                frames.append(ak.news_economic_baidu(date=token))
            except Exception as exc:
                warnings.append(f"{token} 百度财经新闻不可用：{exc}")
        raw = pd.concat([frame for frame in frames if frame is not None and not frame.empty], ignore_index=True) if frames else pd.DataFrame()
        output = normalize_policy_news_sentiment(raw, start_date, end_date)
        if output.empty:
            warnings.append("政策新闻情绪不可用")
        field_status = {
            column: _field_status(
                "AKShare",
                used_neutral_value=bool(output.empty or column not in output.columns or output[column].isna().all()),
            )
            for column in [
                "policy_sentiment_score",
                "china_policy_sentiment",
                "us_policy_sentiment",
                "europe_policy_sentiment",
                "geopolitical_risk_score",
            ]
        }
        return _with_source_status(
            output,
            "AKShare" if not output.empty else "中性值",
            "；".join(sorted(set(warnings))),
            used_neutral_value=bool(output.empty),
            warnings=warnings,
            field_status=field_status,
        )

    fetched = _cached_fetch(path, fetch)
    if "source_status" not in fetched.attrs:
        fetched = _with_source_status(fetched, "缓存", used_cache=True)
    return fetched


def get_market_indices(start_date: object, end_date: object) -> pd.DataFrame:
    start_token = _date_token(start_date)
    end_token = _date_token(end_date)
    path = _cache_path("market_indices", start_token, end_token)
    indices = {
        "sh000001": "上证指数",
        "sh000300": "沪深300",
        "sh000905": "中证500",
        "sz399006": "创业板指",
    }

    def fetch() -> pd.DataFrame:
        ak = _load_akshare()
        frames = []
        for index_symbol, index_name in indices.items():
            try:
                raw = ak.stock_zh_index_daily(symbol=index_symbol)
                normalized = normalize_index_history(raw, index_symbol, index_name)
                mask = (normalized["date"] >= pd.to_datetime(start_token)) & (
                    normalized["date"] <= pd.to_datetime(end_token)
                )
                frames.append(normalized.loc[mask])
            except Exception:
                raw = ak.index_zh_a_hist(
                    symbol=index_symbol[-6:],
                    period="daily",
                    start_date=start_token,
                    end_date=end_token,
                )
                frames.append(normalize_index_history(raw, index_symbol, index_name))
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    return _cached_fetch(path, fetch)


def _normalize_board_quotes(raw: pd.DataFrame, board_type: str) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["date", "board_type", "name", "pct_change", "heat_score", "source"])
    df = raw.copy()
    name_column = _first_matching_column(df.columns, ["板块名称", "名称", "概念名称", "行业名称"])
    change_column = _first_matching_column(df.columns, ["涨跌幅", "涨幅", "change", "pct_change"])
    if name_column is None:
        return pd.DataFrame(columns=["date", "board_type", "name", "pct_change", "heat_score", "source"])
    output = pd.DataFrame(
        {
            "date": pd.Timestamp.today().normalize(),
            "board_type": board_type,
            "name": df[name_column].astype(str),
            "pct_change": df[change_column].map(_as_rate) if change_column else 0.0,
            "source": "AKShare",
        }
    )
    output["heat_score"] = (50 + output["pct_change"].fillna(0).clip(-0.1, 0.1) / 0.1 * 50).clip(0, 100)
    return output[["date", "board_type", "name", "pct_change", "heat_score", "source"]].dropna(subset=["name"])


def get_sector_quotes(start_date: object = None, end_date: object = None) -> pd.DataFrame:
    path = _cache_path("sector_quotes", pd.Timestamp.utcnow().strftime("%Y%m%d"))

    def fetch() -> pd.DataFrame:
        ak = _load_akshare()
        output = _normalize_board_quotes(ak.stock_board_industry_name_em(), "industry")
        if output.empty:
            output.attrs["warnings"] = ["行业板块行情不可用"]
        return output

    try:
        return _cached_fetch(path, fetch)
    except Exception as exc:
        output = pd.DataFrame(columns=["date", "board_type", "name", "pct_change", "heat_score", "source"])
        output.attrs["warnings"] = [f"行业板块行情不可用：{exc}"]
        return output


def get_concept_quotes(start_date: object = None, end_date: object = None) -> pd.DataFrame:
    path = _cache_path("concept_quotes", pd.Timestamp.utcnow().strftime("%Y%m%d"))

    def fetch() -> pd.DataFrame:
        ak = _load_akshare()
        output = _normalize_board_quotes(ak.stock_board_concept_name_em(), "concept")
        if output.empty:
            output.attrs["warnings"] = ["概念板块行情不可用"]
        return output

    try:
        return _cached_fetch(path, fetch)
    except Exception as exc:
        output = pd.DataFrame(columns=["date", "board_type", "name", "pct_change", "heat_score", "source"])
        output.attrs["warnings"] = [f"概念板块行情不可用：{exc}"]
        return output


def _index_temperature_rows(indices: pd.DataFrame) -> list:
    rows = []
    if indices.empty:
        return rows
    prepared = indices.copy().sort_values(["index_symbol", "date"])
    for _, group in prepared.groupby("index_symbol"):
        latest = group.tail(1).iloc[0]
        close = pd.to_numeric(group["close"], errors="coerce")
        pct_1d = close.pct_change(1).iloc[-1] if len(close) >= 2 else 0.0
        pct_5d = close.pct_change(5).iloc[-1] if len(close) >= 6 else 0.0
        rows.append(
            {
                "index_symbol": latest.get("index_symbol"),
                "index_name": latest.get("index_name"),
                "pct_change_1d": float(0.0 if pd.isna(pct_1d) else pct_1d),
                "pct_change_5d": float(0.0 if pd.isna(pct_5d) else pct_5d),
            }
        )
    return rows


def get_market_temperature(start_date: object, end_date: object) -> dict:
    indices = get_market_indices(start_date, end_date)
    index_rows = _index_temperature_rows(indices)
    sector_quotes = get_sector_quotes(start_date, end_date)
    concept_quotes = get_concept_quotes(start_date, end_date)
    average_1d = float(np.mean([row["pct_change_1d"] for row in index_rows])) if index_rows else 0.0
    if average_1d <= -0.02:
        market_risk_status = "高"
    elif average_1d < 0:
        market_risk_status = "中"
    else:
        market_risk_status = "低"
    return {
        "last_update_time": pd.Timestamp.now().isoformat(timespec="seconds"),
        "market_data_source": "AKShare/缓存",
        "indices": index_rows,
        "northbound_net_buy": 0.0,
        "margin_balance_change": 0.0,
        "industry_top3": sector_quotes.sort_values("heat_score", ascending=False).head(3)["name"].tolist()
        if not sector_quotes.empty
        else [],
        "concept_top3": concept_quotes.sort_values("heat_score", ascending=False).head(3)["name"].tolist()
        if not concept_quotes.empty
        else [],
        "market_risk_status": market_risk_status,
        "warnings": sector_quotes.attrs.get("warnings", []) + concept_quotes.attrs.get("warnings", []),
    }


def generate_sample_stock_history(symbol: str, start_date: object, end_date: object) -> pd.DataFrame:
    """Create deterministic demo history used only when external data is unavailable."""
    symbol = _normalize_symbol(symbol)
    dates = pd.date_range(pd.to_datetime(start_date), pd.to_datetime(end_date), freq="B")
    if len(dates) < 8:
        dates = pd.date_range(pd.to_datetime(start_date), periods=8, freq="B")
    seed = int(symbol[-3:] or 1)
    idx = np.arange(len(dates), dtype=float)
    base = 8 + (seed % 60) * 0.35
    trend = (seed % 7 - 3) * 0.002 * idx
    wave = np.sin(idx / (4 + seed % 5)) * (0.18 + (seed % 4) * 0.04)
    close = np.maximum(base * (1 + trend) + wave + idx * 0.015, 1.0)
    open_price = close * (1 + np.cos(idx / 5) * 0.004)
    high = np.maximum(open_price, close) * 1.012
    low = np.minimum(open_price, close) * 0.988
    volume = 80000 + (idx * 1200) + (seed % 13) * 3000 + (np.sin(idx / 3) + 1) * 9000
    amount = volume * close
    pct_change = pd.Series(close).pct_change().fillna(0.0).to_numpy() * 100
    turnover = 0.8 + (np.sin(idx / 6) + 1) * 0.35 + (seed % 5) * 0.05
    return pd.DataFrame(
        {
            "date": dates,
            "symbol": symbol,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": amount,
            "pct_change": pct_change,
            "turnover_rate": turnover,
        }
    )


def generate_sample_market_indices(start_date: object, end_date: object) -> pd.DataFrame:
    frames = []
    for index_symbol, index_name in {
        "sh000001": "上证指数",
        "sh000300": "沪深300",
        "sh000905": "中证500",
        "sz399006": "创业板指",
    }.items():
        history = generate_sample_stock_history(index_symbol[-6:], start_date, end_date)
        history = history.rename(columns={"symbol": "index_symbol"})
        history["index_symbol"] = index_symbol
        history["index_name"] = index_name
        frames.append(history[["date", "index_symbol", "index_name", "open", "high", "low", "close", "volume", "amount"]])
    return pd.concat(frames, ignore_index=True)
