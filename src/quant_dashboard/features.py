from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError
from typing import Iterable, Optional

import numpy as np
import pandas as pd


DEFAULT_FEATURE_COLUMNS = [
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "ma_bias_5",
    "ma_bias_20",
    "macd",
    "macd_signal",
    "macd_hist",
    "rsi_14",
    "boll_position",
    "atr_14",
    "volatility_20",
    "max_drawdown_20",
    "volume_ratio_5",
    "amount_percentile_20",
    "trend_strength_20",
    "market_return_1d",
    "market_return_5d",
    "main_net_inflow",
    "main_net_inflow_ratio",
    "northbound_net_buy",
    "margin_balance_change",
    "margin_buy_amount",
    "amount_spike",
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
]

CAPITAL_FLOW_FEATURE_COLUMNS = [
    "main_net_inflow",
    "main_net_inflow_ratio",
    "northbound_net_buy",
    "margin_balance_change",
    "margin_buy_amount",
    "amount_spike",
]

FUNDAMENTAL_FEATURE_COLUMNS = [
    "pe_ttm",
    "pb",
    "roe",
    "revenue_growth",
    "profit_growth",
    "industry_valuation_percentile",
]

POLICY_SENTIMENT_FEATURE_COLUMNS = [
    "policy_sentiment_score",
    "china_policy_sentiment",
    "us_policy_sentiment",
    "europe_policy_sentiment",
    "geopolitical_risk_score",
]

TECHNICAL_FEATURE_COLUMNS = [
    column
    for column in DEFAULT_FEATURE_COLUMNS
    if column not in CAPITAL_FLOW_FEATURE_COLUMNS + FUNDAMENTAL_FEATURE_COLUMNS + POLICY_SENTIMENT_FEATURE_COLUMNS
]

ENHANCED_NEUTRAL_VALUES = {
    "main_net_inflow": 0.0,
    "main_net_inflow_ratio": 0.0,
    "northbound_net_buy": 0.0,
    "margin_balance_change": 0.0,
    "margin_buy_amount": 0.0,
    "amount_spike": 0.0,
    "pe_ttm": 0.0,
    "pb": 0.0,
    "roe": 0.0,
    "revenue_growth": 0.0,
    "profit_growth": 0.0,
    "industry_valuation_percentile": 0.5,
    "policy_sentiment_score": 0.0,
    "china_policy_sentiment": 0.0,
    "us_policy_sentiment": 0.0,
    "europe_policy_sentiment": 0.0,
    "geopolitical_risk_score": 0.0,
}

ENHANCED_FETCH_TIMEOUT_SECONDS = 8.0
DATA_QUALITY_AVAILABLE_PREFIX = "__available__"
FACTOR_FIELD_STATUS_ATTR = "factor_field_status"
WARNING_GROUP_LABELS = [
    "资金面因子不可用",
    "基本面/估值因子不可用",
    "政策新闻情绪不可用",
]


FACTOR_GROUPS = {
    "technical": {
        "label": "技术面",
        "columns": TECHNICAL_FEATURE_COLUMNS,
        "neutral_values": {},
    },
    "capital": {
        "label": "资金面",
        "columns": CAPITAL_FLOW_FEATURE_COLUMNS,
        "neutral_values": {column: ENHANCED_NEUTRAL_VALUES[column] for column in CAPITAL_FLOW_FEATURE_COLUMNS},
    },
    "fundamental": {
        "label": "基本面/估值",
        "columns": FUNDAMENTAL_FEATURE_COLUMNS,
        "neutral_values": {column: ENHANCED_NEUTRAL_VALUES[column] for column in FUNDAMENTAL_FEATURE_COLUMNS},
    },
    "policy": {
        "label": "政策新闻情绪",
        "columns": POLICY_SENTIMENT_FEATURE_COLUMNS,
        "neutral_values": {column: ENHANCED_NEUTRAL_VALUES[column] for column in POLICY_SENTIMENT_FEATURE_COLUMNS},
    },
}


def availability_column(column: str) -> str:
    return f"{DATA_QUALITY_AVAILABLE_PREFIX}{column}"


def _source_status_allows_zero(status: Optional[dict]) -> bool:
    if not status:
        return False
    source = str(status.get("source") or "").strip()
    if not source or source in {"中性值", "示例数据", "暂无", "缓存"}:
        return False
    return not bool(status.get("used_neutral_value", False))


def _field_statuses_from_source(source_frame: object, source_status: dict, columns: list) -> dict:
    raw_statuses = {}
    if isinstance(source_frame, pd.DataFrame):
        raw_statuses = dict(source_frame.attrs.get(FACTOR_FIELD_STATUS_ATTR, {}) or {})
    statuses = {}
    for column in columns:
        status = dict(source_status)
        if column in raw_statuses:
            status.update(dict(raw_statuses[column] or {}))
        elif not isinstance(source_frame, pd.DataFrame) or column not in source_frame.columns:
            status.update({"source": "中性值", "used_neutral_value": True})
        statuses[column] = status
    return statuses


def field_availability_frame(frame: pd.DataFrame, columns: list, neutral_aware: bool = False) -> pd.DataFrame:
    existing = [column for column in columns if column in frame.columns]
    if frame.empty or not existing:
        return pd.DataFrame(False, index=frame.index, columns=existing)
    values = frame[existing].apply(pd.to_numeric, errors="coerce")
    if not neutral_aware:
        return values.notna().fillna(False)

    field_statuses = dict(frame.attrs.get(FACTOR_FIELD_STATUS_ATTR, {}) or {})
    available = pd.DataFrame(False, index=frame.index, columns=existing)
    for column in existing:
        mask_column = availability_column(column)
        if mask_column in frame.columns:
            available[column] = frame[mask_column].fillna(False).astype(bool)
            continue
        numeric = values[column]
        if _source_status_allows_zero(field_statuses.get(column)):
            available[column] = numeric.notna()
            continue
        neutral = ENHANCED_NEUTRAL_VALUES.get(column, 0.0)
        available[column] = numeric.notna() & ~np.isclose(numeric.astype(float), neutral)
    return available.fillna(False)


def _factor_column_available(frame: pd.DataFrame, column: str, neutral_values: dict) -> bool:
    if column not in frame.columns or frame.empty:
        return False
    values = pd.to_numeric(frame[column], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if values.empty:
        return False
    if column in neutral_values:
        neutral = float(neutral_values[column])
        return bool((~np.isclose(values.astype(float), neutral)).any())
    return True


def factor_group_availability(frame: pd.DataFrame) -> dict:
    """Summarize how much of each V2.1 factor group contains non-neutral data."""
    rates = {}
    missing_groups = []
    for group_key, config in FACTOR_GROUPS.items():
        columns = list(config["columns"])
        neutral_values = dict(config["neutral_values"])
        available = sum(1 for column in columns if _factor_column_available(frame, column, neutral_values))
        rate = available / len(columns) if columns else 0.0
        rates[group_key] = float(rate)
        if rate <= 0:
            missing_groups.append(str(config["label"]))

    enhanced_keys = ["capital", "fundamental", "policy"]
    enhanced_rate = float(np.mean([rates[key] for key in enhanced_keys])) if enhanced_keys else 0.0
    overall = float(np.mean([rates["technical"], enhanced_rate]))
    rates["overall"] = float(np.clip(overall, 0, 1))
    rates["missing_groups"] = missing_groups
    rates["fallback_mode"] = "缺失字段使用中性值" if missing_groups else "真实因子参与"
    return rates


def _rolling_max_drawdown(values: np.ndarray) -> float:
    clean = values[~np.isnan(values)]
    if clean.size < 2:
        return np.nan
    peaks = np.maximum.accumulate(clean)
    drawdowns = clean / peaks - 1
    return float(np.nanmin(drawdowns))


def _rolling_percentile_last(values: np.ndarray) -> float:
    clean = values[~np.isnan(values)]
    if clean.size == 0:
        return np.nan
    return float((clean <= clean[-1]).sum() / clean.size)


def add_technical_indicators(history: pd.DataFrame) -> pd.DataFrame:
    """Add daily technical indicators used by the V1 recommendation model."""
    df = history.copy().sort_values("date").reset_index(drop=True)
    numeric_columns = ["open", "high", "low", "close", "volume", "amount", "pct_change", "turnover_rate"]
    for column in numeric_columns:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    close = df["close"]
    df["return_1d"] = close.pct_change(1)
    df["return_5d"] = close.pct_change(5)
    df["return_10d"] = close.pct_change(10)
    df["return_20d"] = close.pct_change(20)

    for window in [5, 10, 20, 60]:
        df[f"ma_{window}"] = close.rolling(window, min_periods=1).mean()
    df["ma_bias_5"] = close / df["ma_5"] - 1
    df["ma_bias_20"] = close / df["ma_20"] - 1

    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    df["macd"] = ema_12 - ema_26
    df["macd_signal"] = df["macd"].ewm(span=9, adjust=False).mean()
    df["macd_hist"] = df["macd"] - df["macd_signal"]

    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14, min_periods=1).mean()
    loss = (-delta.clip(upper=0)).rolling(14, min_periods=1).mean()
    rs = gain / loss.replace(0, np.nan)
    neutral_rsi = pd.Series(np.where(gain > 0, 100, 50), index=df.index)
    df["rsi_14"] = (100 - 100 / (1 + rs)).fillna(neutral_rsi)

    df["boll_middle"] = close.rolling(20, min_periods=1).mean()
    boll_std = close.rolling(20, min_periods=1).std(ddof=0)
    df["boll_upper"] = df["boll_middle"] + 2 * boll_std
    df["boll_lower"] = df["boll_middle"] - 2 * boll_std
    band_width = (df["boll_upper"] - df["boll_lower"]).replace(0, np.nan)
    df["boll_position"] = ((close - df["boll_lower"]) / band_width).clip(0, 1)

    previous_close = close.shift(1)
    true_range = pd.concat(
        [
            (df["high"] - df["low"]).abs(),
            (df["high"] - previous_close).abs(),
            (df["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    df["atr_14"] = true_range.rolling(14, min_periods=1).mean()
    df["volatility_20"] = df["return_1d"].rolling(20, min_periods=2).std()
    df["max_drawdown_20"] = close.rolling(20, min_periods=2).apply(_rolling_max_drawdown, raw=True)
    df["volume_ratio_5"] = df["volume"] / df["volume"].rolling(5, min_periods=1).mean()
    df["amount_percentile_20"] = df["amount"].rolling(20, min_periods=1).apply(_rolling_percentile_last, raw=True)
    df["trend_strength_20"] = df["ma_5"] / df["ma_20"] - 1

    for column in ["market_return_1d", "market_return_5d"]:
        if column not in df.columns:
            df[column] = 0.0
    return df


def add_market_environment(features: pd.DataFrame, market_indices: Optional[pd.DataFrame]) -> pd.DataFrame:
    if market_indices is None or market_indices.empty:
        features = features.copy()
        features["market_return_1d"] = 0.0
        features["market_return_5d"] = 0.0
        return features

    market = market_indices.copy().sort_values(["index_symbol", "date"])
    market["market_return_1d"] = market.groupby("index_symbol")["close"].pct_change(1)
    market["market_return_5d"] = market.groupby("index_symbol")["close"].pct_change(5)
    pivot = (
        market.groupby("date")[["market_return_1d", "market_return_5d"]]
        .mean()
        .rename(columns={"market_return_1d": "market_return_1d", "market_return_5d": "market_return_5d"})
        .reset_index()
    )
    merged = features.drop(columns=["market_return_1d", "market_return_5d"], errors="ignore").merge(
        pivot, on="date", how="left"
    )
    merged["market_return_1d"] = merged["market_return_1d"].fillna(0.0)
    merged["market_return_5d"] = merged["market_return_5d"].fillna(0.0)
    return merged


def _normalize_symbol_value(symbol: object) -> str:
    text = "".join(ch for ch in str(symbol) if ch.isdigit())
    return text.zfill(6)[-6:] if text else ""


def _coerce_enhanced_frame(frame: Optional[pd.DataFrame], require_symbol: bool = True) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    prepared = frame.copy()
    if "date" not in prepared.columns:
        return pd.DataFrame()
    prepared["date"] = pd.to_datetime(prepared["date"], errors="coerce")
    if require_symbol:
        if "symbol" not in prepared.columns:
            return pd.DataFrame()
        prepared["symbol"] = prepared["symbol"].map(_normalize_symbol_value)
    return prepared.dropna(subset=["date"]).reset_index(drop=True)


def _fill_neutral_enhanced_values(frame: pd.DataFrame) -> pd.DataFrame:
    filled = frame.copy()
    for column, neutral in ENHANCED_NEUTRAL_VALUES.items():
        if column not in filled.columns:
            filled[column] = neutral
        filled[column] = pd.to_numeric(filled[column], errors="coerce").fillna(neutral)
    return filled


def _mark_field_availability(
    frame: pd.DataFrame,
    source_frame: object,
    columns: list,
    source_status: dict,
    status_map: dict,
) -> pd.DataFrame:
    updated = frame.copy()
    field_statuses = _field_statuses_from_source(source_frame, source_status, columns)
    for column in columns:
        status = field_statuses[column]
        status_map[column] = status
        mask_column = availability_column(column)
        if column not in updated.columns:
            updated[mask_column] = False
            continue
        numeric = pd.to_numeric(updated[column], errors="coerce")
        if _source_status_allows_zero(status):
            updated[mask_column] = numeric.notna()
        else:
            neutral = ENHANCED_NEUTRAL_VALUES.get(column, 0.0)
            updated[mask_column] = numeric.notna() & ~np.isclose(numeric.astype(float), neutral)
    return updated


def _ffill_feature_and_availability(frame: pd.DataFrame, columns: list, limit: int) -> pd.DataFrame:
    if frame.empty or "symbol" not in frame.columns:
        return frame
    updated = frame.copy()
    for column in columns:
        if column in updated.columns:
            updated[column] = updated.groupby("symbol", sort=False)[column].ffill(limit=limit)
        mask_column = availability_column(column)
        if mask_column in updated.columns:
            updated[mask_column] = (
                updated.groupby("symbol", sort=False)[mask_column]
                .ffill(limit=limit)
                .fillna(False)
                .astype(bool)
            )
    return updated


def _derive_amount_spike_from_history(frame: pd.DataFrame, status_map: dict) -> pd.DataFrame:
    if frame.empty or "amount" not in frame.columns or "symbol" not in frame.columns:
        return frame
    updated = frame.copy()
    computed_parts = []
    for _, group in updated.groupby("symbol", sort=False):
        amount = pd.to_numeric(group["amount"], errors="coerce")
        rolling_amount = amount.rolling(20, min_periods=2).mean()
        computed_parts.append(amount / rolling_amount - 1)
    computed = pd.concat(computed_parts).sort_index() if computed_parts else pd.Series(np.nan, index=updated.index)
    mask_column = availability_column("amount_spike")
    existing_available = updated[mask_column].fillna(False).astype(bool) if mask_column in updated.columns else pd.Series(False, index=updated.index)
    if "amount_spike" not in updated.columns:
        updated["amount_spike"] = np.nan
    updated.loc[~existing_available, "amount_spike"] = computed.loc[~existing_available]
    derived_available = computed.notna()
    updated[mask_column] = (existing_available | derived_available).fillna(False).astype(bool)
    if bool(derived_available.any()):
        status_map["amount_spike"] = {
            "source": "历史行情推导",
            "fallback_reason": "",
            "used_cache": False,
            "used_neutral_value": False,
        }
    return updated


def add_v11_enhanced_factors(
    features: pd.DataFrame,
    capital_flow: Optional[pd.DataFrame] = None,
    fundamentals: Optional[pd.DataFrame] = None,
    policy_sentiment: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Merge V1.1 capital, valuation, and policy sentiment factors into daily features."""
    result = features.copy()
    if result.empty:
        return _fill_neutral_enhanced_values(result)
    result["date"] = pd.to_datetime(result["date"], errors="coerce")
    result["symbol"] = result["symbol"].map(_normalize_symbol_value)
    field_status_map = {}
    for column in CAPITAL_FLOW_FEATURE_COLUMNS + FUNDAMENTAL_FEATURE_COLUMNS + POLICY_SENTIMENT_FEATURE_COLUMNS:
        result[availability_column(column)] = False

    capital_status = _source_status_from_frame(capital_flow if isinstance(capital_flow, pd.DataFrame) else pd.DataFrame(), "真实数据")
    capital = _coerce_enhanced_frame(capital_flow, require_symbol=True)
    if not capital.empty:
        keep_columns = ["date", "symbol"] + [column for column in CAPITAL_FLOW_FEATURE_COLUMNS if column in capital.columns]
        result = result.merge(capital[keep_columns], on=["date", "symbol"], how="left")
    result = _mark_field_availability(result, capital_flow, CAPITAL_FLOW_FEATURE_COLUMNS, capital_status, field_status_map)
    result = _ffill_feature_and_availability(
        result,
        [column for column in CAPITAL_FLOW_FEATURE_COLUMNS if column != "amount_spike"],
        limit=5,
    )
    result = _derive_amount_spike_from_history(result, field_status_map)

    fundamental_status = _source_status_from_frame(fundamentals if isinstance(fundamentals, pd.DataFrame) else pd.DataFrame(), "真实数据")
    fundamental = _coerce_enhanced_frame(fundamentals, require_symbol=True)
    if not fundamental.empty:
        keep_columns = ["date", "symbol"] + [column for column in FUNDAMENTAL_FEATURE_COLUMNS if column in fundamental.columns]
        result = result.merge(fundamental[keep_columns], on=["date", "symbol"], how="left")
    result = _mark_field_availability(result, fundamentals, FUNDAMENTAL_FEATURE_COLUMNS, fundamental_status, field_status_map)
    result = _ffill_feature_and_availability(result, FUNDAMENTAL_FEATURE_COLUMNS, limit=90)

    policy_status = _source_status_from_frame(policy_sentiment if isinstance(policy_sentiment, pd.DataFrame) else pd.DataFrame(), "真实数据")
    policy = _coerce_enhanced_frame(policy_sentiment, require_symbol=False)
    if not policy.empty:
        policy_columns = [
            "date",
            *[column for column in POLICY_SENTIMENT_FEATURE_COLUMNS if column in policy.columns],
            *[column for column in ["sentiment_score", "region", "affected_industry", "topic"] if column in policy.columns],
        ]
        policy_daily = policy[policy_columns].drop_duplicates(subset=["date"], keep="last")
        result = result.merge(policy_daily, on="date", how="left")
        if "policy_sentiment_score" not in result.columns and "sentiment_score" in result.columns:
            result["policy_sentiment_score"] = result["sentiment_score"]
    result = _mark_field_availability(result, policy_sentiment, POLICY_SENTIMENT_FEATURE_COLUMNS, policy_status, field_status_map)
    result = _ffill_feature_and_availability(result, POLICY_SENTIMENT_FEATURE_COLUMNS, limit=10)

    for column in ["region", "affected_industry", "topic"]:
        if column in result.columns:
            result[column] = result[column].fillna("")
    result.attrs[FACTOR_FIELD_STATUS_ATTR] = field_status_map
    return _fill_neutral_enhanced_values(result)


def _neutral_source_status(reason: str) -> dict:
    return {
        "source": "中性值",
        "fallback_reason": reason,
        "used_cache": False,
        "used_neutral_value": True,
    }


def _source_status_from_frame(frame: pd.DataFrame, default_source: str, fallback_reason: str = "") -> dict:
    status = dict(getattr(frame, "attrs", {}).get("source_status", {}) or {})
    if not status:
        status = {
            "source": default_source,
            "fallback_reason": fallback_reason,
            "used_cache": False,
            "used_neutral_value": bool(frame.empty),
        }
    status.setdefault("source", default_source)
    status.setdefault("fallback_reason", fallback_reason)
    status.setdefault("used_cache", False)
    status.setdefault("used_neutral_value", bool(frame.empty))
    return status


def _warning_group_label(warning: object) -> Optional[str]:
    text = str(warning)
    for label in WARNING_GROUP_LABELS:
        if text.startswith(label):
            return label
    return None


def _dedupe_enhancement_warnings(warnings: list) -> list:
    grouped = set()
    output = []
    seen_other = set()
    for warning in warnings:
        if not warning:
            continue
        text = str(warning)
        group = _warning_group_label(text)
        if group:
            if group not in grouped:
                grouped.add(group)
                output.append(group)
            continue
        if text not in seen_other:
            seen_other.add(text)
            output.append(text)
    return output


def _source_label(status: dict, default: str = "暂无") -> str:
    source = str((status or {}).get("source") or default).strip()
    return source or default


def _summarize_sources(sources: list, default: str = "暂无") -> str:
    unique = []
    for source in sources:
        text = str(source or "").strip()
        if text and text not in unique:
            unique.append(text)
    return " / ".join(unique) if unique else default


def _fetch_optional_enhanced_frame(provider: object, method_name: str, warning_label: str, *args: object) -> tuple[pd.DataFrame, list, dict]:
    if not hasattr(provider, method_name):
        return pd.DataFrame(), [warning_label], _neutral_source_status(warning_label)
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(getattr(provider, method_name), *args)
    try:
        frame = future.result(timeout=ENHANCED_FETCH_TIMEOUT_SECONDS)
    except TimeoutError:
        future.cancel()
        executor.shutdown(wait=False, cancel_futures=True)
        reason = "公开源响应超时，已使用中性值"
        return pd.DataFrame(), [f"{warning_label}：{reason}"], _neutral_source_status(reason)
    except Exception as exc:
        executor.shutdown(wait=False, cancel_futures=True)
        return pd.DataFrame(), [f"{warning_label}：{exc}"], _neutral_source_status(str(exc))
    executor.shutdown(wait=False, cancel_futures=True)

    warnings = list(getattr(frame, "attrs", {}).get("warnings", []))
    status = _source_status_from_frame(frame, "真实数据")
    if frame.empty:
        warnings.append(warning_label)
        status["source"] = status.get("source") or "中性值"
        status["used_neutral_value"] = True
    return frame, warnings, status


def _series_all_neutral(frame: pd.DataFrame, columns: list, neutral: float) -> bool:
    existing = [column for column in columns if column in frame.columns]
    if not existing or frame.empty:
        return True
    values = frame[existing].apply(pd.to_numeric, errors="coerce").fillna(neutral)
    return bool(np.isclose(values.to_numpy(dtype=float), neutral).all())


def _infer_neutral_enhancement_warnings(frame: pd.DataFrame) -> list:
    warnings = []
    if _series_all_neutral(frame, CAPITAL_FLOW_FEATURE_COLUMNS, 0.0):
        warnings.append("资金面因子不可用")
    if _series_all_neutral(frame, ["pe_ttm", "pb", "roe", "revenue_growth", "profit_growth"], 0.0) and _series_all_neutral(
        frame, ["industry_valuation_percentile"], 0.5
    ):
        warnings.append("基本面/估值因子不可用")
    if _series_all_neutral(frame, POLICY_SENTIMENT_FEATURE_COLUMNS, 0.0):
        warnings.append("政策新闻情绪不可用")
    return warnings


def _availability_ratio(frame: pd.DataFrame, columns: list, neutral_aware: bool = False) -> float:
    available = field_availability_frame(frame, columns, neutral_aware=neutral_aware)
    if frame.empty or available.empty:
        return 0.0
    if not bool(available.any().any()):
        return 0.0
    return float(available.mean().mean())


def factor_group_availability(frame: pd.DataFrame) -> dict:
    """Return neutral-aware V2.1 availability ratios for each factor group."""
    technical = _availability_ratio(frame, TECHNICAL_FEATURE_COLUMNS, neutral_aware=False)
    capital = _availability_ratio(frame, CAPITAL_FLOW_FEATURE_COLUMNS, neutral_aware=True)
    fundamental = _availability_ratio(frame, FUNDAMENTAL_FEATURE_COLUMNS, neutral_aware=True)
    policy = _availability_ratio(frame, POLICY_SENTIMENT_FEATURE_COLUMNS, neutral_aware=True)
    availability_by_group = {
        "capital": field_availability_frame(frame, CAPITAL_FLOW_FEATURE_COLUMNS, neutral_aware=True),
        "fundamental": field_availability_frame(frame, FUNDAMENTAL_FEATURE_COLUMNS, neutral_aware=True),
        "policy": field_availability_frame(frame, POLICY_SENTIMENT_FEATURE_COLUMNS, neutral_aware=True),
    }
    missing_groups = []
    if capital == 0:
        missing_groups.append("资金面")
    if fundamental == 0:
        missing_groups.append("基本面/估值")
    if policy == 0:
        missing_groups.append("政策新闻情绪")
    missing_fields = []
    for available in availability_by_group.values():
        if available.empty:
            continue
        missing_fields.extend([column for column in available.columns if not bool(available[column].any())])
    field_statuses = dict(frame.attrs.get(FACTOR_FIELD_STATUS_ATTR, {}) or {})
    fallback_fields = [
        column
        for column, status in field_statuses.items()
        if column in ENHANCED_NEUTRAL_VALUES and bool(dict(status or {}).get("used_neutral_value", False))
    ]
    overall = technical * 0.45 + capital * 0.2 + fundamental * 0.2 + policy * 0.15
    return {
        "technical": float(np.clip(technical, 0, 1)),
        "capital": float(np.clip(capital, 0, 1)),
        "fundamental": float(np.clip(fundamental, 0, 1)),
        "policy": float(np.clip(policy, 0, 1)),
        "overall": float(np.clip(overall, 0, 1)),
        "missing_groups": missing_groups,
        "missing_fields": missing_fields,
        "fallback_fields": fallback_fields,
    }


def _future_path_returns(close: pd.Series, horizon: int) -> pd.DataFrame:
    return pd.concat({step: close.shift(-step) / close - 1 for step in range(1, horizon + 1)}, axis=1)


def generate_labels(
    features: pd.DataFrame,
    benchmark: Optional[pd.DataFrame] = None,
    horizon: int = 5,
    max_drawdown_threshold: float = -0.08,
) -> pd.DataFrame:
    """Create future 5-day training labels while keeping leakage columns out of feature columns."""
    df = features.copy().sort_values("date").reset_index(drop=True)
    df[f"future_return_{horizon}d"] = df["close"].shift(-horizon) / df["close"] - 1
    future_returns = _future_path_returns(df["close"], horizon)
    df[f"future_max_drawdown_{horizon}d"] = future_returns.min(axis=1)

    if benchmark is not None and not benchmark.empty:
        bench = benchmark[["date", "close"]].copy().rename(columns={"close": "benchmark_close"})
        bench["date"] = pd.to_datetime(bench["date"])
        df = df.merge(bench, on="date", how="left")
        df["benchmark_future_return"] = df["benchmark_close"].shift(-horizon) / df["benchmark_close"] - 1
    else:
        df["benchmark_future_return"] = 0.0

    excess_return = df[f"future_return_{horizon}d"] - df["benchmark_future_return"].fillna(0.0)
    tradable = df.get("is_tradable", pd.Series(True, index=df.index)).fillna(True)
    target = (excess_return > 0) & (df[f"future_max_drawdown_{horizon}d"] >= max_drawdown_threshold) & tradable
    df["target_buy"] = target.astype(float)
    df.loc[df[f"future_return_{horizon}d"].isna(), "target_buy"] = np.nan
    return df


def build_feature_frame(
    symbols: Iterable[str],
    start_date: object,
    end_date: object,
    provider: Optional[object] = None,
) -> pd.DataFrame:
    """Fetch market data and build model-ready features for a symbol pool."""
    if provider is None:
        from . import data_provider as provider_module

        provider = provider_module

    name_map = {}
    try:
        spot_quotes = provider.get_spot_quotes()
        if not spot_quotes.empty and {"symbol", "name"}.issubset(spot_quotes.columns):
            name_map.update(dict(zip(spot_quotes["symbol"].map(_normalize_symbol_value), spot_quotes["name"])))
    except Exception:
        name_map.update(getattr(provider, "SAMPLE_NAMES", {}))
    try:
        stock_names = provider.get_stock_names() if hasattr(provider, "get_stock_names") else pd.DataFrame()
        if not stock_names.empty and {"symbol", "name"}.issubset(stock_names.columns):
            name_map.update(dict(zip(stock_names["symbol"].map(_normalize_symbol_value), stock_names["name"])))
    except Exception:
        pass
    if not name_map:
        name_map.update(getattr(provider, "SAMPLE_NAMES", {}))

    market_indices = pd.DataFrame()
    try:
        market_indices = provider.get_market_indices(start_date, end_date)
    except Exception:
        market_indices = pd.DataFrame()

    benchmark = pd.DataFrame()
    if not market_indices.empty:
        benchmark = market_indices[market_indices["index_symbol"].eq("sh000300")][["date", "close"]]

    capital_flow, capital_warnings, capital_status = _fetch_optional_enhanced_frame(
        provider, "get_capital_flow_features", "资金面因子不可用", symbols, start_date, end_date
    )
    fundamentals, fundamental_warnings, fundamental_status = _fetch_optional_enhanced_frame(
        provider, "get_fundamental_features", "基本面/估值因子不可用", symbols, start_date, end_date
    )
    policy_sentiment, policy_warnings, policy_status = _fetch_optional_enhanced_frame(
        provider, "get_policy_news_sentiment", "政策新闻情绪不可用", start_date, end_date
    )
    enhancement_warnings = capital_warnings + fundamental_warnings + policy_warnings

    frames = []
    history_sources = []
    for symbol in symbols:
        normalized_symbol = str(symbol).zfill(6)[-6:]
        try:
            history = provider.get_stock_history(symbol, start_date, end_date)
        except Exception:
            enhancement_warnings.append(f"{normalized_symbol} 行情数据不可用，已跳过")
            continue
        if history.empty:
            enhancement_warnings.append(f"{normalized_symbol} 行情数据为空，已跳过")
            continue
        history_status = _source_status_from_frame(history, "真实行情")
        history_sources.append(_source_label(history_status, "真实行情"))
        enhancement_warnings.extend(getattr(history, "attrs", {}).get("warnings", []))
        history = history.copy()
        history["name"] = name_map.get(normalized_symbol, normalized_symbol)
        features = add_market_environment(add_technical_indicators(history), market_indices)
        features = add_v11_enhanced_factors(features, capital_flow, fundamentals, policy_sentiment)
        labeled = generate_labels(features, benchmark if not benchmark.empty else None)
        frames.append(labeled)
    output = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    enhancement_warnings.extend(_infer_neutral_enhancement_warnings(output))
    output.attrs["enhancement_warnings"] = _dedupe_enhancement_warnings(enhancement_warnings)
    output.attrs["data_source_status"] = {
        "历史行情": _summarize_sources(history_sources),
        "资金面": _source_label(capital_status),
        "基本面/估值": _source_label(fundamental_status),
        "政策新闻情绪": _source_label(policy_status),
    }
    return output


def build_sample_feature_frame(symbols: Iterable[str], start_date: object, end_date: object) -> pd.DataFrame:
    from .data_provider import SAMPLE_NAMES, generate_sample_market_indices, generate_sample_stock_history

    market_indices = generate_sample_market_indices(start_date, end_date)
    benchmark = market_indices[market_indices["index_symbol"].eq("sh000300")][["date", "close"]]
    frames = []
    for symbol in symbols:
        normalized_symbol = str(symbol).zfill(6)[-6:]
        history = generate_sample_stock_history(normalized_symbol, start_date, end_date)
        history["name"] = SAMPLE_NAMES.get(normalized_symbol, normalized_symbol)
        features = add_market_environment(add_technical_indicators(history), market_indices)
        features = add_v11_enhanced_factors(features)
        frames.append(generate_labels(features, benchmark))
    output = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    output.attrs["enhancement_warnings"] = ["当前为示例数据，V1.1 增强因子使用中性值"]
    output.attrs["data_source_status"] = {
        "历史行情": "示例数据",
        "资金面": "中性值",
        "基本面/估值": "中性值",
        "政策新闻情绪": "中性值",
    }
    return output
