# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import numpy as np
import pandas as pd
from dash import Dash, Input, Output, State, callback_context, dash_table, dcc, html
from dash.exceptions import PreventUpdate

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from quant_dashboard.backtest import group_performance, run_realistic_backtest, summarize_backtest
from quant_dashboard.charts import (
    create_drawdown_figure,
    create_equity_figure,
    create_price_volume_figure,
    create_recommendation_figure,
)
from quant_dashboard.features import build_feature_frame, build_sample_feature_frame
from quant_dashboard.model import build_model_status, score_history, score_latest_recommendations, train_recommendation_model
from quant_dashboard.paper_trading import PaperTradingService
from quant_dashboard.daily_recommendation import DEFAULT_DB_PATH as DAILY_RECOMMENDATION_DB_PATH
from quant_dashboard.daily_recommendation import MarketDataStore


DEFAULT_SYMBOLS = ["000001", "600519", "300750", "601318", "000858", "600036", "002594", "600900", "601398", "300059"]
STATE_DIR = ROOT / "data" / "state"
SYMBOL_POOL_STATE_PATH = STATE_DIR / "observation_pool.json"
SYMBOL_POOL_HISTORY_PATH = STATE_DIR / "observation_pool_history.json"
PAPER_TRADING_DB_PATH = STATE_DIR / "paper_trading.sqlite3"
DAILY_RECOMMENDATION_STATE_PATH = ROOT / DAILY_RECOMMENDATION_DB_PATH
MAX_SYMBOL_POOL_HISTORY = 12


def normalize_symbol_items(items: object) -> List[str]:
    symbols = []
    if isinstance(items, str):
        source: Iterable[object] = items.replace("\n", ",").split(",")
    else:
        try:
            source = list(items or [])  # type: ignore[arg-type]
        except TypeError:
            source = [items]
    for item in source:
        digits = "".join(ch for ch in str(item) if ch.isdigit())
        if digits:
            symbols.append(digits.zfill(6)[-6:])
    deduped = []
    for symbol in symbols:
        if symbol not in deduped:
            deduped.append(symbol)
    return deduped


def parse_symbols(pool: str) -> List[str]:
    return normalize_symbol_items(pool) or DEFAULT_SYMBOLS.copy()


def format_symbol_pool(symbols: object) -> str:
    return ",".join(normalize_symbol_items(symbols) or DEFAULT_SYMBOLS)


def load_symbol_pool(path: Path = SYMBOL_POOL_STATE_PATH) -> List[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return DEFAULT_SYMBOLS.copy()
    if isinstance(data, dict):
        raw_symbols = data.get("symbols", [])
    else:
        raw_symbols = data
    return normalize_symbol_items(raw_symbols) or DEFAULT_SYMBOLS.copy()


def save_symbol_pool(symbols: object, path: Path = SYMBOL_POOL_STATE_PATH) -> List[str]:
    normalized = normalize_symbol_items(symbols) or DEFAULT_SYMBOLS.copy()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"symbols": normalized, "updated_at": datetime.now().isoformat(timespec="seconds")}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return normalized


def symbol_pool_history_label(symbols: object, name_map: Optional[Dict[str, str]] = None) -> str:
    normalized = normalize_symbol_items(symbols)
    if not normalized:
        return "空观察池"
    names = []
    name_map = name_map or {}
    for symbol in normalized[:3]:
        names.append(str(name_map.get(symbol) or symbol))
    label = "、".join(names)
    if len(normalized) > 3:
        label = f"{label} 等{len(normalized)}只"
    return label


def _normalize_history_entry(entry: object) -> Optional[Dict[str, object]]:
    if not isinstance(entry, dict):
        return None
    symbols = normalize_symbol_items(entry.get("symbols") or entry.get("value") or [])
    if not symbols:
        return None
    label = str(entry.get("label") or symbol_pool_history_label(symbols)).strip()
    updated_at = str(entry.get("updated_at") or "")
    return {"label": label, "symbols": symbols, "updated_at": updated_at}


def load_symbol_pool_history(path: Path = SYMBOL_POOL_HISTORY_PATH) -> List[Dict[str, object]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    raw_entries = data.get("history", data) if isinstance(data, dict) else data
    entries = []
    for raw_entry in raw_entries or []:
        entry = _normalize_history_entry(raw_entry)
        if entry is not None:
            entries.append(entry)
    return entries[:MAX_SYMBOL_POOL_HISTORY]


def save_symbol_pool_history(
    symbols: object,
    name_map: Optional[Dict[str, str]] = None,
    path: Path = SYMBOL_POOL_HISTORY_PATH,
    max_entries: int = MAX_SYMBOL_POOL_HISTORY,
) -> List[Dict[str, object]]:
    normalized = normalize_symbol_items(symbols)
    if not normalized:
        return load_symbol_pool_history(path=path)
    value = ",".join(normalized)
    existing = [entry for entry in load_symbol_pool_history(path=path) if ",".join(entry["symbols"]) != value]
    entry = {
        "label": symbol_pool_history_label(normalized, name_map=name_map),
        "symbols": normalized,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    history = [entry] + existing
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"history": history[:max_entries]}, ensure_ascii=False, indent=2), encoding="utf-8")
    return history[:max_entries]


def format_symbol_pool_history_options(history: Optional[List[Dict[str, object]]] = None) -> List[Dict[str, str]]:
    options = []
    for entry in history if history is not None else load_symbol_pool_history():
        symbols = normalize_symbol_items(entry.get("symbols", []))
        if not symbols:
            continue
        options.append({"label": str(entry.get("label") or symbol_pool_history_label(symbols)), "value": ",".join(symbols)})
    return options


def symbol_pool_value_from_history(value: object) -> str:
    return format_symbol_pool(normalize_symbol_items(value))


def detect_new_symbols(current_symbols: object, previous_symbols: object) -> List[str]:
    current = normalize_symbol_items(current_symbols)
    previous = set(normalize_symbol_items(previous_symbols))
    return [symbol for symbol in current if symbol not in previous]


RECOMMENDATION_COLUMNS = [
    {"name": "代码", "id": "symbol"},
    {"name": "名称", "id": "name"},
    {"name": "收盘价", "id": "close"},
    {"name": "推荐指数", "id": "buy_score"},
    {"name": "技术面分", "id": "technical_score"},
    {"name": "资金面分", "id": "capital_score"},
    {"name": "基本面/估值分", "id": "fundamental_score"},
    {"name": "政策情绪分", "id": "sentiment_score"},
    {"name": "风险扣分", "id": "risk_penalty"},
    {"name": "买入信号概率", "id": "buy_probability"},
    {"name": "预测5日收益", "id": "predicted_return_5d"},
    {"name": "预测区间", "id": "predicted_return_range"},
    {"name": "模型置信度", "id": "model_confidence"},
    {"name": "数据完整度", "id": "data_completeness"},
    {"name": "数据质量原因", "id": "data_quality_reason"},
    {"name": "风险", "id": "risk_level"},
    {"name": "仓位建议", "id": "position_suggestion"},
    {"name": "标签", "id": "recommendation_label"},
    {"name": "模拟交易", "id": "paper_trade_action"},
    {"name": "历史分位", "id": "score_percentile"},
    {"name": "池内排名", "id": "relative_rank"},
    {"name": "标签原因", "id": "dynamic_label_reason"},
    {"name": "主要驱动因素", "id": "top_factors"},
]

HEADER_METRIC_TOOLTIPS = {
    "大盘近1日": "观察池最新市场环境的平均近1日涨跌。正数代表短线环境偏暖，负数代表短线环境偏弱。",
    "大盘近5日": "观察池最新市场环境的平均近5日涨跌，用于观察最近一周左右的大盘趋势方向。",
    "北向资金": "观察池最新北向资金相关因子的平均值。正数代表净流入倾向，缺失时显示中性值。",
    "两融变化": "观察池最新融资余额变化因子的平均值。正数代表融资余额上升，负数代表融资余额下降。",
    "强势板块": "按板块平均推荐指数排序取最高板块，展示当前观察池里模型评分最强的板块方向。",
    "市场风险": "高风险标的数 / 观察池标的总数，用于快速判断观察池整体风险是否集中。",
}

RECOMMENDATION_TOOLTIPS = {
    "symbol": "股票代码，仅用于表格识别和点击切换图表。",
    "name": "股票名称。点击名称列可以切换下方个股图表。",
    "close": "最近一个交易日的收盘价。",
    "buy_score": "V2.1 推荐指数，由买入信号概率、多因子分和风险扣分共同生成。80-100为强推荐，60-79为观察，0-59为不推荐。",
    "technical_score": "技术面分，综合趋势、动量、RSI、波动率、回撤和量价状态。",
    "capital_score": "资金面分，综合主力净流入、北向资金、融资余额变化和成交额异动。",
    "fundamental_score": "基本面/估值分，综合 PE、PB、ROE、营收利润增长和行业估值分位。",
    "sentiment_score": "政策情绪分，综合中国、美国、欧洲政策新闻情绪和地缘风险。",
    "risk_penalty": "风险扣分，来自波动、回撤和成交活跃度不足等风险，最高扣20分。",
    "buy_probability": "买入信号概率：模型预测未来5日跑赢基准且回撤可控的概率，不等于确定上涨概率。",
    "predicted_return_5d": "模型估算买入并持有未来5个交易日的收益点估计。",
    "predicted_return_range": "根据近期波动率生成的预测5日收益区间，用于表达不确定性。",
    "model_confidence": "模型置信度，综合概率强度和数据完整度；数据缺失越多，置信度会下调。",
    "data_completeness": "数据完整度，结合数据源状态、缓存和中性兜底判断技术面、资金面、基本面/估值和政策情绪因子的可用程度。",
    "data_quality_reason": "数据完整度偏低时显示主要缺失因子组或字段；真实来源的0值不会直接判为缺失。",
    "risk_level": "风险等级由近20日波动率、最大回撤等风险项划分：低、中、高。",
    "position_suggestion": "观察仓位区间，仅用于风险提示，不构成实际交易指令。",
    "recommendation_label": "推荐标签：基于历史分位动态阈值、风险、预测收益和数据完整度综合甄别。",
    "paper_trade_action": "从当前推荐信号生成模拟交易候选单。候选单必须用户确认后才会模拟成交。",
    "score_percentile": "当前推荐指数在最近历史评分分布中的位置，分位越高代表相对越靠前。",
    "relative_rank": "当前观察池内按推荐指数从高到低的相对排名。",
    "dynamic_label_reason": "本次标签由动态阈值、风险、收益和数据完整度共同决定的主要原因。",
    "top_factors": "模型认为影响当前评分较大的主要驱动因子，使用中文描述因子方向。",
}

SYMBOL_SECTOR_OVERRIDES = {
    "000001": "银行",
    "600519": "白酒",
    "300750": "新能源",
    "601318": "保险",
    "000858": "白酒",
    "600036": "银行",
    "002594": "新能源车",
    "600900": "电力",
    "601398": "银行",
    "300059": "互联网金融",
    "000997": "电子信息",
    "300648": "电力设备",
    "601939": "银行",
    "601933": "零售",
}

SECTOR_NAME_KEYWORDS = {
    "银行": ["银行"],
    "白酒": ["茅台", "五粮液", "酒"],
    "新能源车": ["比亚迪"],
    "新能源": ["宁德", "锂", "光伏", "新能源"],
    "电力": ["电力", "水电", "能源"],
    "保险": ["保险", "平安"],
    "互联网金融": ["财富", "证券"],
    "电子信息": ["大陆", "电子", "信息"],
    "电力设备": ["星云", "设备"],
    "零售": ["超市", "零售"],
}


def infer_sector(symbol: object, name: object = "") -> str:
    normalized_symbol = normalize_symbol_items([symbol])
    symbol_text = normalized_symbol[0] if normalized_symbol else ""
    if symbol_text in SYMBOL_SECTOR_OVERRIDES:
        return SYMBOL_SECTOR_OVERRIDES[symbol_text]

    name_text = str(name or "")
    for sector, keywords in SECTOR_NAME_KEYWORDS.items():
        if any(keyword in name_text for keyword in keywords):
            return sector
    return "其他板块"


def _frame_to_records(frame: pd.DataFrame) -> List[Dict[str, object]]:
    if frame.empty:
        return []
    safe = frame.copy().replace([np.inf, -np.inf], np.nan)
    return json.loads(safe.to_json(orient="records", date_format="iso", force_ascii=False))


def _records_to_frame(records: Optional[List[Dict[str, object]]]) -> pd.DataFrame:
    frame = pd.DataFrame(records or [])
    if "date" in frame.columns:
        frame["date"] = pd.to_datetime(frame["date"])
    return frame


def format_recommendation_records(recommendations: pd.DataFrame) -> List[Dict[str, object]]:
    display = recommendations.copy()
    if display.empty:
        display = pd.DataFrame(columns=[column["id"] for column in RECOMMENDATION_COLUMNS])
    else:
        for column in ["technical_score", "capital_score", "fundamental_score", "sentiment_score", "risk_penalty"]:
            if column in display.columns:
                display[column] = display[column].map(lambda value: f"{value:.0f}" if pd.notna(value) else "")
        if "buy_probability" in display.columns:
            display["buy_probability"] = display["buy_probability"].map(lambda value: f"{value:.1%}")
        if "predicted_return_5d" in display.columns:
            display["predicted_return_5d"] = display["predicted_return_5d"].map(lambda value: f"{value:.2%}" if pd.notna(value) else "")
        if "model_confidence" in display.columns:
            display["model_confidence"] = display["model_confidence"].map(lambda value: f"{value:.1%}" if pd.notna(value) else "")
        if "data_completeness" in display.columns:
            display["data_completeness"] = display["data_completeness"].map(lambda value: f"{value:.1%}" if pd.notna(value) else "")
        if "score_percentile" in display.columns:
            display["score_percentile"] = display["score_percentile"].map(lambda value: f"{value:.1%}" if pd.notna(value) else "")
        if "relative_rank" in display.columns:
            display["relative_rank"] = display["relative_rank"].map(lambda value: f"{int(value)}" if pd.notna(value) else "")
        if "close" in display.columns:
            display["close"] = display["close"].map(lambda value: f"{value:.2f}" if pd.notna(value) else "")
        if "top_factors" in display.columns:
            display["top_factors"] = display["top_factors"].map(lambda values: " | ".join(values or []))
        labels = display.get("recommendation_label", pd.Series("", index=display.index))
        display["paper_trade_action"] = labels.map(
            lambda label: "生成候选单" if label in {"强推荐", "观察"} else "不生成"
        )
    return display.reindex(columns=[column["id"] for column in RECOMMENDATION_COLUMNS]).to_dict("records")


def selected_symbol_from_table_click(active_cell, table_rows, fallback_symbol: str) -> str:
    if not active_cell or active_cell.get("column_id") != "name":
        return fallback_symbol
    row_index = active_cell.get("row")
    try:
        row = (table_rows or [])[int(row_index)]
    except (TypeError, ValueError, IndexError):
        return fallback_symbol
    return str(row.get("symbol") or fallback_symbol)


def count_available_symbols(feature_frame: pd.DataFrame) -> int:
    if feature_frame.empty or "symbol" not in feature_frame.columns:
        return 0
    return int(feature_frame["symbol"].dropna().astype(str).nunique())


def _latest_by_symbol(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty or "symbol" not in frame.columns:
        return frame.copy()
    if "date" not in frame.columns:
        return frame.drop_duplicates(subset=["symbol"], keep="last").reset_index(drop=True)
    return frame.sort_values("date").groupby("symbol", as_index=False).tail(1).reset_index(drop=True)


def _signed_percent(value: object) -> str:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric):
        numeric = 0.0
    return f"{float(numeric):+.2%}"


def _plain_percent(value: object) -> str:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric):
        numeric = 0.0
    return f"{float(numeric):.2%}"


def _compact_money(value: object) -> str:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric):
        numeric = 0.0
    numeric = float(numeric)
    if abs(numeric) >= 100000000:
        return f"{numeric / 100000000:+.2f}亿"
    if abs(numeric) >= 10000:
        return f"{numeric / 10000:+.2f}万"
    return f"{numeric:+.0f}"


def _summary_card(label: str, value: str) -> html.Div:
    tooltip = HEADER_METRIC_TOOLTIPS.get(label, "")
    return html.Div(
        [html.Span(label), html.Strong(value)],
        className="summary-card metric-tooltip",
        **{"data-tooltip": tooltip},
    )


def _parse_percent_value(value: object, default: float = 0.0) -> float:
    text = str(value or "").strip()
    if not text:
        return default
    if text.endswith("%"):
        try:
            return float(text[:-1]) / 100
        except ValueError:
            return default
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric):
        return default
    return float(numeric)


def _parse_number_value(value: object, default: float = 0.0) -> float:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def paper_trading_service(db_path: Path = PAPER_TRADING_DB_PATH) -> PaperTradingService:
    return PaperTradingService(db_path)


def recommendation_row_to_quote(row: Dict[str, object]) -> Dict[str, object]:
    symbol = str(row.get("symbol") or "")
    name = str(row.get("name") or symbol)
    return {
        "symbol": symbol,
        "name": name,
        "sector": infer_sector(symbol, name),
        "latest_price": _parse_number_value(row.get("close"), 0.0),
        "avg_amount_20d": _parse_number_value(row.get("amount"), 80000000.0),
        "board": str(row.get("board") or "主板"),
        "is_st": bool(row.get("is_st", False)),
        "is_delisting_risk": bool(row.get("is_delisting_risk", False)),
        "is_suspended": bool(row.get("is_suspended", False)),
        "is_limit_up": bool(row.get("is_limit_up", False)),
        "is_limit_down": bool(row.get("is_limit_down", False)),
        "data_completeness": _parse_percent_value(row.get("data_completeness"), 0.8),
    }


def _candidate_to_quote(candidate: Dict[str, object], latest_price: float = 10.0) -> Dict[str, object]:
    symbol = str(candidate.get("symbol") or "")
    name = str(candidate.get("name") or symbol)
    quote = {
        "symbol": symbol,
        "name": name,
        "sector": infer_sector(symbol, name),
        "latest_price": latest_price,
        "avg_amount_20d": 80000000.0,
        "board": "主板",
        "is_st": False,
        "is_delisting_risk": False,
        "is_suspended": False,
        "is_limit_up": False,
        "is_limit_down": False,
        "data_completeness": float(candidate.get("data_completeness") or 0.8),
        "price_source": "latest_available",
    }
    try:
        stored_quote = json.loads(str(candidate.get("quote_json") or "{}"))
    except json.JSONDecodeError:
        stored_quote = {}
    if isinstance(stored_quote, dict):
        quote.update({key: value for key, value in stored_quote.items() if value not in (None, "")})
    quote["sector"] = quote.get("sector") or infer_sector(str(quote.get("symbol") or symbol), str(quote.get("name") or name))
    return quote


def handle_paper_trade_action(
    active_cell: Optional[Dict[str, object]],
    table_rows: Optional[List[Dict[str, object]]],
    db_path: Path = PAPER_TRADING_DB_PATH,
) -> str:
    if not active_cell or active_cell.get("column_id") != "paper_trade_action":
        raise PreventUpdate
    try:
        row = (table_rows or [])[int(active_cell.get("row", 0))]
    except (TypeError, ValueError, IndexError):
        return "未找到可生成候选单的推荐行"
    label = str(row.get("recommendation_label") or "")
    if label == "不推荐":
        return "不推荐标的不生成买入候选单"
    service = paper_trading_service(db_path)
    account = service.get_or_create_default_account()
    candidate = service.create_signal_candidate(
        str(account["id"]),
        {
            "symbol": row.get("symbol"),
            "name": row.get("name"),
            "recommendation_label": label,
            "buy_score": _parse_number_value(row.get("buy_score"), 0.0),
            "risk_level": row.get("risk_level"),
            "stock_style": row.get("stock_style", ""),
            "data_completeness": _parse_percent_value(row.get("data_completeness"), 0.8),
            "recommendation_limit_reasons": row.get("recommendation_limit_reasons") or [],
            "paper_quote": recommendation_row_to_quote(row),
        },
        quantity=100,
    )
    return f"已生成模拟交易候选单：{candidate['symbol']} {candidate['name']}，需在模拟交易页确认后才会成交。"


def handle_paper_candidate_confirmation(candidate_id: object, db_path: Path = PAPER_TRADING_DB_PATH) -> str:
    if not candidate_id:
        return "未选择待确认候选单"
    service = paper_trading_service(db_path)
    candidate = service.get_candidate(str(candidate_id))
    result = service.confirm_candidate(str(candidate_id), _candidate_to_quote(candidate))
    if result["status"] == "FILLED":
        return f"模拟成交成功：{result['symbol']} {result['quantity']}股，成交价 {float(result['trade_price']):.3f}"
    return f"模拟成交失败：{result.get('reject_reason', '未知原因')}"


def handle_paper_candidate_cancellation(candidate_id: object, db_path: Path = PAPER_TRADING_DB_PATH) -> str:
    if not candidate_id:
        return "未选择待取消候选单"
    service = paper_trading_service(db_path)
    try:
        candidate = service.cancel_candidate(str(candidate_id))
    except Exception as exc:
        return f"候选单取消失败：{exc}"
    return f"已取消模拟交易候选单：{candidate.get('symbol', '')} {candidate.get('name', '')}"


def handle_manual_paper_order(
    symbol: object,
    side: object,
    quantity: object,
    price: object,
    db_path: Path = PAPER_TRADING_DB_PATH,
) -> str:
    service = paper_trading_service(db_path)
    account = service.get_or_create_default_account()
    normalized_symbol = normalize_symbol_items([symbol])
    if not normalized_symbol:
        return "请输入有效股票代码"
    try:
        numeric_quantity = int(float(quantity or 0))
    except (TypeError, ValueError):
        return "请输入有效交易数量"
    numeric_price = _parse_number_value(price, 0.0)
    if numeric_price <= 0:
        return "请输入有效最新可用行情价"
    try:
        candidate = service.create_manual_candidate(
            str(account["id"]),
            normalized_symbol[0],
            str(side or "买入"),
            numeric_quantity,
            name=normalized_symbol[0],
            price=numeric_price,
        )
    except ValueError as exc:
        return f"手动模拟候选单生成失败：{exc}"
    return f"已生成手动模拟候选单：{candidate['symbol']}，需确认后才会成交。"


def _money_plain(value: object) -> str:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    if pd.isna(numeric):
        numeric = 0.0
    return f"{float(numeric):,.2f}"


def _simple_table(
    title: str,
    rows: List[Dict[str, object]],
    columns: List[Dict[str, str]],
    table_id: Optional[str] = None,
) -> html.Div:
    if not rows:
        return html.Div([html.H3(title), _empty_state("暂无数据", "生成候选单或完成模拟交易后显示。")], className="paper-block")
    preview = "；".join(
        " ".join(str(row.get(column["id"], "")) for column in columns).strip()
        for row in rows[:3]
    )
    table_kwargs = {"id": table_id} if table_id is not None else {}
    return html.Div(
        [
            html.H3(title),
            html.Div(" / ".join(column["name"] for column in columns), className="paper-table-columns"),
            html.Div(preview, className="paper-table-preview"),
            dash_table.DataTable(
                **table_kwargs,
                data=rows,
                columns=columns,
                page_size=5,
                style_table={"overflowX": "auto"},
                style_cell={
                    "fontFamily": "Arial, sans-serif",
                    "fontSize": "12px",
                    "padding": "7px",
                    "textAlign": "left",
                    "backgroundColor": "#151b22",
                    "color": "#e6edf3",
                    "border": "1px solid #293542",
                },
                style_header={"backgroundColor": "#1d2732", "color": "#f4f7fa", "fontWeight": "600"},
                style_data_conditional=[
                    {"if": {"column_id": "action"}, "color": "#47d18c", "fontWeight": "600", "cursor": "pointer"},
                    {"if": {"column_id": "cancel_action"}, "color": "#f0a45f", "fontWeight": "600", "cursor": "pointer"},
                ],
            ),
        ],
        className="paper-block",
    )


def _paper_equity_charts(equity_rows: List[Dict[str, object]], initial_cash: float) -> html.Div:
    if equity_rows:
        curve = pd.DataFrame(equity_rows)
        curve["strategy_net_value"] = pd.to_numeric(curve["total_asset"], errors="coerce").fillna(initial_cash) / max(
            initial_cash,
            1.0,
        )
        curve["benchmark_net_value"] = 1.0
        curve["drawdown"] = pd.to_numeric(curve["max_drawdown"], errors="coerce").fillna(0.0)
    else:
        curve = pd.DataFrame(columns=["date", "strategy_net_value", "benchmark_net_value", "drawdown"])
    equity_figure = create_equity_figure(curve)
    equity_figure.update_layout(title="模拟账户净值")
    drawdown_figure = create_drawdown_figure(curve)
    drawdown_figure.update_layout(title="模拟账户回撤")
    return html.Div(
        [
            dcc.Graph(id="paper-equity-curve-chart", figure=equity_figure),
            dcc.Graph(id="paper-drawdown-chart", figure=drawdown_figure),
        ],
        className="paper-chart-grid",
    )


def _feedback_group_label(value: object) -> str:
    labels = {
        "recommendation_label": "推荐标签",
        "stock_style": "股票风格",
        "risk_level": "风险等级",
        "data_completeness_bucket": "数据完整度",
    }
    return labels.get(str(value), str(value or "未分类"))


def paper_trading_dashboard(
    db_path: Path = PAPER_TRADING_DB_PATH,
    status_message: str = "",
    feedback_price_history: Optional[pd.DataFrame] = None,
) -> html.Div:
    service = paper_trading_service(db_path)
    account = service.get_or_create_default_account()
    summary = service.account_summary(str(account["id"]))
    candidates = service.list_candidates(str(account["id"]))
    orders = service.list_orders(str(account["id"]))
    positions = service.list_positions(str(account["id"]))
    trades = service.list_trades(str(account["id"]))
    equity_rows = service.list_equity_curve(str(account["id"]))
    candidate_rows = [
        {
            "id": row.get("id", ""),
            "symbol": row.get("symbol", ""),
            "name": row.get("name", ""),
            "side": "买入" if row.get("side") == "BUY" else "卖出" if row.get("side") == "SELL" else "观察",
            "quantity": row.get("quantity", 0),
            "label": row.get("recommendation_label", ""),
            "status": row.get("status", ""),
            "action": "确认成交" if row.get("status") == "PENDING_REVIEW" and row.get("side") in {"BUY", "SELL"} else "",
            "cancel_action": "取消" if row.get("status") == "PENDING_REVIEW" else "",
        }
        for row in candidates
    ]
    order_rows = [
        {
            "symbol": row.get("symbol", ""),
            "side": "买入" if row.get("side") == "BUY" else "卖出",
            "quantity": row.get("quantity", 0),
            "status": row.get("status", ""),
            "reject_reason": row.get("reject_reason", ""),
        }
        for row in orders
    ]
    position_rows = [
        {
            "symbol": row.get("symbol", ""),
            "name": row.get("name", ""),
            "quantity": row.get("quantity", 0),
            "avg_cost": f"{float(row.get('avg_cost') or 0):.2f}",
            "market_value": _money_plain(row.get("market_value")),
            "pnl": _money_plain(row.get("unrealized_pnl")),
        }
        for row in positions
    ]
    trade_rows = [
        {
            "symbol": row.get("symbol", ""),
            "side": "买入" if row.get("side") == "BUY" else "卖出",
            "quantity": row.get("quantity", 0),
            "trade_price": f"{float(row.get('trade_price') or 0):.3f}",
            "fee": _money_plain(float(row.get("commission") or 0) + float(row.get("stamp_tax") or 0)),
        }
        for row in trades
    ]
    if feedback_price_history is not None:
        feedback_metrics = service.build_feedback_metrics(str(account["id"]), feedback_price_history)
    else:
        feedback_metrics = pd.DataFrame()
    if feedback_metrics.empty:
        filled_count = len([row for row in candidates if row.get("status") == "FILLED"])
        feedback_rows = [
            {
                "window": "5日",
                "group_key": "全部",
                "group": "全部候选",
                "candidate_count": len(candidates),
                "filled_count": filled_count,
                "fill_rate": _plain_percent(filled_count / len(candidates) if candidates else 0),
                "avg_return": "待成熟",
            },
            {
                "window": "20日",
                "group_key": "全部",
                "group": "全部候选",
                "candidate_count": len(candidates),
                "filled_count": filled_count,
                "fill_rate": _plain_percent(filled_count / len(candidates) if candidates else 0),
                "avg_return": "待成熟",
            },
        ]
    else:
        feedback_rows = [
            {
                "window": f"{int(row.get('window_days', 0))}日",
                "group_key": _feedback_group_label(row.get("group_key", "")),
                "group": row.get("group_value", ""),
                "candidate_count": int(row.get("candidate_count", 0)),
                "filled_count": int(row.get("filled_count", 0)),
                "fill_rate": _plain_percent(float(row.get("filled_count", 0)) / max(float(row.get("candidate_count", 0)), 1)),
                "avg_return": _plain_percent(row.get("avg_return", 0)),
            }
            for row in feedback_metrics.to_dict("records")
        ]
    return html.Div(
        [
            html.Div(
                [
                    html.H2("模拟交易"),
                    html.P("模拟交易仅用于量化分析验证，不构成投资建议或收益承诺。"),
                ],
                className="paper-trading-heading",
            ),
            html.Div(status_message, className="status-ok") if status_message else html.Div(),
            html.Div(
                [
                    _status_card("账户总资产", _money_plain(summary["total_asset"]), "现金加当前持仓市值。"),
                    _status_card("可用现金", _money_plain(summary["cash"]), "模拟账户当前可用现金。"),
                    _status_card("持仓市值", _money_plain(summary["position_value"]), "当前模拟持仓市值。"),
                    _status_card("累计收益", _plain_percent(summary["total_return"]), "相对初始100万模拟资金的收益。"),
                ],
                className="model-status-grid",
            ),
            _simple_table(
                "候选单",
                candidate_rows,
                [
                    {"name": "ID", "id": "id"},
                    {"name": "代码", "id": "symbol"},
                    {"name": "名称", "id": "name"},
                    {"name": "方向", "id": "side"},
                    {"name": "数量", "id": "quantity"},
                    {"name": "标签", "id": "label"},
                    {"name": "状态", "id": "status"},
                    {"name": "确认", "id": "action"},
                    {"name": "取消", "id": "cancel_action"},
                ],
                table_id="paper-candidates-grid",
            ),
            _paper_equity_charts(equity_rows, float(account.get("initial_cash") or 1000000.0)),
            html.Div(
                [
                    html.H3("手动下单"),
                    html.Div(
                        [
                            dcc.Input(id="manual-paper-symbol", placeholder="代码", value="", type="text"),
                            dcc.Dropdown(
                                id="manual-paper-side",
                                options=[{"label": "买入", "value": "买入"}, {"label": "卖出", "value": "卖出"}],
                                value="买入",
                                clearable=False,
                            ),
                            dcc.Input(id="manual-paper-quantity", placeholder="数量", value=100, type="number"),
                            dcc.Input(id="manual-paper-price", placeholder="最新价", value="", type="text"),
                            html.Button("生成候选单", id="manual-paper-submit", n_clicks=0),
                        ],
                        className="paper-manual-form",
                    ),
                ],
                className="paper-block",
            ),
            _simple_table(
                "委托",
                order_rows,
                [
                    {"name": "代码", "id": "symbol"},
                    {"name": "方向", "id": "side"},
                    {"name": "数量", "id": "quantity"},
                    {"name": "状态", "id": "status"},
                    {"name": "拒单原因", "id": "reject_reason"},
                ],
            ),
            _simple_table(
                "持仓",
                position_rows,
                [
                    {"name": "代码", "id": "symbol"},
                    {"name": "名称", "id": "name"},
                    {"name": "数量", "id": "quantity"},
                    {"name": "成本", "id": "avg_cost"},
                    {"name": "市值", "id": "market_value"},
                    {"name": "浮盈亏", "id": "pnl"},
                ],
            ),
            _simple_table(
                "成交",
                trade_rows,
                [
                    {"name": "代码", "id": "symbol"},
                    {"name": "方向", "id": "side"},
                    {"name": "数量", "id": "quantity"},
                    {"name": "成交价", "id": "trade_price"},
                    {"name": "费用", "id": "fee"},
                ],
            ),
            _simple_table(
                "模型反评估",
                feedback_rows,
                [
                    {"name": "窗口", "id": "window"},
                    {"name": "分组维度", "id": "group_key"},
                    {"name": "分组", "id": "group"},
                    {"name": "候选单", "id": "candidate_count"},
                    {"name": "成交数", "id": "filled_count"},
                    {"name": "成交率", "id": "fill_rate"},
                    {"name": "平均收益", "id": "avg_return"},
                ],
            ),
        ],
        id="paper-trading-panel",
        className="model-status paper-trading-panel",
    )


def summary_for_selected(scored_history: pd.DataFrame, recommendations: pd.DataFrame, group_stats: pd.DataFrame) -> html.Div:
    latest = _latest_by_symbol(scored_history)
    market_1d = latest["market_return_1d"].mean() if not latest.empty and "market_return_1d" in latest.columns else 0.0
    market_5d = latest["market_return_5d"].mean() if not latest.empty and "market_return_5d" in latest.columns else 0.0
    northbound = latest["northbound_net_buy"].mean() if not latest.empty and "northbound_net_buy" in latest.columns else 0.0
    margin_change = latest["margin_balance_change"].mean() if not latest.empty and "margin_balance_change" in latest.columns else 0.0

    recommendation_frame = recommendations.copy()
    if recommendation_frame.empty and not latest.empty:
        recommendation_frame = latest.copy()
    if "sector" not in recommendation_frame.columns:
        recommendation_frame["sector"] = recommendation_frame.apply(
            lambda row: infer_sector(row.get("symbol", ""), row.get("name", "")),
            axis=1,
        )

    if recommendation_frame.empty:
        sector_count = 0
        strongest_sector = "暂无"
        high_risk = 0
        total_symbols = 0
    else:
        recommendation_frame["buy_score"] = pd.to_numeric(recommendation_frame.get("buy_score", 0), errors="coerce").fillna(0)
        recommendation_frame["predicted_return_5d"] = pd.to_numeric(
            recommendation_frame.get("predicted_return_5d", 0), errors="coerce"
        ).fillna(0)
        sector_stats = (
            recommendation_frame.groupby("sector", as_index=False)
            .agg(avg_score=("buy_score", "mean"), avg_return=("predicted_return_5d", "mean"), count=("symbol", "count"))
            .sort_values(["avg_score", "avg_return"], ascending=False)
        )
        sector_count = int(len(sector_stats))
        if sector_stats.empty:
            strongest_sector = "暂无"
        else:
            top_sector = sector_stats.iloc[0]
            strongest_sector = f"{top_sector['sector']} {top_sector['avg_score']:.0f}分"
        high_risk = int(recommendation_frame.get("risk_level", pd.Series(dtype=object)).eq("高").sum())
        total_symbols = int(len(recommendation_frame))

    market_risk = "低"
    if total_symbols and high_risk / max(total_symbols, 1) >= 0.5:
        market_risk = "高"
    elif high_risk:
        market_risk = "中"
    return html.Div(
        [
            _summary_card("大盘近1日", _signed_percent(market_1d)),
            _summary_card("大盘近5日", _signed_percent(market_5d)),
            _summary_card("北向资金", _compact_money(northbound)),
            _summary_card("两融变化", _signed_percent(margin_change)),
            _summary_card("强势板块", strongest_sector),
            _summary_card("市场风险", f"{market_risk} {high_risk}/{total_symbols}"),
        ],
        className="summary",
    )


STATUS_WARNING_GROUPS = ["资金面因子不可用", "基本面/估值因子不可用", "政策新闻情绪不可用"]
SOURCE_STATUS_ORDER = ["历史行情", "资金面", "基本面/估值", "政策新闻情绪"]


def _dedupe_status_warnings(warnings: Optional[List[str]]) -> List[str]:
    grouped = set()
    output = []
    seen = set()
    for warning in warnings or []:
        text = str(warning or "").strip()
        if not text:
            continue
        group = next((label for label in STATUS_WARNING_GROUPS if text.startswith(label)), None)
        if group:
            if group not in grouped:
                grouped.add(group)
                output.append(group)
            continue
        if text not in seen:
            seen.add(text)
            output.append(text)
    return output


def _format_source_status(source_status: Optional[Dict[str, object]]) -> str:
    if not source_status:
        return ""
    parts = []
    for key in SOURCE_STATUS_ORDER:
        value = str(source_status.get(key, "")).strip()
        if value:
            parts.append(f"{key}：{value}")
    for key, value in source_status.items():
        if key in SOURCE_STATUS_ORDER:
            continue
        text = str(value).strip()
        if text:
            parts.append(f"{key}：{text}")
    return "；".join(parts)


def build_status(
    symbol_count: int,
    model_name: str,
    used_sample_data: bool,
    data_warning: str,
    enhancement_warnings: Optional[List[str]],
    new_symbols: Optional[List[str]] = None,
    model_status: Optional[Dict[str, object]] = None,
    source_status: Optional[Dict[str, object]] = None,
) -> html.Div:
    status_text = f"已更新 {symbol_count} 只标的，模型：{model_name}"
    if new_symbols:
        status_text = f"{status_text}。新增代码已加入拉取：{','.join(new_symbols)}"
    source_text = _format_source_status(source_status)
    if source_text:
        status_text = f"{status_text}。数据源：{source_text}"
    if model_status:
        availability = model_status.get("feature_availability_rate")
        sample_count = model_status.get("train_sample_count")
        positive_rate = model_status.get("positive_label_rate")
        if availability is not None:
            status_text = f"{status_text}。因子可用率 {float(availability):.1%}"
        if sample_count is not None:
            status_text = f"{status_text}。训练样本 {int(sample_count)}"
        if positive_rate is not None:
            status_text = f"{status_text}，正样本 {float(positive_rate):.1%}"
    deduped_warnings = _dedupe_status_warnings(enhancement_warnings)
    if deduped_warnings:
        status_text = f"{status_text}。部分增强因子不可用：{'；'.join(deduped_warnings)}"
    if model_status:
        status_text = f"{status_text}。动态标签为量化甄别结果，不构成交易指令"
    if used_sample_data:
        status_text = f"{status_text}。{data_warning}"
    class_name = "status-error" if used_sample_data else "status-warning" if deduped_warnings else "status-ok"
    return html.Div(status_text, className=class_name)


def _status_card(label: str, value: str, tooltip: str = "") -> html.Div:
    return html.Div(
        [html.Span(label), html.Strong(value)],
        className="model-status-card metric-tooltip",
        **{"data-tooltip": tooltip},
    )


def model_status_cards(model_status: Optional[Dict[str, object]]) -> html.Div:
    status = model_status or {}
    sample_count = int(status.get("train_sample_count") or 0)
    positive_rate = float(status.get("positive_label_rate") or 0)
    availability = float(status.get("feature_availability_rate") or 0)
    validation_method = str(status.get("validation_method") or "暂无验证")
    win_rate = float(status.get("out_of_sample_win_rate") or 0)
    dynamic_thresholds = status.get("dynamic_thresholds") or {}
    strong_threshold = float(dynamic_thresholds.get("strong_threshold") or 0)
    observe_threshold = float(dynamic_thresholds.get("observe_threshold") or 0)
    threshold_method = str(dynamic_thresholds.get("method") or "暂无")
    return html.Div(
        [
            html.H2("模型状态"),
            html.Div(
                [
                    _status_card("模型", str(status.get("training_mode") or status.get("model_name") or "暂无"), "当前用于评分的模型或兜底模式。"),
                    _status_card("样本数", f"{sample_count}", "进入训练标签的历史样本数量。样本越少，模型越容易不稳定。"),
                    _status_card("正样本比例", f"{positive_rate:.1%}", "训练样本中达成买入标签的比例，用于判断样本是否失衡。"),
                    _status_card("因子可用率", f"{availability:.1%}", "技术面、资金面、基本面和政策情绪因子的综合可用率。"),
                    _status_card("验证方式", validation_method, "当前模型状态采用的样本外或留后验证方式。"),
                    _status_card("验证胜率", f"{win_rate:.1%}", "留后样本中模型方向判断正确的比例，仅作模型健康度参考。"),
                    _status_card("强推荐阈值", f"{strong_threshold:.1f}", "本次动态强推荐分数阈值，由最近历史评分分位计算并设置上下限。"),
                    _status_card("观察阈值", f"{observe_threshold:.1f}", "本次动态观察分数阈值，用于避免固定阈值导致全体无差别不推荐。"),
                    _status_card("历史分位口径", threshold_method, "动态阈值的计算方法；标签还会结合风险、收益和数据完整度。"),
                ],
                className="model-status-grid",
            ),
        ],
        id="model-status-content",
        className="model-status",
    )


def _empty_state(title: str, detail: str, class_name: str = "") -> html.Div:
    return html.Div(
        [html.Strong(title), html.Span(detail)],
        className=f"empty-state {class_name}".strip(),
    )


def summary_placeholder() -> html.Div:
    return _empty_state(
        "点击刷新数据并评分",
        "刷新完成后显示大盘、资金、板块和风险摘要。",
        "summary-placeholder",
    )


def table_placeholder() -> html.Div:
    return _empty_state(
        "刷新后显示推荐列表",
        "数据获取前不会显示空表格，避免把表头误认为有效结果。",
        "table-placeholder",
    )


def charts_placeholder() -> html.Div:
    return _empty_state(
        "刷新后显示K线、推荐指数和回测图表",
        "选择表格中的股票名称后，下方图表会同步切换到对应标的。",
        "charts-placeholder",
    )


def paper_trading_placeholder() -> html.Div:
    return paper_trading_dashboard()


def _daily_metadata_item(label: str, value: object) -> html.Div:
    return html.Div([html.Span(label), html.Strong(str(value or "待生成"))], className="daily-meta-item")


def _daily_filter_summary(stats: Dict[str, object]) -> html.Div:
    reasons = stats.get("reasons") or []
    if not isinstance(reasons, list):
        reasons = []
    reason_items = [
        html.Li(f"{item.get('reason', '其他过滤')}：{item.get('count', 0)}")
        for item in reasons
        if isinstance(item, dict)
    ]
    return html.Div(
        [
            html.H3("过滤统计"),
            html.Div(
                [
                    _daily_metadata_item("候选池", stats.get("input_count", 0)),
                    _daily_metadata_item("完成评分", stats.get("scored_count", 0)),
                    _daily_metadata_item("通过过滤", stats.get("eligible_count", 0)),
                ],
                className="daily-meta-grid",
            ),
            html.Ul(reason_items or [html.Li("等待 Data/Model 服务返回过滤原因")], className="daily-filter-reasons"),
        ],
        id="daily-filter-summary",
        className="daily-section",
    )


def _daily_history_table(history: List[Dict[str, object]]) -> html.Div:
    rows = []
    for row in history[:20]:
        if isinstance(row, dict):
            normalized = dict(row)
            normalized["daily_score"] = normalized.get("daily_score", normalized.get("buy_score", ""))
            rows.append(normalized)
    return html.Div(
        [
            html.H3("历史推荐记录（最近 20 条）"),
            dash_table.DataTable(
                id="daily-history-table",
                data=rows,
                columns=[
                    {"name": "日期", "id": "date"},
                    {"name": "代码", "id": "symbol"},
                    {"name": "名称", "id": "name"},
                    {"name": "每日分", "id": "daily_score"},
                    {"name": "主因", "id": "reason"},
                    {"name": "风险", "id": "risk"},
                ],
                page_size=20,
                style_table={"overflowX": "auto"},
                style_cell={
                    "fontFamily": "Arial, sans-serif",
                    "fontSize": "12px",
                    "padding": "8px",
                    "textAlign": "left",
                    "whiteSpace": "normal",
                    "height": "auto",
                    "backgroundColor": "#151b22",
                    "color": "#e6edf3",
                    "border": "1px solid #293542",
                },
                style_header={"backgroundColor": "#1d2732", "color": "#f4f7fa", "fontWeight": "600"},
            ),
        ],
        className="daily-section daily-history-section",
    )


def daily_recommendation_page(payload: Optional[Dict[str, object]] = None) -> html.Div:
    payload = payload or {}
    top_pick = payload.get("top_pick") if isinstance(payload.get("top_pick"), dict) else None
    filter_stats = payload.get("filter_stats") if isinstance(payload.get("filter_stats"), dict) else {}
    history = payload.get("history") if isinstance(payload.get("history"), list) else []
    data_date = payload.get("data_date") or "待生成"
    generated_at = payload.get("generated_at") or "待生成"
    data_range = payload.get("data_range") or "等待 Data/Model 服务提供每日推荐结果"

    header = html.Div(
        [
            html.Div(
                [
                    html.H2("每日推荐分析"),
                    html.P("/daily-recommendation", className="daily-route-label"),
                ],
                className="daily-title",
            ),
            html.Div(
                [
                    _daily_metadata_item("数据日期", data_date),
                    _daily_metadata_item("生成时间", generated_at),
                    _daily_metadata_item("数据范围", data_range),
                ],
                className="daily-meta-grid",
            ),
        ],
        className="daily-header",
    )

    disclaimer = html.Div(
        "风险声明：每日推荐仅用于量化分析验证，不构成投资建议、收益承诺或自动交易指令。",
        id="daily-risk-disclaimer",
        className="daily-risk-disclaimer",
    )

    if not top_pick:
        empty_reason = str(payload.get("empty_reason") or "等待 Data/Model 服务提供每日推荐结果。")
        body = [
            html.Div(
                [
                    html.Strong("暂无每日推荐"),
                    html.Span(empty_reason),
                ],
                id="daily-empty-state",
                className="empty-state daily-empty-state",
            ),
            _daily_filter_summary(filter_stats),
            _daily_history_table(history),
        ]
    else:
        reasons = top_pick.get("core_reasons") or top_pick.get("reasons") or []
        if not isinstance(reasons, list):
            reasons = [str(reasons)]
        daily_score = _parse_number_value(top_pick.get("daily_score", top_pick.get("buy_score")), 0.0)
        body = [
            html.Div(
                [
                    html.Div(
                        [
                            html.Span("Top Pick"),
                            html.H3(f"{top_pick.get('symbol', '')} {top_pick.get('name', '')}".strip()),
                            html.Strong(f"{daily_score:.1f}", className="daily-score"),
                        ],
                        className="daily-top-main",
                    ),
                    html.Div(
                        [
                            html.H4("核心量价理由"),
                            html.Ul([html.Li(str(reason)) for reason in reasons] or [html.Li("暂无评分理由")]),
                            html.H4("近一个月趋势摘要"),
                            html.P(str(top_pick.get("month_trend_summary") or "等待趋势摘要。")),
                            html.H4("风险提示"),
                            html.P(str(top_pick.get("risk_notice") or "暂无额外风险提示。")),
                            html.Button(
                                "生成模拟交易候选单",
                                id="daily-paper-candidate-action",
                                n_clicks=0,
                                title="仅生成候选单，仍需在模拟交易页确认后才会成交。",
                            ),
                        ],
                        className="daily-top-detail",
                    ),
                ],
                id="daily-top-pick-card",
                className="daily-top-pick-card",
            ),
            _daily_filter_summary(filter_stats),
            _daily_history_table(history),
        ]

    return html.Div([header, *body, disclaimer], id="daily-recommendation-page", className="daily-page")


def load_market_sync_snapshot(db_path: Path = DAILY_RECOMMENDATION_STATE_PATH) -> Dict[str, object]:
    try:
        return MarketDataStore(db_path).get_market_sync_snapshot(limit=20)
    except Exception as exc:
        return {"latest_run": {}, "recent_runs": [], "symbol_statuses": [], "failures": [], "progress_percent": 0.0, "error": str(exc)}


def _market_table(
    title: str,
    rows: List[Dict[str, object]],
    columns: List[Dict[str, str]],
    table_id: str,
    empty_detail: str,
) -> html.Div:
    preview = "；".join(
        " ".join(str(row.get(column["id"], "")) for column in columns).strip()
        for row in rows[:3]
    )
    return html.Div(
        [
            html.H3(title),
            html.Div(preview, className="paper-table-preview") if rows else None,
            dash_table.DataTable(
                id=table_id,
                data=rows,
                columns=columns,
                page_size=10,
                style_table={"overflowX": "auto"},
                style_cell={
                    "fontFamily": "Arial, sans-serif",
                    "fontSize": "12px",
                    "padding": "8px",
                    "textAlign": "left",
                    "whiteSpace": "normal",
                    "height": "auto",
                    "backgroundColor": "#151b22",
                    "color": "#e6edf3",
                    "border": "1px solid #293542",
                },
                style_header={"backgroundColor": "#1d2732", "color": "#f4f7fa", "fontWeight": "600"},
            )
            if rows
            else _empty_state("暂无数据", empty_detail, "market-table-empty"),
        ],
        className="market-sync-section",
    )


def _market_rows(rows: object, columns: List[str], limit: int = 20) -> List[Dict[str, object]]:
    if not isinstance(rows, list):
        return []
    formatted = []
    for row in rows[:limit]:
        if isinstance(row, dict):
            formatted.append({column: row.get(column, "") for column in columns})
    return formatted


def market_sync_page(snapshot: Optional[Dict[str, object]] = None) -> html.Div:
    snapshot = snapshot if snapshot is not None else load_market_sync_snapshot()
    latest = snapshot.get("latest_run") if isinstance(snapshot.get("latest_run"), dict) else {}
    progress = _parse_number_value(snapshot.get("progress_percent"), 0.0)
    has_run = bool(latest)
    header = html.Div(
        [
            html.Div(
                [
                    html.H2("全量行情同步运维"),
                    html.P("/market-sync", className="daily-route-label"),
                ],
                className="daily-title",
            ),
            html.Div(
                [
                    _daily_metadata_item("最新 Run", latest.get("id") or "暂无"),
                    _daily_metadata_item("状态", latest.get("status") or "待同步"),
                    _daily_metadata_item("进度", f"{progress:.1f}%"),
                ],
                className="daily-meta-grid",
            ),
        ],
        className="daily-header market-sync-header",
    )

    if not has_run:
        body = [
            html.Div(
                [
                    html.Strong("暂无同步运行记录"),
                    html.Span(str(snapshot.get("error") or "等待全量行情同步任务写入 SQLite。")),
                ],
                id="market-sync-empty-state",
                className="empty-state daily-empty-state",
            )
        ]
    else:
        body = [
            html.Div(
                [
                    html.H3("最新同步运行"),
                    html.Div(
                        [
                            _daily_metadata_item("类型", latest.get("sync_type")),
                            _daily_metadata_item("日期范围", f"{latest.get('start_date', '')} 至 {latest.get('end_date', '')}"),
                            _daily_metadata_item("开始时间", latest.get("started_at")),
                            _daily_metadata_item("结束时间", latest.get("finished_at")),
                        ],
                        className="daily-meta-grid market-sync-run-grid",
                    ),
                    html.Div(
                        [
                            html.Div(html.Span(style={"width": f"{max(0, min(progress, 100)):.1f}%"}), className="market-sync-progress-track"),
                            html.Strong(f"{progress:.1f}%", id="market-sync-progress"),
                        ],
                        className="market-sync-progress",
                    ),
                    html.Div(
                        [
                            _daily_metadata_item("成功", latest.get("success_count", 0)),
                            _daily_metadata_item("失败", latest.get("failed_count", 0)),
                            _daily_metadata_item("跳过", latest.get("skipped_count", 0)),
                            _daily_metadata_item("重试", latest.get("retry_count", 0)),
                        ],
                        className="daily-meta-grid market-sync-count-grid",
                    ),
                    html.P(str(latest.get("message") or "暂无运行消息。"), className="market-sync-message"),
                ],
                id="market-sync-latest-run",
                className="market-sync-section",
            )
        ]

    failure_columns = [
        {"name": "代码", "id": "symbol"},
        {"name": "状态", "id": "status"},
        {"name": "重试", "id": "retry_count"},
        {"name": "失败原因", "id": "error_reason"},
        {"name": "更新时间", "id": "updated_at"},
    ]
    status_columns = [
        {"name": "代码", "id": "symbol"},
        {"name": "状态", "id": "status"},
        {"name": "行数", "id": "row_count"},
        {"name": "重试", "id": "retry_count"},
        {"name": "失败原因", "id": "error_reason"},
    ]
    run_columns = [
        {"name": "Run ID", "id": "id"},
        {"name": "类型", "id": "sync_type"},
        {"name": "状态", "id": "status"},
        {"name": "成功", "id": "success_count"},
        {"name": "失败", "id": "failed_count"},
        {"name": "跳过", "id": "skipped_count"},
        {"name": "重试", "id": "retry_count"},
        {"name": "开始时间", "id": "started_at"},
    ]
    body.extend(
        [
            _market_table(
                "失败列表",
                _market_rows(snapshot.get("failures"), [column["id"] for column in failure_columns]),
                failure_columns,
                "market-sync-failure-table",
                "当前最新运行没有失败标的。",
            ),
            _market_table(
                "Symbol 状态",
                _market_rows(snapshot.get("symbol_statuses"), [column["id"] for column in status_columns]),
                status_columns,
                "market-sync-symbol-status-table",
                "同步任务写入 symbol 状态后展示。",
            ),
            _market_table(
                "最近运行记录",
                _market_rows(snapshot.get("recent_runs"), [column["id"] for column in run_columns], limit=10),
                run_columns,
                "market-sync-recent-runs-table",
                "同步任务写入运行记录后展示。",
            ),
            html.Div(
                "数据说明：本页用于观察全量行情同步进度、失败重试和 SQLite 写入状态；行情数据可能延迟、缺失或受数据源限流影响。",
                id="market-sync-risk-note",
                className="daily-risk-disclaimer",
            ),
        ]
    )

    return html.Div([header, *body], id="market-sync-page", className="daily-page market-sync-page")


def chart_components(selected_scored: pd.DataFrame, backtest: pd.DataFrame) -> List[object]:
    return [
        dcc.Graph(id="price-volume-chart", figure=create_price_volume_figure(selected_scored)),
        dcc.Graph(id="recommendation-chart", figure=create_recommendation_figure(selected_scored)),
        dcc.Graph(id="equity-chart", figure=create_equity_figure(backtest)),
        dcc.Graph(id="drawdown-chart", figure=create_drawdown_figure(backtest)),
    ]


def table_for_recommendations(recommendations: pd.DataFrame) -> dash_table.DataTable:
    return dash_table.DataTable(
        id="recommendations-grid",
        data=format_recommendation_records(recommendations),
        columns=RECOMMENDATION_COLUMNS,
        tooltip_header=RECOMMENDATION_TOOLTIPS,
        tooltip_delay=250,
        tooltip_duration=None,
        sort_action="native",
        cell_selectable=True,
        page_size=10,
        style_table={"overflowX": "auto"},
        style_cell={
            "fontFamily": "Arial, sans-serif",
            "fontSize": "13px",
            "padding": "8px",
            "textAlign": "left",
            "whiteSpace": "normal",
            "height": "auto",
            "backgroundColor": "#151b22",
            "color": "#e6edf3",
            "border": "1px solid #293542",
        },
        style_header={"backgroundColor": "#1d2732", "color": "#f4f7fa", "fontWeight": "600"},
        style_data_conditional=[
            {"if": {"column_id": "name"}, "color": "#7cc7ff", "fontWeight": "600", "textDecoration": "underline"},
            {"if": {"column_id": "paper_trade_action"}, "color": "#47d18c", "fontWeight": "600", "cursor": "pointer"},
            {"if": {"filter_query": "{buy_score} >= 80"}, "backgroundColor": "#2a1719"},
            {"if": {"filter_query": "{buy_score} >= 60 && {buy_score} < 80"}, "backgroundColor": "#142229"},
        ],
    )


def tab_visibility_styles(active_tab: object) -> tuple[Dict[str, str], Dict[str, str], Dict[str, str]]:
    if active_tab == "paper-trading-tab":
        return {"display": "none"}, {}, {"display": "none"}
    return {}, {"display": "none"}, {}


def route_visibility_styles(
    pathname: object,
    active_tab: object,
) -> tuple[
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
    Dict[str, str],
]:
    if str(pathname or "/") == "/daily-recommendation":
        hidden = {"display": "none"}
        return hidden, hidden, hidden, hidden, hidden, hidden, {}, hidden
    if str(pathname or "/") == "/market-sync":
        hidden = {"display": "none"}
        return hidden, hidden, hidden, hidden, hidden, hidden, hidden, {}
    recommendation_style, paper_style, charts_style = tab_visibility_styles(active_tab)
    return {}, {}, {}, recommendation_style, paper_style, charts_style, {"display": "none"}, {"display": "none"}


today = date.today()
default_start = today - timedelta(days=420)

APP_TITLE = "A股量化交易推荐看板"

app = Dash(__name__, title=APP_TITLE, update_title=None)
app.title = APP_TITLE
app.config.suppress_callback_exceptions = True

def build_layout(saved_symbols: Optional[List[str]] = None) -> html.Div:
    symbol_pool = format_symbol_pool(saved_symbols if saved_symbols is not None else load_symbol_pool())
    return html.Div(
        [
            dcc.Location(id="url", refresh=False),
            dcc.Store(id="dashboard-data"),
            html.Aside(
                [
                    html.H1("A股量化推荐"),
                    html.Nav(
                        [
                            dcc.Link("推荐看板", href="/", className="nav-link"),
                            dcc.Link("每日推荐分析", href="/daily-recommendation", id="daily-recommendation-nav", className="nav-link"),
                            dcc.Link("行情同步运维", href="/market-sync", id="market-sync-nav", className="nav-link"),
                        ],
                        className="sidebar-nav",
                    ),
                    html.Label("观察池"),
                    dcc.Textarea(id="symbol-pool", value=symbol_pool, rows=6),
                    html.Label("历史观察池"),
                    dcc.Dropdown(
                        id="symbol-pool-history",
                        options=format_symbol_pool_history_options(),
                        placeholder="选择历史集合",
                        clearable=True,
                    ),
                    html.Div(
                        html.Button("刷新数据并评分", id="refresh-button", n_clicks=0),
                        className="pool-action-row",
                    ),
                    html.Label("日期范围"),
                    html.Div(
                        dcc.DatePickerRange(
                            id="date-range",
                            start_date=default_start.isoformat(),
                            end_date=today.isoformat(),
                            display_format="YYYY-MM-DD",
                        ),
                        className="date-control",
                    ),
                    html.Div(id="status"),
                ],
                className="sidebar",
            ),
            html.Main(
                [
                    html.Section(summary_placeholder(), id="selected-summary"),
                    html.Section(model_status_cards({}), id="model-status"),
                    dcc.Tabs(
                        id="main-tabs",
                        value="recommendations-tab",
                        children=[
                            dcc.Tab(label="推荐看板", value="recommendations-tab"),
                            dcc.Tab(label="模拟交易", value="paper-trading-tab"),
                        ],
                    ),
                    html.Section(table_placeholder(), id="recommendation-table"),
                    html.Section(
                        paper_trading_placeholder(),
                        id="paper-trading-section",
                        style=tab_visibility_styles("recommendations-tab")[1],
                    ),
                    html.Section(charts_placeholder(), id="charts-section", className="charts"),
                    daily_recommendation_page(),
                    market_sync_page(),
                    html.Footer("风险提示：推荐指数、买入信号概率、预测收益和仓位建议仅作量化分析辅助，不构成投资建议或收益承诺。"),
                ],
                className="content",
            ),
        ],
        className="app-shell",
    )


app.layout = build_layout


@app.callback(
    Output("symbol-pool", "value"),
    Input("symbol-pool-history", "value"),
    prevent_initial_call=True,
)
def update_symbol_pool_from_history(history_value):
    if not history_value:
        raise PreventUpdate
    return symbol_pool_value_from_history(history_value)


@app.callback(
    Output("selected-summary", "style"),
    Output("model-status", "style"),
    Output("main-tabs", "style"),
    Output("recommendation-table", "style"),
    Output("paper-trading-section", "style"),
    Output("charts-section", "style"),
    Output("daily-recommendation-page", "style"),
    Output("market-sync-page", "style"),
    Input("url", "pathname"),
    Input("main-tabs", "value"),
)
def switch_route_visibility(pathname, active_tab):
    return route_visibility_styles(pathname, active_tab)


@app.callback(
    Output("status", "children"),
    Output("model-status", "children"),
    Output("recommendation-table", "children"),
    Output("dashboard-data", "data"),
    Output("symbol-pool-history", "options"),
    Input("refresh-button", "n_clicks"),
    State("symbol-pool", "value"),
    State("date-range", "start_date"),
    State("date-range", "end_date"),
    prevent_initial_call=True,
)
def update_market_data(_n_clicks, symbol_pool, start_date, end_date):
    try:
        previous_symbols = load_symbol_pool()
        symbols = parse_symbols(symbol_pool)
        new_symbols = detect_new_symbols(symbols, previous_symbols)
        save_symbol_pool(symbols)
        used_sample_data = False
        data_warning = ""
        try:
            feature_frame = build_feature_frame(symbols, start_date, end_date)
        except Exception as exc:
            feature_frame = build_sample_feature_frame(symbols, start_date, end_date)
            used_sample_data = True
            data_warning = f"真实数据暂不可用，当前展示示例数据：{exc}"
        if feature_frame.empty:
            raise RuntimeError("未获取到可用行情数据。")
        bundle = train_recommendation_model(feature_frame)
        model_status = build_model_status(feature_frame, bundle)
        recommendations = score_latest_recommendations(feature_frame, bundle)
        scored_frame = score_history(feature_frame, bundle)
        groups = group_performance(scored_frame)
        name_map = (
            dict(zip(recommendations["symbol"].astype(str), recommendations["name"].astype(str)))
            if not recommendations.empty and {"symbol", "name"}.issubset(recommendations.columns)
            else {}
        )
        history = save_symbol_pool_history(symbols, name_map=name_map)

        model_name = "RandomForest" if bundle.trained_with_random_forest else "Heuristic fallback"
        enhancement_warnings = feature_frame.attrs.get("enhancement_warnings", [])
        source_status = feature_frame.attrs.get("data_source_status", {})
        status = build_status(
            count_available_symbols(feature_frame),
            model_name,
            used_sample_data,
            data_warning,
            enhancement_warnings,
            new_symbols,
            model_status,
            source_status,
        )
        payload = {
            "feature_frame": _frame_to_records(feature_frame),
            "scored_frame": _frame_to_records(scored_frame),
            "recommendations": _frame_to_records(recommendations),
            "groups": _frame_to_records(groups),
            "model_status": model_status,
            "default_symbol": str(recommendations.iloc[0]["symbol"]) if not recommendations.empty else symbols[0],
            "enhancement_warnings": enhancement_warnings,
            "data_source_status": source_status,
            "requested_symbols": symbols,
            "new_symbols": new_symbols,
        }
        return (
            status,
            model_status_cards(model_status),
            table_for_recommendations(recommendations),
            payload,
            format_symbol_pool_history_options(history),
        )
    except Exception as exc:
        error = html.Div(f"数据加载失败：{exc}", className="status-error")
        return error, model_status_cards({}), table_placeholder(), {}, format_symbol_pool_history_options()


@app.callback(
    Output("selected-summary", "children"),
    Output("charts-section", "children"),
    Input("dashboard-data", "data"),
    Input("recommendations-grid", "active_cell", allow_optional=True),
    State("recommendations-grid", "derived_virtual_data", allow_optional=True),
)
def update_selected_stock(data, active_cell, visible_rows):
    try:
        data = data or {}
        scored_frame = _records_to_frame(data.get("scored_frame"))
        recommendations = _records_to_frame(data.get("recommendations"))
        groups = _records_to_frame(data.get("groups"))
        if scored_frame.empty or recommendations.empty:
            return summary_placeholder(), charts_placeholder()
        default_symbol = data.get("default_symbol") or (
            str(recommendations.iloc[0]["symbol"]) if not recommendations.empty else ""
        )
        selected = selected_symbol_from_table_click(active_cell, visible_rows, default_symbol)
        selected_scored = scored_frame[scored_frame["symbol"].eq(selected)].copy()
        if selected_scored.empty and not recommendations.empty:
            selected = str(recommendations.iloc[0]["symbol"])
            selected_scored = scored_frame[scored_frame["symbol"].eq(selected)].copy()
        backtest = run_realistic_backtest(selected_scored)
        _ = summarize_backtest(backtest)
        return (
            summary_for_selected(scored_frame, recommendations, groups),
            chart_components(selected_scored, backtest),
        )
    except Exception as exc:
        return summary_placeholder(), charts_placeholder()


@app.callback(
    Output("paper-trading-section", "children"),
    Input("recommendations-grid", "active_cell", allow_optional=True),
    Input("paper-candidates-grid", "active_cell", allow_optional=True),
    Input("manual-paper-submit", "n_clicks"),
    State("recommendations-grid", "derived_virtual_data", allow_optional=True),
    State("paper-candidates-grid", "derived_virtual_data", allow_optional=True),
    State("manual-paper-symbol", "value"),
    State("manual-paper-side", "value"),
    State("manual-paper-quantity", "value"),
    State("manual-paper-price", "value"),
    prevent_initial_call=True,
)
def update_paper_trading_from_table(
    recommendation_active_cell,
    candidate_active_cell,
    _manual_clicks,
    recommendation_rows,
    candidate_rows,
    manual_symbol,
    manual_side,
    manual_quantity,
    manual_price,
):
    triggered = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else ""
    if triggered == "recommendations-grid":
        if not recommendation_active_cell or recommendation_active_cell.get("column_id") != "paper_trade_action":
            raise PreventUpdate
        message = handle_paper_trade_action(recommendation_active_cell, recommendation_rows)
        return paper_trading_dashboard(status_message=message)
    if triggered == "paper-candidates-grid":
        if not candidate_active_cell or candidate_active_cell.get("column_id") != "action":
            if not candidate_active_cell or candidate_active_cell.get("column_id") != "cancel_action":
                raise PreventUpdate
        try:
            candidate = (candidate_rows or [])[int(candidate_active_cell.get("row", 0))]
        except (TypeError, ValueError, IndexError):
            return paper_trading_dashboard(status_message="未找到待确认候选单")
        if candidate_active_cell.get("column_id") == "cancel_action":
            message = handle_paper_candidate_cancellation(candidate.get("id"))
        else:
            message = handle_paper_candidate_confirmation(candidate.get("id"))
        return paper_trading_dashboard(status_message=message)
    if triggered == "manual-paper-submit":
        message = handle_manual_paper_order(manual_symbol, manual_side, manual_quantity, manual_price)
        return paper_trading_dashboard(status_message=message)
    if not recommendation_active_cell or recommendation_active_cell.get("column_id") != "paper_trade_action":
        raise PreventUpdate
    message = handle_paper_trade_action(recommendation_active_cell, recommendation_rows)
    return paper_trading_dashboard(status_message=message)


app.index_string = """
<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
        <style>
            html, body { max-width: 100%; overflow-x: hidden; }
            body { margin: 0; background: #090d10; color: #e6edf3; font-family: Arial, sans-serif; }
            * { box-sizing: border-box; }
            .app-shell { display: grid; grid-template-columns: 280px minmax(0, 1fr); min-height: 100vh; min-width: 0; }
            .sidebar { background: #111820; border-right: 1px solid #293542; padding: 20px; display: flex; flex-direction: column; gap: 12px; }
            .sidebar h1 { font-size: 22px; margin: 0 0 8px; letter-spacing: 0; }
            .sidebar-nav { display: grid; gap: 8px; margin-bottom: 4px; }
            .nav-link {
                display: block;
                border: 1px solid #293542;
                border-radius: 6px;
                padding: 9px 10px;
                color: #d8e3ed;
                text-decoration: none;
                background: #0d1318;
                font-size: 13px;
                font-weight: 600;
            }
            .nav-link:hover { border-color: #47d18c; color: #ffffff; }
            .sidebar label { font-size: 13px; color: #a9b6c3; }
            .sidebar input, .sidebar textarea { border: 1px solid #384756; border-radius: 6px; padding: 8px; font-size: 14px; background: #0d1318; color: #e6edf3; }
            .sidebar button { border: 0; border-radius: 6px; background: #2d8a6a; color: white; padding: 10px 12px; font-weight: 600; cursor: pointer; }
            .pool-action-row { margin-top: -2px; }
            .pool-action-row button { width: 100%; }
            .date-control { margin-top: -4px; }
            .date-control .dash-datepicker { background: #0d1318; }
            .date-control .DateRangePickerInput { width: 100%; border-radius: 6px; border-color: #384756; background: #0d1318; display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); align-items: center; }
            .date-control .DateRangePickerInput__withBorder { border: 1px solid #384756; }
            .date-control .DateInput { width: 100%; background: #0d1318; }
            .date-control .DateInput_input,
            .date-control .DateInput_input__focused {
                font-size: 13px;
                padding: 7px 6px;
                text-align: center;
                background: #0d1318;
                color: #e6edf3;
                border-bottom-color: #47d18c;
            }
            .DateRangePickerInput_arrow_svg { fill: #a9b6c3; }
            .Select-control, .Select-menu-outer { background: #0d1318; border-color: #384756; color: #e6edf3; }
            .Select-value-label, .Select-placeholder, .Select-input > input { color: #e6edf3 !important; }
            .Select-option { background: #111820; color: #e6edf3; }
            .Select-option.is-focused { background: #1d2732; }
            .dash-cell.column-1 { cursor: pointer; }
            .content { padding: 20px; display: grid; gap: 16px; min-width: 0; }
            .tab { border-radius: 6px 6px 0 0; background: #111820 !important; color: #a9b6c3 !important; border-color: #293542 !important; }
            .tab--selected { background: #1d2732 !important; color: #f4f7fa !important; border-top-color: #47d18c !important; }
            .summary { display: grid; grid-template-columns: repeat(6, minmax(120px, 1fr)); gap: 12px; }
            .summary div { background: #151b22; border: 1px solid #293542; border-radius: 8px; padding: 12px; }
            .summary span { display: block; color: #9eabb8; font-size: 12px; margin-bottom: 6px; }
            .summary strong { font-size: 18px; }
            .model-status { background: #151b22; border: 1px solid #293542; border-radius: 8px; padding: 12px; min-width: 0; }
            .model-status h2 { font-size: 15px; margin: 0 0 10px; letter-spacing: 0; }
            .model-status-grid { display: grid; grid-template-columns: repeat(6, minmax(110px, 1fr)); gap: 10px; }
            .model-status-card { border: 1px solid #293542; border-radius: 6px; padding: 10px; background: #10161d; }
            .model-status-card span { display: block; color: #9eabb8; font-size: 12px; margin-bottom: 5px; }
            .model-status-card strong { display: block; font-size: 15px; }
            .paper-trading-heading { display: flex; justify-content: space-between; gap: 16px; align-items: baseline; margin-bottom: 12px; }
            .paper-trading-heading h2 { margin: 0; }
            .paper-trading-heading p { margin: 0; color: #9eabb8; font-size: 12px; line-height: 1.5; }
            .paper-trading-panel { display: grid; gap: 14px; min-width: 0; }
            .paper-block { display: grid; gap: 10px; min-width: 0; overflow: hidden; }
            .paper-chart-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; min-width: 0; }
            .paper-chart-grid .js-plotly-plot { min-width: 0; }
            .dash-table-container { max-width: 100%; overflow-x: auto; }
            .dash-table-container .dash-spreadsheet-inner,
            .dash-table-container .dt-table-container__row,
            .dash-table-container .dash-fixed-content {
                max-width: 100%;
                overflow-x: auto;
            }
            .dash-table-container .previous-next-container button,
            .dash-table-container .page-number {
                background: #10161d;
                color: #e6edf3;
                border: 1px solid #384756;
            }
            .dash-table-container .current-page {
                background: #1d2732;
                color: #ffffff;
            }
            .paper-block h3 { margin: 0; font-size: 14px; letter-spacing: 0; }
            .dash-header { background-color: #1d2732 !important; color: #f4f7fa !important; }
            .paper-table-columns { color: #9eabb8; font-size: 12px; line-height: 1.45; }
            .paper-table-preview { color: #c8d2dc; font-size: 12px; line-height: 1.5; background: #10161d; border: 1px solid #293542; border-radius: 6px; padding: 8px; }
            .paper-manual-form { display: grid; grid-template-columns: minmax(120px, 1fr) 120px minmax(96px, 0.8fr) minmax(112px, 0.8fr) auto; gap: 10px; align-items: center; }
            .paper-manual-form input, .paper-manual-form .Select-control { min-height: 36px; border-radius: 6px; background: #0d1318; color: #e6edf3; border-color: #384756; }
            .paper-manual-form button { min-height: 36px; border: 0; border-radius: 6px; background: #2d8a6a; color: #ffffff; padding: 0 14px; font-weight: 600; cursor: pointer; white-space: nowrap; }
            .empty-state {
                min-height: 96px;
                background: #151b22;
                border: 1px dashed #3a4856;
                border-radius: 8px;
                padding: 18px;
                display: flex;
                flex-direction: column;
                justify-content: center;
                gap: 8px;
                color: #9eabb8;
            }
            .empty-state strong { display: block; color: #e6edf3; font-size: 15px; letter-spacing: 0; }
            .empty-state span { display: block; font-size: 13px; line-height: 1.5; }
            .table-placeholder { min-height: 116px; }
            .charts-placeholder { min-height: 240px; align-items: center; text-align: center; }
            .metric-tooltip { position: relative; cursor: help; }
            .metric-tooltip:hover { border-color: #9bb6c9; }
            .metric-tooltip::after {
                content: attr(data-tooltip);
                position: absolute;
                left: 12px;
                top: calc(100% + 8px);
                z-index: 20;
                width: min(320px, calc(100vw - 48px));
                padding: 9px 10px;
                border-radius: 6px;
                background: #05080a;
                color: #ffffff;
                font-size: 12px;
                line-height: 1.45;
                box-shadow: 0 8px 24px rgba(0, 0, 0, 0.36);
                opacity: 0;
                visibility: hidden;
                pointer-events: none;
                transform: translateY(-4px);
                transition: opacity 120ms ease, transform 120ms ease, visibility 120ms ease;
                white-space: normal;
            }
            .metric-tooltip:hover::after { opacity: 1; visibility: visible; transform: translateY(0); }
            .dash-table-tooltip { max-width: 320px; white-space: normal; line-height: 1.45; }
            .charts { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
            .daily-page {
                display: grid;
                gap: 14px;
                min-width: 0;
                max-width: 1180px;
                width: 100%;
            }
            .daily-header,
            .daily-section,
            .daily-top-pick-card,
            .daily-risk-disclaimer {
                background: #151b22;
                border: 1px solid #293542;
                border-radius: 8px;
                padding: 14px;
                min-width: 0;
            }
            .daily-header {
                display: grid;
                grid-template-columns: minmax(0, 1.2fr) minmax(280px, 1fr);
                gap: 14px;
                align-items: start;
            }
            .daily-title h2 { margin: 0 0 6px; font-size: 22px; letter-spacing: 0; }
            .daily-title p,
            .daily-route-label { margin: 0; color: #9eabb8; font-size: 12px; }
            .daily-meta-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; min-width: 0; }
            .daily-meta-item {
                background: #10161d;
                border: 1px solid #293542;
                border-radius: 6px;
                padding: 10px;
                min-width: 0;
            }
            .daily-meta-item span { display: block; color: #9eabb8; font-size: 12px; margin-bottom: 5px; }
            .daily-meta-item strong {
                display: block;
                color: #f4f7fa;
                font-size: 14px;
                line-height: 1.35;
                overflow-wrap: anywhere;
            }
            .daily-top-pick-card {
                display: grid;
                grid-template-columns: minmax(180px, 0.34fr) minmax(0, 1fr);
                gap: 16px;
            }
            .daily-top-main { display: grid; align-content: start; gap: 8px; }
            .daily-top-main span { color: #47d18c; font-size: 12px; font-weight: 700; }
            .daily-top-main h3 { margin: 0; font-size: 24px; line-height: 1.25; letter-spacing: 0; overflow-wrap: anywhere; }
            .daily-score { font-size: 36px; line-height: 1; color: #f4f7fa; }
            .daily-top-detail { display: grid; gap: 8px; min-width: 0; }
            .daily-top-detail h4 { margin: 6px 0 0; font-size: 13px; color: #c8d2dc; letter-spacing: 0; }
            .daily-top-detail p,
            .daily-top-detail li,
            .daily-filter-reasons li {
                color: #d8e3ed;
                font-size: 13px;
                line-height: 1.55;
            }
            .daily-top-detail ul,
            .daily-filter-reasons { margin: 0; padding-left: 18px; }
            #daily-paper-candidate-action {
                justify-self: start;
                min-height: 36px;
                border: 0;
                border-radius: 6px;
                background: #2d8a6a;
                color: #ffffff;
                padding: 0 14px;
                font-weight: 600;
                cursor: pointer;
            }
            .daily-section h3 { margin: 0 0 10px; font-size: 15px; letter-spacing: 0; }
            .daily-history-section { overflow: hidden; }
            .daily-empty-state { min-height: 132px; }
            .daily-risk-disclaimer { color: #f0c36a; font-size: 13px; line-height: 1.55; }
            .market-sync-page { max-width: 1240px; }
            .market-sync-section {
                background: #151b22;
                border: 1px solid #293542;
                border-radius: 8px;
                padding: 14px;
                min-width: 0;
                overflow: hidden;
            }
            .market-sync-section h3 { margin: 0 0 10px; font-size: 15px; letter-spacing: 0; }
            .market-sync-progress { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; align-items: center; margin: 12px 0; }
            .market-sync-progress-track {
                height: 10px;
                border-radius: 999px;
                background: #0d1318;
                border: 1px solid #293542;
                overflow: hidden;
            }
            .market-sync-progress-track span { display: block; height: 100%; background: #47d18c; border-radius: inherit; }
            .market-sync-message { margin: 4px 0 0; color: #c8d2dc; font-size: 13px; line-height: 1.5; }
            footer { color: #9eabb8; font-size: 12px; padding: 8px 0 20px; }
            .status-ok { color: #47d18c; font-size: 13px; }
            .status-warning { color: #f0c36a; font-size: 13px; line-height: 1.5; }
            .status-error { color: #ff8a8a; font-size: 13px; line-height: 1.5; }
            @media (max-width: 920px) {
                .app-shell { grid-template-columns: 1fr; }
                .sidebar { border-right: 0; border-bottom: 1px solid #293542; }
                .summary { grid-template-columns: repeat(2, minmax(0, 1fr)); }
                .model-status-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
                .paper-trading-heading { display: grid; gap: 6px; }
                .paper-chart-grid { grid-template-columns: 1fr; }
                .paper-manual-form { grid-template-columns: 1fr; }
                .paper-manual-form button { width: 100%; }
                .daily-page { max-width: 100%; overflow-x: hidden; }
                .daily-header,
                .daily-top-pick-card,
                .daily-meta-grid { grid-template-columns: 1fr; }
                #daily-paper-candidate-action { width: 100%; }
                .market-sync-progress { grid-template-columns: 1fr; }
            }
        </style>
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>
"""


if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=8051)
