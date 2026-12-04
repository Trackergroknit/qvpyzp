# free signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor

from .features import (
    CAPITAL_FLOW_FEATURE_COLUMNS,
    DEFAULT_FEATURE_COLUMNS,
    ENHANCED_NEUTRAL_VALUES,
    FUNDAMENTAL_FEATURE_COLUMNS,
    POLICY_SENTIMENT_FEATURE_COLUMNS,
    TECHNICAL_FEATURE_COLUMNS,
    build_feature_frame,
    factor_group_availability,
    field_availability_frame,
)


PERCENT_FEATURES = {
    "return_1d",
    "return_5d",
    "return_10d",
    "return_20d",
    "ma_bias_5",
    "ma_bias_20",
    "boll_position",
    "atr_14",
    "volatility_20",
    "max_drawdown_20",
    "volume_ratio_5",
    "amount_percentile_20",
    "trend_strength_20",
    "market_return_1d",
    "market_return_5d",
    "main_net_inflow_ratio",
    "margin_balance_change",
    "amount_spike",
    "roe",
    "revenue_growth",
    "profit_growth",
    "industry_valuation_percentile",
}

CURRENCY_FEATURES = {
    "main_net_inflow",
    "northbound_net_buy",
    "margin_buy_amount",
}

SCORE_COMPONENT_COLUMNS = [
    "technical_score",
    "capital_score",
    "fundamental_score",
    "sentiment_score",
]

FEATURE_LABELS = {
    "return_1d": ("近1日收益率", "上升", "下降"),
    "return_5d": ("近5日收益率", "上升", "下降"),
    "return_10d": ("近10日收益率", "上升", "下降"),
    "return_20d": ("近20日收益率", "上升", "下降"),
    "ma_bias_5": ("5日均线偏离", "价格高于均线", "价格低于均线"),
    "ma_bias_20": ("20日均线偏离", "价格高于均线", "价格低于均线"),
    "macd": ("MACD趋势动能", "增强", "减弱"),
    "macd_signal": ("MACD信号线", "抬升", "回落"),
    "macd_hist": ("MACD柱状差", "多头动能增加", "空头压力增加"),
    "rsi_14": ("RSI强弱指标", "偏强", "偏弱"),
    "boll_position": ("布林带位置", "靠近上轨", "靠近下轨"),
    "atr_14": ("平均真实波幅", "扩大", "收窄"),
    "volatility_20": ("近20日波动率", "偏高", "较低"),
    "max_drawdown_20": ("近20日最大回撤", "回撤压力较小", "回撤压力较大"),
    "volume_ratio_5": ("5日量能比", "放量", "缩量"),
    "amount_percentile_20": ("20日成交额分位", "成交活跃", "成交偏冷"),
    "trend_strength_20": ("20日趋势强度", "趋势走强", "趋势走弱"),
    "market_return_1d": ("近1日市场环境", "走强", "走弱"),
    "market_return_5d": ("近5日市场环境", "走强", "走弱"),
    "main_net_inflow": ("主力净流入", "净流入", "净流出"),
    "main_net_inflow_ratio": ("主力净流入占比", "提升", "下降"),
    "northbound_net_buy": ("北向资金净买入", "净流入", "净流出"),
    "margin_balance_change": ("融资余额变化", "增加", "下降"),
    "margin_buy_amount": ("融资买入额", "增加", "减少"),
    "amount_spike": ("成交额异动", "放大", "收缩"),
    "pe_ttm": ("市盈率PE", "估值偏高", "估值偏低"),
    "pb": ("市净率PB", "估值偏高", "估值偏低"),
    "roe": ("ROE", "盈利质量较强", "盈利质量偏弱"),
    "revenue_growth": ("营收同比增长", "增长", "下滑"),
    "profit_growth": ("净利润同比增长", "增长", "下滑"),
    "industry_valuation_percentile": ("行业估值分位", "偏高", "偏低"),
    "policy_sentiment_score": ("政策新闻情绪", "偏正", "偏负"),
    "china_policy_sentiment": ("中国政策情绪", "偏正", "偏负"),
    "us_policy_sentiment": ("美国政策情绪", "偏正", "偏负"),
    "europe_policy_sentiment": ("欧洲政策情绪", "偏正", "偏负"),
    "geopolitical_risk_score": ("地缘风险", "升温", "缓和"),
}


@dataclass
class RecommendationBundle:
    model: object
    feature_columns: List[str]
    feature_importance: pd.Series
    trained_with_random_forest: bool
    return_model: object


class HeuristicProbabilityModel:
    """Fallback scorer for very small or one-class samples."""

    def __init__(self, feature_columns: List[str]):
        self.feature_columns = feature_columns
        self.feature_importances_ = np.ones(len(feature_columns)) / max(len(feature_columns), 1)

    def predict_proba(self, frame: pd.DataFrame) -> np.ndarray:
        x = frame.reindex(columns=self.feature_columns).fillna(0.0)
        score = (
            x.get("return_5d", 0) * 4
            + x.get("trend_strength_20", 0) * 5
            + x.get("market_return_5d", 0) * 2
            - x.get("volatility_20", 0) * 3
            + (0.5 - (x.get("rsi_14", 50) - 50).abs() / 100)
        )
        probability = 1 / (1 + np.exp(-score.astype(float)))
        return np.column_stack([1 - probability, probability])


class BaselineReturnModel:
    """Fallback expected-return model for very small or missing return labels."""

    def __init__(self, expected_return: float = 0.0):
        self.expected_return = float(expected_return)

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        return np.repeat(self.expected_return, len(frame))


def _numeric_series(frame: pd.DataFrame, column: str, default: float = 0.0) -> pd.Series:
    if column not in frame.columns:
        return pd.Series(default, index=frame.index, dtype=float)
    return pd.to_numeric(frame[column], errors="coerce").fillna(default).astype(float)


def _signed_score(frame: pd.DataFrame, column: str, scale: float, default: float = 0.0) -> pd.Series:
    values = _numeric_series(frame, column, default=default)
    return (50 + 50 * np.tanh(values / scale)).clip(0, 100)


def _score_average(parts: List[pd.Series], index: pd.Index) -> pd.Series:
    if not parts:
        return pd.Series(50.0, index=index)
    return pd.concat(parts, axis=1).mean(axis=1).clip(0, 100)


def _component_scores(frame: pd.DataFrame) -> pd.DataFrame:
    technical_parts = [
        _signed_score(frame, "return_5d", 0.06),
        _signed_score(frame, "return_20d", 0.12),
        _signed_score(frame, "trend_strength_20", 0.05),
        _signed_score(frame, "ma_bias_20", 0.08),
        (100 - (_numeric_series(frame, "rsi_14", 50) - 55).abs() * 2).clip(0, 100),
        (100 - _numeric_series(frame, "volatility_20", 0.02).clip(0, 0.08) / 0.08 * 100).clip(0, 100),
        (100 - _numeric_series(frame, "max_drawdown_20", 0).abs().clip(0, 0.2) / 0.2 * 100).clip(0, 100),
    ]
    capital_parts = [
        _signed_score(frame, "main_net_inflow_ratio", 0.05),
        _signed_score(frame, "northbound_net_buy", 100000000.0),
        _signed_score(frame, "margin_balance_change", 0.03),
        _signed_score(frame, "amount_spike", 0.4),
    ]
    pe = _numeric_series(frame, "pe_ttm", 0)
    pb = _numeric_series(frame, "pb", 0)
    pe_score = pd.Series(np.where(pe > 0, 100 - pe.clip(0, 80) / 80 * 100, 50), index=frame.index)
    pb_score = pd.Series(np.where(pb > 0, 100 - pb.clip(0, 10) / 10 * 100, 50), index=frame.index)
    fundamental_parts = [
        pe_score,
        pb_score,
        _signed_score(frame, "roe", 0.15),
        _signed_score(frame, "revenue_growth", 0.3),
        _signed_score(frame, "profit_growth", 0.3),
        ((1 - _numeric_series(frame, "industry_valuation_percentile", 0.5).clip(0, 1)) * 100).clip(0, 100),
    ]
    sentiment_parts = [
        _signed_score(frame, "policy_sentiment_score", 0.6),
        _signed_score(frame, "china_policy_sentiment", 0.6),
        _signed_score(frame, "us_policy_sentiment", 0.6),
        _signed_score(frame, "europe_policy_sentiment", 0.6),
        (100 - _numeric_series(frame, "geopolitical_risk_score", 0).clip(0, 1) * 100).clip(0, 100),
    ]
    return pd.DataFrame(
        {
            "technical_score": _score_average(technical_parts, frame.index),
            "capital_score": _score_average(capital_parts, frame.index),
            "fundamental_score": _score_average(fundamental_parts, frame.index),
            "sentiment_score": _score_average(sentiment_parts, frame.index),
        },
        index=frame.index,
    )


def _risk_penalty(frame: pd.DataFrame) -> pd.Series:
    volatility = _numeric_series(frame, "volatility_20", 0)
    drawdown = _numeric_series(frame, "max_drawdown_20", 0).abs()
    amount_percentile = _numeric_series(frame, "amount_percentile_20", 0.5)
    liquidity_penalty = (0.35 - amount_percentile).clip(lower=0) * 8
    penalty = volatility.clip(0, 0.08) * 125 + drawdown.clip(0, 0.2) * 45 + liquidity_penalty
    return penalty.clip(0, 20)


RISK_BREAKDOWN_COLUMNS = [
    "volatility_risk",
    "drawdown_risk",
    "liquidity_risk",
    "gap_risk",
    "limit_up_down_risk",
    "sector_concentration_risk",
    "beta_risk",
    "data_quality_risk",
]


def build_risk_breakdown(scored_frame: pd.DataFrame) -> pd.DataFrame:
    """Create row-level normalized risk details for the V2.1 risk panel."""
    if scored_frame.empty:
        return pd.DataFrame(columns=RISK_BREAKDOWN_COLUMNS)
    frame = scored_frame.copy()
    volatility = _numeric_series(frame, "volatility_20", 0)
    drawdown = _numeric_series(frame, "max_drawdown_20", 0).abs()
    amount_percentile = _numeric_series(frame, "amount_percentile_20", 0.5)
    return_1d = _numeric_series(frame, "return_1d", 0).abs()
    market_return_5d = _numeric_series(frame, "market_return_5d", 0).abs()
    data_completeness = _numeric_series(frame, "data_completeness", 1.0)
    return pd.DataFrame(
        {
            "volatility_risk": (volatility / 0.06).clip(0, 1),
            "drawdown_risk": (drawdown / 0.15).clip(0, 1),
            "liquidity_risk": ((0.35 - amount_percentile) / 0.35).clip(0, 1),
            "gap_risk": ((return_1d - 0.03) / 0.07).clip(0, 1),
            "limit_up_down_risk": (return_1d >= 0.095).astype(float),
            "sector_concentration_risk": pd.Series(0.0, index=frame.index),
            "beta_risk": (market_return_5d / 0.08).clip(0, 1),
            "data_quality_risk": (1 - data_completeness).clip(0, 1),
        },
        index=frame.index,
    )


def _row_availability(frame: pd.DataFrame, columns: List[str], neutral_aware: bool = False) -> pd.Series:
    available = field_availability_frame(frame, columns, neutral_aware=neutral_aware)
    if frame.empty or available.empty:
        return pd.Series(0.0, index=frame.index)
    return available.mean(axis=1).fillna(0.0).clip(0, 1)


def _group_availability_series(frame: pd.DataFrame) -> dict:
    return {
        "technical_availability": _row_availability(frame, TECHNICAL_FEATURE_COLUMNS, neutral_aware=False),
        "capital_availability": _row_availability(frame, CAPITAL_FLOW_FEATURE_COLUMNS, neutral_aware=True),
        "fundamental_availability": _row_availability(frame, FUNDAMENTAL_FEATURE_COLUMNS, neutral_aware=True),
        "policy_availability": _row_availability(frame, POLICY_SENTIMENT_FEATURE_COLUMNS, neutral_aware=True),
    }


def _data_completeness(frame: pd.DataFrame) -> pd.Series:
    availability = _group_availability_series(frame)
    technical = availability["technical_availability"]
    capital = availability["capital_availability"]
    fundamental = availability["fundamental_availability"]
    policy = availability["policy_availability"]
    return (technical * 0.45 + capital * 0.2 + fundamental * 0.2 + policy * 0.15).clip(0, 1)


def _missing_fields_for_row(available: pd.DataFrame, row_index: object) -> list:
    if available.empty or row_index not in available.index:
        return []
    row = available.loc[row_index]
    return [column for column, is_available in row.items() if not bool(is_available)]


def _data_quality_reasons(frame: pd.DataFrame) -> pd.Series:
    capital = field_availability_frame(frame, CAPITAL_FLOW_FEATURE_COLUMNS, neutral_aware=True)
    fundamental = field_availability_frame(frame, FUNDAMENTAL_FEATURE_COLUMNS, neutral_aware=True)
    policy = field_availability_frame(frame, POLICY_SENTIMENT_FEATURE_COLUMNS, neutral_aware=True)
    group_specs = [
        ("资金面", capital),
        ("基本面/估值", fundamental),
        ("政策新闻情绪", policy),
    ]
    reasons = []
    for index in frame.index:
        parts = []
        for label, available in group_specs:
            if available.empty:
                parts.append(f"{label}缺失")
                continue
            missing = _missing_fields_for_row(available, index)
            if not missing:
                continue
            if len(missing) == len(available.columns):
                parts.append(f"{label}缺失")
            else:
                parts.append(f"{label}部分缺失：{'、'.join(missing)}")
        reasons.append("；".join(parts) if parts else "数据完整")
    return pd.Series(reasons, index=frame.index, dtype=object)


def _predicted_return_bounds(frame: pd.DataFrame, predicted_returns: np.ndarray) -> tuple[pd.Series, pd.Series]:
    predicted = pd.Series(predicted_returns, index=frame.index, dtype=float)
    volatility = _numeric_series(frame, "volatility_20", 0.01).clip(lower=0.005)
    uncertainty = np.maximum(0.015, volatility * np.sqrt(5) * 1.15 + predicted.abs() * 0.25)
    return (predicted - uncertainty).clip(-1, 1), (predicted + uncertainty).clip(-1, 1)


def _position_suggestion(score: float, risk: str, completeness: float) -> str:
    if completeness < 0.45:
        return "0%-5%"
    if score >= 80 and risk != "高":
        return "10%-20%"
    if score >= 60:
        return "0%-10%"
    return "0%"


def recommendation_label(score: float) -> str:
    if score >= 80:
        return "强推荐"
    if score >= 60:
        return "观察"
    return "不推荐"


def _recent_score_history(scored_frame: pd.DataFrame, max_trading_days: int = 252) -> pd.Series:
    if scored_frame.empty or "buy_score" not in scored_frame.columns:
        return pd.Series(dtype=float)
    frame = scored_frame.copy()
    if "date" in frame.columns:
        frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
        recent_dates = frame["date"].dropna().sort_values().drop_duplicates().tail(max_trading_days)
        if not recent_dates.empty:
            frame = frame[frame["date"].isin(recent_dates)]
    return pd.to_numeric(frame["buy_score"], errors="coerce").dropna().astype(float)


def calculate_dynamic_thresholds(scored_frame: pd.DataFrame) -> dict:
    """Build bounded dynamic label thresholds from recent historical score distribution."""
    scores = _recent_score_history(scored_frame)
    if scores.empty:
        strong_threshold = 80.0
        observe_threshold = 60.0
    else:
        strong_threshold = float(scores.quantile(0.88))
        observe_threshold = float(scores.quantile(0.62))
    observe_threshold = float(np.clip(observe_threshold, 45, 65))
    strong_threshold = float(np.clip(strong_threshold, 65, 85))
    strong_threshold = max(strong_threshold, observe_threshold + 8)
    return {
        "strong_threshold": round(strong_threshold, 1),
        "observe_threshold": round(observe_threshold, 1),
        "strong_percentile": 0.88,
        "observe_percentile": 0.62,
        "method": "历史分位动态阈值",
    }


def _score_percentiles(scores: pd.Series, history_scores: pd.Series) -> pd.Series:
    clean_history = pd.to_numeric(history_scores, errors="coerce").dropna().sort_values().to_numpy(dtype=float)
    if clean_history.size == 0:
        return pd.Series(0.0, index=scores.index)
    values = pd.to_numeric(scores, errors="coerce").fillna(0.0).to_numpy(dtype=float)
    ranks = np.searchsorted(clean_history, values, side="right") / clean_history.size
    return pd.Series(ranks, index=scores.index).clip(0, 1)


def _dynamic_reason(label: str, row: pd.Series, strong_threshold: float, observe_threshold: float) -> str:
    score = float(row.get("buy_score", 0) or 0)
    percentile = float(row.get("score_percentile", 0) or 0)
    risk = str(row.get("risk_level", ""))
    completeness = float(row.get("data_completeness", 0) or 0)
    risk_adjusted = float(row.get("risk_adjusted_expected_return", 0) or 0)
    if completeness < 0.35:
        return f"数据不足，动态阈值不提升：完整度 {completeness:.0%}"
    if label == "强推荐":
        return f"达到动态阈值 {strong_threshold:.1f}，历史分位 {percentile:.0%}，风险调整收益为正"
    if label == "观察":
        if risk == "高":
            return f"达到动态阈值 {observe_threshold:.1f}，但高风险，降为观察"
        if risk_adjusted < 0:
            return f"达到动态阈值 {observe_threshold:.1f}，但风险调整收益偏弱，列为观察"
        return f"达到动态阈值 {observe_threshold:.1f}，风险可控，历史分位 {percentile:.0%}"
    return f"未达到动态阈值 {observe_threshold:.1f}，当前分数 {score:.0f}"


def apply_dynamic_recommendation_labels(
    current_scores: pd.DataFrame,
    historical_scores: Optional[pd.DataFrame] = None,
) -> tuple[pd.DataFrame, dict]:
    """Assign recommendation labels using bounded dynamic thresholds and risk gates."""
    current = current_scores.copy()
    thresholds = calculate_dynamic_thresholds(historical_scores if historical_scores is not None else current)
    for column, default in [
        ("score_percentile", 0.0),
        ("relative_rank", 0),
        ("dynamic_label_reason", ""),
        ("recommendation_label", "不推荐"),
    ]:
        if current.empty and column not in current.columns:
            current[column] = pd.Series(dtype=type(default))
    if current.empty:
        return current, thresholds

    history = historical_scores if historical_scores is not None and not historical_scores.empty else current
    history_scores = _recent_score_history(history)
    scores = pd.to_numeric(current.get("buy_score", 0), errors="coerce").fillna(0.0)
    current["score_percentile"] = _score_percentiles(scores, history_scores)
    current["relative_rank"] = scores.rank(ascending=False, method="first").astype(int)

    strong_threshold = float(thresholds["strong_threshold"])
    observe_threshold = float(thresholds["observe_threshold"])
    risk = current.get("risk_level", pd.Series("", index=current.index)).astype(str)
    completeness = pd.to_numeric(current.get("data_completeness", 0), errors="coerce").fillna(0.0)
    risk_adjusted = pd.to_numeric(current.get("risk_adjusted_expected_return", 0), errors="coerce").fillna(0.0)
    predicted_return = pd.to_numeric(current.get("predicted_return_5d", 0), errors="coerce").fillna(0.0)

    data_ok = completeness >= 0.35
    data_strong = completeness >= 0.55
    high_rank_strong = (scores >= strong_threshold) | (current["score_percentile"] >= thresholds["strong_percentile"])
    high_rank_observe = (scores >= observe_threshold) | (current["score_percentile"] >= thresholds["observe_percentile"])
    strong_mask = high_rank_strong & risk.ne("高") & data_strong & (risk_adjusted > 0)
    observe_mask = (
        high_rank_observe
        & data_ok
        & ~strong_mask
        & ((risk_adjusted >= -0.06) | (predicted_return >= -0.03))
    )

    current["recommendation_label"] = "不推荐"
    current.loc[observe_mask, "recommendation_label"] = "观察"
    current.loc[strong_mask, "recommendation_label"] = "强推荐"

    if current["recommendation_label"].eq("不推荐").all() and bool(data_ok.any()):
        fallback_candidates = current.loc[data_ok & ((risk_adjusted >= -0.08) | (predicted_return >= -0.04))].copy()
        if not fallback_candidates.empty:
            best_index = fallback_candidates.sort_values(["buy_score", "score_percentile"], ascending=False).index[0]
            current.loc[best_index, "recommendation_label"] = "观察"

    current["dynamic_label_reason"] = current.apply(
        lambda row: _dynamic_reason(str(row.get("recommendation_label", "不推荐")), row, strong_threshold, observe_threshold),
        axis=1,
    )
    if "position_suggestion" in current.columns:
        observe_low_position = current["recommendation_label"].eq("观察") & current["position_suggestion"].eq("0%")
        current.loc[observe_low_position & (completeness >= 0.45), "position_suggestion"] = "0%-5%"
    return current, thresholds


def risk_level(row: pd.Series) -> str:
    volatility = float(row.get("volatility_20", 0) or 0)
    drawdown = float(row.get("max_drawdown_20", 0) or 0)
    if volatility >= 0.045 or drawdown <= -0.12:
        return "高"
    if volatility >= 0.025 or drawdown <= -0.07:
        return "中"
    return "低"


def _format_factor_value(column: str, value: float) -> str:
    if column in PERCENT_FEATURES:
        return f"{value:.2%}"
    if column in CURRENCY_FEATURES:
        return f"{value:,.2f}"
    if column == "rsi_14":
        return f"{value:.1f}"
    return f"{value:.4f}"


def explain_factor(column: str, value: float) -> str:
    """Return a readable Chinese explanation for a model feature value."""
    if pd.isna(value):
        return "该因素暂无有效数据"

    numeric_value = float(value)
    label, positive_word, negative_word = FEATURE_LABELS.get(column, ("模型因子", "影响偏正", "影响偏负"))
    if column == "volatility_20":
        direction = "偏高" if numeric_value >= 0.04 else "较低" if numeric_value <= 0.02 else "适中"
    elif column == "rsi_14":
        direction = "偏强" if numeric_value >= 55 else "偏弱" if numeric_value <= 45 else "中性"
    elif column == "boll_position":
        direction = "靠近上轨" if numeric_value >= 0.7 else "靠近下轨" if numeric_value <= 0.3 else "处于中轨附近"
    elif column == "amount_percentile_20":
        direction = "成交活跃" if numeric_value >= 0.7 else "成交偏冷" if numeric_value <= 0.3 else "成交正常"
    elif column == "volume_ratio_5":
        direction = "放量" if numeric_value >= 1 else "缩量"
    elif column == "max_drawdown_20":
        direction = "回撤压力较小" if numeric_value >= -0.05 else "回撤压力较大"
    elif column == "industry_valuation_percentile":
        direction = "偏低" if numeric_value <= 0.35 else "偏高" if numeric_value >= 0.7 else "适中"
    elif column in {"policy_sentiment_score", "china_policy_sentiment", "us_policy_sentiment", "europe_policy_sentiment"}:
        direction = "偏正" if numeric_value > 0.05 else "偏负" if numeric_value < -0.05 else "中性"
    elif column == "geopolitical_risk_score":
        direction = "升温" if numeric_value > 0.1 else "缓和"
    elif column in {"pe_ttm", "pb"}:
        direction = "估值偏高" if numeric_value > 0 else "估值暂无有效数据"
    else:
        direction = positive_word if numeric_value >= 0 else negative_word
    return f"{label}{direction} {_format_factor_value(column, numeric_value)}"


def _available_feature_columns(frame: pd.DataFrame) -> List[str]:
    return [column for column in DEFAULT_FEATURE_COLUMNS if column in frame.columns]


def _prepare_features(frame: pd.DataFrame, feature_columns: List[str]) -> pd.DataFrame:
    x = frame.reindex(columns=feature_columns).replace([np.inf, -np.inf], np.nan)
    medians = x.median(numeric_only=True).fillna(0.0)
    return x.fillna(medians).fillna(0.0)


def train_recommendation_model(feature_frame: pd.DataFrame) -> RecommendationBundle:
    feature_columns = _available_feature_columns(feature_frame)
    if not feature_columns:
        raise ValueError("No supported feature columns are available for model training.")

    return_model = _train_return_model(feature_frame, feature_columns)
    train_frame = feature_frame.dropna(subset=["target_buy"]).copy()
    x = _prepare_features(train_frame, feature_columns)
    y = train_frame["target_buy"].astype(int) if not train_frame.empty else pd.Series(dtype=int)

    if len(train_frame) < 20 or y.nunique() < 2:
        model = HeuristicProbabilityModel(feature_columns)
        importance = pd.Series(model.feature_importances_, index=feature_columns).sort_values(ascending=False)
        return RecommendationBundle(model, feature_columns, importance, False, return_model)

    model = RandomForestClassifier(
        n_estimators=120,
        random_state=42,
        class_weight="balanced",
        min_samples_leaf=3,
        n_jobs=-1,
    )
    model.fit(x, y)
    importance = pd.Series(model.feature_importances_, index=feature_columns).sort_values(ascending=False)
    return RecommendationBundle(model, feature_columns, importance, True, return_model)


def _train_return_model(feature_frame: pd.DataFrame, feature_columns: List[str]) -> object:
    if "future_return_5d" not in feature_frame.columns:
        return BaselineReturnModel(0.0)
    train_frame = feature_frame.dropna(subset=["future_return_5d"]).copy()
    if train_frame.empty:
        return BaselineReturnModel(0.0)
    y = pd.to_numeric(train_frame["future_return_5d"], errors="coerce")
    train_frame = train_frame.loc[y.notna()].copy()
    y = y.dropna().astype(float)
    if len(train_frame) < 20 or y.nunique() < 2:
        return BaselineReturnModel(float(y.median()) if not y.empty else 0.0)
    model = RandomForestRegressor(
        n_estimators=120,
        random_state=42,
        min_samples_leaf=3,
        n_jobs=-1,
    )
    model.fit(_prepare_features(train_frame, feature_columns), y)
    return model


def _predict_probabilities(frame: pd.DataFrame, bundle: RecommendationBundle) -> np.ndarray:
    x = _prepare_features(frame, bundle.feature_columns)
    probabilities = bundle.model.predict_proba(x)
    if probabilities.shape[1] == 1:
        return np.repeat(probabilities[:, 0], len(frame))
    return probabilities[:, 1]


def _predict_expected_returns(frame: pd.DataFrame, bundle: RecommendationBundle) -> np.ndarray:
    x = _prepare_features(frame, bundle.feature_columns)
    predicted = bundle.return_model.predict(x)
    return np.nan_to_num(np.asarray(predicted, dtype=float), nan=0.0, posinf=0.0, neginf=0.0)


def _top_factors(row: pd.Series, bundle: RecommendationBundle, limit: int = 3) -> List[str]:
    factors = []
    for column in bundle.feature_importance.head(limit).index:
        value = row.get(column)
        if pd.isna(value):
            continue
        factors.append(explain_factor(column, float(value)))
    return factors


def _attach_scores(frame: pd.DataFrame, probabilities: np.ndarray, predicted_returns: np.ndarray, bundle: RecommendationBundle) -> pd.DataFrame:
    scored = frame.copy()
    scored["buy_probability"] = np.clip(probabilities, 0, 1)
    components = _component_scores(scored)
    for column in SCORE_COMPONENT_COLUMNS:
        scored[column] = components[column]
    scored["risk_penalty"] = _risk_penalty(scored)
    factor_score = (
        scored["technical_score"] * 0.35
        + scored["capital_score"] * 0.25
        + scored["fundamental_score"] * 0.20
        + scored["sentiment_score"] * 0.10
        - scored["risk_penalty"]
    ).clip(0, 100)
    probability_score = scored["buy_probability"] * 100
    scored["buy_score"] = (probability_score * 0.55 + factor_score * 0.45).clip(0, 100).round().astype(int)
    scored["predicted_return_5d"] = np.clip(predicted_returns, -1, 1)
    low, high = _predicted_return_bounds(scored, predicted_returns)
    scored["predicted_return_5d_low"] = low
    scored["predicted_return_5d_high"] = high
    scored["predicted_return_range"] = scored.apply(
        lambda row: f"{row['predicted_return_5d_low']:.2%} ~ {row['predicted_return_5d_high']:.2%}",
        axis=1,
    )
    group_availability = _group_availability_series(scored)
    for column, values in group_availability.items():
        scored[column] = values
    scored["data_completeness"] = (
        scored["technical_availability"] * 0.45
        + scored["capital_availability"] * 0.2
        + scored["fundamental_availability"] * 0.2
        + scored["policy_availability"] * 0.15
    ).clip(0, 1)
    scored["data_quality_reason"] = _data_quality_reasons(scored)
    risk_breakdown = build_risk_breakdown(scored)
    for column in RISK_BREAKDOWN_COLUMNS:
        scored[column] = risk_breakdown[column]
    raw_confidence = (scored["buy_probability"] - 0.5).abs().mul(2).clip(0, 1)
    scored["model_confidence"] = (raw_confidence * (0.5 + scored["data_completeness"] * 0.5)).clip(0, 1)
    scored["confidence"] = scored["model_confidence"]
    scored["expected_excess_return_5d"] = scored["predicted_return_5d"] - _numeric_series(scored, "market_return_5d", 0)
    scored["risk_adjusted_expected_return"] = scored["expected_excess_return_5d"] - scored["risk_penalty"] / 100
    scored["risk_level"] = scored.apply(risk_level, axis=1)
    scored["recommendation_label"] = scored["buy_score"].map(recommendation_label)
    low_quality = (scored["data_completeness"] < 0.45) & scored["recommendation_label"].eq("强推荐")
    scored.loc[low_quality, "recommendation_label"] = "观察"
    scored["position_suggestion"] = scored.apply(
        lambda row: _position_suggestion(float(row["buy_score"]), str(row["risk_level"]), float(row["data_completeness"])),
        axis=1,
    )
    scored["top_factors"] = scored.apply(lambda row: _top_factors(row, bundle), axis=1)
    return scored


def _score_frame(feature_frame: pd.DataFrame, bundle: RecommendationBundle) -> pd.DataFrame:
    if feature_frame.empty:
        return feature_frame.copy()
    probabilities = _predict_probabilities(feature_frame, bundle)
    predicted_returns = _predict_expected_returns(feature_frame, bundle)
    return _attach_scores(feature_frame, probabilities, predicted_returns, bundle)


def score_latest_recommendations(feature_frame: pd.DataFrame, bundle: RecommendationBundle) -> pd.DataFrame:
    if feature_frame.empty:
        return pd.DataFrame(
            columns=[
                "symbol",
                "name",
                "buy_score",
                "buy_probability",
                "confidence",
                "risk_level",
                "recommendation_label",
                "score_percentile",
                "relative_rank",
                "dynamic_label_reason",
                "top_factors",
            ]
        )
    scored_history = _score_frame(feature_frame, bundle)
    scored = scored_history.sort_values("date").groupby("symbol", as_index=False).tail(1).reset_index(drop=True)
    scored, _ = apply_dynamic_recommendation_labels(scored, scored_history)
    if "name" not in scored.columns:
        scored["name"] = scored["symbol"]
    display_columns = [
        "symbol",
        "name",
        "close",
        "buy_score",
        "technical_score",
        "capital_score",
        "fundamental_score",
        "sentiment_score",
        "risk_penalty",
        "buy_probability",
        "predicted_return_5d",
        "predicted_return_5d_low",
        "predicted_return_5d_high",
        "predicted_return_range",
        "expected_excess_return_5d",
        "risk_adjusted_expected_return",
        "model_confidence",
        "data_completeness",
        "technical_availability",
        "capital_availability",
        "fundamental_availability",
        "policy_availability",
        "data_quality_reason",
        "confidence",
        "risk_level",
        "position_suggestion",
        "recommendation_label",
        "score_percentile",
        "relative_rank",
        "dynamic_label_reason",
        "top_factors",
    ]
    return scored.reindex(columns=display_columns).sort_values("buy_score", ascending=False).reset_index(drop=True)


def _walk_forward_status(feature_frame: pd.DataFrame) -> dict:
    labeled = feature_frame.dropna(subset=["target_buy"]).sort_values("date").reset_index(drop=True)
    if len(labeled) < 40 or labeled["target_buy"].nunique() < 2:
        return {
            "validation_method": "样本不足，暂未执行样本外验证",
            "out_of_sample_win_rate": 0.0,
            "out_of_sample_excess_return": 0.0,
        }
    split = max(int(len(labeled) * 0.75), 20)
    if split >= len(labeled):
        split = len(labeled) - 1
    train_frame = labeled.iloc[:split].copy()
    validation_frame = labeled.iloc[split:].copy()
    if train_frame["target_buy"].nunique() < 2 or validation_frame.empty:
        return {
            "validation_method": "样本类别不足，暂未执行样本外验证",
            "out_of_sample_win_rate": 0.0,
            "out_of_sample_excess_return": 0.0,
        }
    validation_bundle = train_recommendation_model(train_frame)
    probabilities = _predict_probabilities(validation_frame, validation_bundle)
    predictions = probabilities >= 0.5
    actual = validation_frame["target_buy"].astype(bool).to_numpy()
    future_return = pd.to_numeric(validation_frame.get("future_return_5d", 0), errors="coerce").fillna(0.0)
    if "benchmark_future_return" in validation_frame.columns:
        benchmark_return = pd.to_numeric(validation_frame["benchmark_future_return"], errors="coerce").fillna(0.0)
    else:
        benchmark_return = pd.Series(0.0, index=validation_frame.index)
    return {
        "validation_method": "时间序列留后验证",
        "out_of_sample_win_rate": float((predictions == actual).mean()),
        "out_of_sample_excess_return": float((future_return - benchmark_return).mean()),
    }


def build_model_status(feature_frame: pd.DataFrame, bundle: RecommendationBundle) -> dict:
    train_frame = feature_frame.dropna(subset=["target_buy"]) if "target_buy" in feature_frame.columns else pd.DataFrame()
    positive_label_rate = float(train_frame["target_buy"].astype(float).mean()) if not train_frame.empty else 0.0
    availability = factor_group_availability(feature_frame)
    validation = _walk_forward_status(feature_frame)
    scored_history = _score_frame(feature_frame, bundle)
    dynamic_thresholds = calculate_dynamic_thresholds(scored_history)
    return {
        "model_name": "RandomForest" if bundle.trained_with_random_forest else "Heuristic fallback",
        "training_mode": "RandomForest" if bundle.trained_with_random_forest else "Heuristic fallback",
        "train_sample_count": int(len(train_frame)),
        "positive_label_rate": float(np.clip(positive_label_rate, 0, 1)),
        "feature_availability_rate": availability["overall"],
        "factor_availability": availability,
        "dynamic_thresholds": dynamic_thresholds,
        **validation,
    }


def build_score_components(feature_frame: pd.DataFrame, model_bundle: RecommendationBundle) -> pd.DataFrame:
    scored = score_history(feature_frame, model_bundle)
    return scored.reindex(columns=["symbol", "date", "buy_score", *SCORE_COMPONENT_COLUMNS, "risk_penalty"])


def predict_return_interval(feature_frame: pd.DataFrame, model_bundle: RecommendationBundle) -> pd.DataFrame:
    predicted_returns = _predict_expected_returns(feature_frame, model_bundle)
    low, high = _predicted_return_bounds(feature_frame, predicted_returns)
    return pd.DataFrame(
        {
            "predicted_return_5d": predicted_returns,
            "predicted_return_5d_low": low,
            "predicted_return_5d_high": high,
        },
        index=feature_frame.index,
    )


def run_walk_forward_validation(feature_frame: pd.DataFrame) -> dict:
    return _walk_forward_status(feature_frame)


def build_recommendation_change_log(current_scores: pd.DataFrame, previous_scores: pd.DataFrame) -> pd.DataFrame:
    current = current_scores.copy()
    previous = previous_scores.copy()
    if current.empty:
        return pd.DataFrame()
    if previous.empty or "symbol" not in previous.columns:
        current["previous_buy_score"] = np.nan
        current["buy_score_change"] = np.nan
        current["previous_risk_level"] = ""
        current["risk_level_change"] = ""
        current["new_top_factors"] = current.get("top_factors", pd.Series([[]] * len(current))).apply(lambda value: list(value or []))
        current["removed_top_factors"] = [[] for _ in range(len(current))]
        return current
    previous = previous.drop_duplicates(subset=["symbol"], keep="last")
    merged = current.merge(
        previous[["symbol", "buy_score", "risk_level", "top_factors"]].rename(
            columns={
                "buy_score": "previous_buy_score",
                "risk_level": "previous_risk_level",
                "top_factors": "previous_top_factors",
            }
        ),
        on="symbol",
        how="left",
    )
    merged["buy_score_change"] = pd.to_numeric(merged["buy_score"], errors="coerce") - pd.to_numeric(
        merged["previous_buy_score"], errors="coerce"
    )
    merged["risk_level_change"] = merged.apply(
        lambda row: "" if pd.isna(row.get("previous_risk_level")) or row.get("previous_risk_level") == row.get("risk_level") else f"{row.get('previous_risk_level')} -> {row.get('risk_level')}",
        axis=1,
    )
    merged["new_top_factors"] = merged.apply(
        lambda row: list(set(row.get("top_factors") or []) - set(row.get("previous_top_factors") or [])),
        axis=1,
    )
    merged["removed_top_factors"] = merged.apply(
        lambda row: list(set(row.get("previous_top_factors") or []) - set(row.get("top_factors") or [])),
        axis=1,
    )
    return merged.drop(columns=["previous_top_factors"], errors="ignore")


def score_history(feature_frame: pd.DataFrame, bundle: RecommendationBundle) -> pd.DataFrame:
    if feature_frame.empty:
        return feature_frame.copy()
    scored = _score_frame(feature_frame, bundle)
    labeled, _ = apply_dynamic_recommendation_labels(scored, scored)
    return labeled


def score_recommendations(
    symbols: Iterable[str],
    start_date: Optional[object] = None,
    end_date: Optional[object] = None,
    provider: Optional[object] = None,
) -> pd.DataFrame:
    end = pd.to_datetime(end_date or pd.Timestamp.today())
    start = pd.to_datetime(start_date or (end - pd.Timedelta(days=420)))
    feature_frame = build_feature_frame(symbols, start, end, provider=provider)
    bundle = train_recommendation_model(feature_frame)
    return score_latest_recommendations(feature_frame, bundle)
