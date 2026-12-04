# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import sqlite3
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

import numpy as np
import pandas as pd


DEFAULT_DB_PATH = Path("data/state/daily_recommendation.sqlite3")
DEFAULT_MIN_AVG_AMOUNT_20D = 50000000.0
DEFAULT_MIN_HISTORY_DAYS = 18
DEFAULT_LOOKBACK_DAYS = 22
DEFAULT_MIN_SCORE_THRESHOLD = 65.0
DEFAULT_MIN_RISK_SCORE = 45.0
DEFAULT_MIN_DATA_QUALITY = 0.45
DEFAULT_SYNC_MAX_WORKERS = 4
DEFAULT_SYNC_RETRY_ATTEMPTS = 2

FILTER_REASON_TEXT = {
    "EXCLUDED_BOARD_BSE": "北交所标的默认不纳入每日推荐范围",
    "EXCLUDED_BOARD_STAR": "科创板标的默认不纳入每日推荐范围",
    "EXCLUDED_BOARD_CHINEXT": "创业板标的默认不纳入每日推荐范围",
    "ST_OR_SPECIAL_TREATMENT": "ST 标的默认不纳入每日推荐范围",
    "DELISTING_RISK": "存在退市风险，默认不纳入每日推荐范围",
    "LOW_AVG_AMOUNT_20D": "近20日平均成交额低于5000万元流动性阈值",
    "SUSPENDED": "当前停牌，无法作为可交易推荐",
    "LIMIT_UP_CANNOT_BUY": "当前涨停，无法按常规模拟买入",
    "LIMIT_DOWN_CANNOT_SELL": "当前跌停，存在无法卖出和流动性风险",
    "INSUFFICIENT_DATA_QUALITY": "数据质量不足，无法形成当日推荐",
    "INSUFFICIENT_EFFECTIVE_TRADE_DAYS": "有效交易样本不足，暂不生成推荐",
    "LOW_RISK_SCORE_FOR_TOP_PICK": "风险分低于Top Pick准入阈值45分",
    "DATA_SOURCE_FAILED": "数据源刷新失败，未生成当日新推荐",
}

BOARD_FILTER_REASONS = {
    "北交所": "EXCLUDED_BOARD_BSE",
    "科创板": "EXCLUDED_BOARD_STAR",
    "创业板": "EXCLUDED_BOARD_CHINEXT",
}


@dataclass(frozen=True)
class DailyRecommendationConfig:
    min_score_threshold: float = DEFAULT_MIN_SCORE_THRESHOLD
    min_avg_amount_20d: float = DEFAULT_MIN_AVG_AMOUNT_20D
    min_history_days: int = DEFAULT_MIN_HISTORY_DAYS
    lookback_days: int = DEFAULT_LOOKBACK_DAYS
    min_risk_score: float = DEFAULT_MIN_RISK_SCORE


SECTOR_NAME_KEYWORDS = {
    "银行": ["银行"],
    "白酒": ["茅台", "五粮液", "酒"],
    "新能源车": ["比亚迪"],
    "新能源": ["宁德", "锂", "光伏", "新能源"],
    "电力": ["电力", "水电", "能源"],
    "保险": ["保险", "平安"],
    "互联网金融": ["财富", "证券"],
    "房地产": ["万科", "地产"],
    "其他板块": [],
}


def normalize_symbol(symbol: object) -> str:
    text = "".join(ch for ch in str(symbol or "") if ch.isdigit())
    return text.zfill(6)[-6:] if text else ""


def infer_board(symbol: object) -> str:
    code = normalize_symbol(symbol)
    if code.startswith(("4", "8")):
        return "北交所"
    if code.startswith("688"):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    if code.startswith(("000", "001", "002", "003", "600", "601", "603", "605")):
        return "主板"
    return "未知板块"


def infer_sector(symbol: object, name: object = "") -> str:
    name_text = str(name or "")
    for sector, keywords in SECTOR_NAME_KEYWORDS.items():
        if keywords and any(keyword in name_text for keyword in keywords):
            return sector
    return "其他板块"


def infer_st_risk(name: object) -> bool:
    text = str(name or "").upper()
    return "ST" in text


def infer_delisting_risk(name: object) -> bool:
    text = str(name or "")
    return "退" in text or "退市" in text or "*ST" in text.upper()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _json_default(value: object) -> object:
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    return str(value)


def _to_bool_int(value: object) -> int:
    if isinstance(value, str):
        return int(value.strip().lower() in {"1", "true", "yes", "y", "是", "st"})
    if pd.isna(value):
        return 0
    return int(bool(value))


def _to_float(value: object, default: float = 0.0) -> float:
    numeric = pd.to_numeric(pd.Series([value]), errors="coerce").iloc[0]
    return float(default if pd.isna(numeric) else numeric)


def _series(frame: pd.DataFrame, column: str, default: object) -> pd.Series:
    if column in frame.columns:
        return frame[column]
    return pd.Series([default] * len(frame), index=frame.index)


def _series_or_default(frame: pd.DataFrame, column: str, default: pd.Series) -> pd.Series:
    raw = _series(frame, column, np.nan).astype(object)
    missing = raw.isna()
    raw.loc[missing] = default.loc[missing]
    return raw


def _quality_score(value: object, default: float = 1.0) -> float:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"ok", "good", "pass", "true", "正常", "充足"}:
            return 1.0
        if text in {"low", "bad", "fail", "false", "不足", "缺失"}:
            return 0.0
    return _to_float(value, default=default)


def _filter_reason_text(reasons: list[str]) -> str:
    return "；".join(FILTER_REASON_TEXT.get(reason, reason) for reason in reasons)


def _filter_summary(
    *,
    as_of_date: str,
    data_source_ok: bool,
    total_candidates: int,
    eligible_count: int,
    top_pick_count: int,
    reason_counts: dict[str, int],
    summary_text: str,
) -> dict:
    return {
        "as_of_date": as_of_date,
        "data_source_ok": data_source_ok,
        "total_candidates": int(total_candidates),
        "eligible_count": int(eligible_count),
        "filtered_count": int(max(total_candidates - eligible_count, 0)),
        "top_pick_count": int(top_pick_count),
        "reason_counts": reason_counts,
        "summary_text": summary_text,
    }


def apply_daily_recommendation_filters(
    candidates: pd.DataFrame,
    *,
    min_avg_amount_20d: float = DEFAULT_MIN_AVG_AMOUNT_20D,
    min_data_quality: float = DEFAULT_MIN_DATA_QUALITY,
    min_effective_trade_days: int = DEFAULT_MIN_HISTORY_DAYS,
    min_top_pick_risk_score: float = DEFAULT_MIN_RISK_SCORE,
    data_source_ok: bool = True,
    as_of_date: object = None,
) -> tuple[pd.DataFrame, dict]:
    """Apply REQ-P1-007 hard filters and Top Pick risk gates."""
    date_text = pd.to_datetime(as_of_date).strftime("%Y-%m-%d") if as_of_date is not None else ""
    frame = candidates.copy() if isinstance(candidates, pd.DataFrame) else pd.DataFrame()
    if not data_source_ok:
        summary = _filter_summary(
            as_of_date=date_text,
            data_source_ok=False,
            total_candidates=0,
            eligible_count=0,
            top_pick_count=0,
            reason_counts={"DATA_SOURCE_FAILED": 1},
            summary_text="数据未更新：行情或因子数据源刷新失败，今日未生成新推荐，请稍后重试。",
        )
        return frame.iloc[0:0].copy(), summary

    if frame.empty:
        summary = _filter_summary(
            as_of_date=date_text,
            data_source_ok=True,
            total_candidates=0,
            eligible_count=0,
            top_pick_count=0,
            reason_counts={},
            summary_text="今日无推荐：所有候选标的均命中默认风险过滤规则，或数据质量不足，暂不生成新的每日推荐。推荐结果仅作量化分析辅助，不构成投资建议或收益承诺。",
        )
        return frame, summary

    reason_counts: dict[str, int] = {}
    row_reasons: list[list[str]] = []
    recommendation_eligible: list[bool] = []
    top_pick_eligible: list[bool] = []
    reason_texts: list[str] = []
    no_recommendation_reasons: list[str] = []
    actions: list[str] = []

    for _, row in frame.iterrows():
        symbol = normalize_symbol(row.get("symbol"))
        board = str(row.get("board") or infer_board(symbol))
        reasons: list[str] = []

        board_reason = BOARD_FILTER_REASONS.get(board)
        if board_reason:
            reasons.append(board_reason)
        if bool(_to_bool_int(row.get("is_st", False))):
            reasons.append("ST_OR_SPECIAL_TREATMENT")
        if bool(_to_bool_int(row.get("is_delisting_risk", False))):
            reasons.append("DELISTING_RISK")
        if _to_float(row.get("avg_amount_20d", row.get("amount")), default=0.0) < float(min_avg_amount_20d):
            reasons.append("LOW_AVG_AMOUNT_20D")
        if bool(_to_bool_int(row.get("is_suspended", False))):
            reasons.append("SUSPENDED")
        if bool(_to_bool_int(row.get("is_limit_up", False))):
            reasons.append("LIMIT_UP_CANNOT_BUY")
        if bool(_to_bool_int(row.get("is_limit_down", False))):
            reasons.append("LIMIT_DOWN_CANNOT_SELL")
        if _quality_score(row.get("data_quality", row.get("data_completeness", 1.0))) < float(min_data_quality):
            reasons.append("INSUFFICIENT_DATA_QUALITY")
        effective_trade_days = int(_to_float(row.get("effective_trade_days"), default=min_effective_trade_days))
        if effective_trade_days < int(min_effective_trade_days):
            reasons.append("INSUFFICIENT_EFFECTIVE_TRADE_DAYS")

        hard_filtered = bool(reasons)
        risk_score = _to_float(row.get("risk_score"), default=100.0)
        if not hard_filtered and risk_score < float(min_top_pick_risk_score):
            reasons.append("LOW_RISK_SCORE_FOR_TOP_PICK")

        for reason in reasons:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

        text = _filter_reason_text(reasons)
        row_reasons.append(reasons)
        recommendation_eligible.append(not hard_filtered)
        top_pick_eligible.append(not reasons)
        reason_texts.append(text)
        no_recommendation_reasons.append(
            f"不推荐：{row.get('name', symbol)}（{symbol}）命中默认过滤规则：{text}。" if reasons else ""
        )
        actions.append("FILTER" if hard_filtered else "EXCLUDE_TOP_PICK" if reasons else "ALLOW")

    frame["filter_reasons"] = row_reasons
    frame["filter_reason_text"] = reason_texts
    frame["no_recommendation_reason"] = no_recommendation_reasons
    frame["filter_action"] = actions
    frame["is_recommendation_eligible"] = recommendation_eligible
    frame["is_top_pick_eligible"] = top_pick_eligible

    eligible_count = int(pd.Series(recommendation_eligible).sum())
    top_pick_count = int(pd.Series(top_pick_eligible).sum())
    summary = _filter_summary(
        as_of_date=date_text,
        data_source_ok=True,
        total_candidates=len(frame),
        eligible_count=eligible_count,
        top_pick_count=top_pick_count,
        reason_counts=reason_counts,
        summary_text=(
            f"本次共评估{len(frame)}只标的，{eligible_count}只进入每日推荐候选，"
            f"{len(frame) - eligible_count}只因默认风险过滤规则未纳入推荐。推荐结果仅作量化分析辅助，不构成投资建议或收益承诺。"
        ),
    )
    return frame, summary


class MarketDataStore:
    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def upsert_universe(self, spot_quotes: pd.DataFrame) -> Dict[str, int]:
        frame = self._prepare_universe(spot_quotes)
        with self._connect() as conn:
            for row in frame.to_dict("records"):
                conn.execute(
                    """
                    INSERT INTO stock_universe
                    (symbol, name, board, sector, is_st, is_delisting_risk, listed_date,
                     latest_price, latest_amount, data_source, data_quality, is_active, updated_at)
                    VALUES
                    (:symbol, :name, :board, :sector, :is_st, :is_delisting_risk, :listed_date,
                     :latest_price, :latest_amount, :data_source, :data_quality, 1, :updated_at)
                    ON CONFLICT(symbol) DO UPDATE SET
                        name = excluded.name,
                        board = excluded.board,
                        sector = excluded.sector,
                        is_st = excluded.is_st,
                        is_delisting_risk = excluded.is_delisting_risk,
                        latest_price = excluded.latest_price,
                        latest_amount = excluded.latest_amount,
                        data_source = excluded.data_source,
                        data_quality = excluded.data_quality,
                        is_active = 1,
                        updated_at = excluded.updated_at
                    """,
                    row,
                )
        return {"upserted": int(len(frame))}

    def upsert_history(self, symbol: str, history: pd.DataFrame) -> Dict[str, int]:
        frame = self._prepare_history(symbol, history)
        with self._connect() as conn:
            for row in frame.to_dict("records"):
                conn.execute(
                    """
                    INSERT INTO stock_daily_history
                    (symbol, trade_date, open, high, low, close, volume, amount, pct_change,
                     turnover_rate, is_suspended, is_limit_up, is_limit_down, is_st,
                     is_delisting_risk, board, sector, data_quality, source, updated_at)
                    VALUES
                    (:symbol, :trade_date, :open, :high, :low, :close, :volume, :amount, :pct_change,
                     :turnover_rate, :is_suspended, :is_limit_up, :is_limit_down, :is_st,
                     :is_delisting_risk, :board, :sector, :data_quality, :source, :updated_at)
                    ON CONFLICT(symbol, trade_date) DO UPDATE SET
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        volume = excluded.volume,
                        amount = excluded.amount,
                        pct_change = excluded.pct_change,
                        turnover_rate = excluded.turnover_rate,
                        is_suspended = excluded.is_suspended,
                        is_limit_up = excluded.is_limit_up,
                        is_limit_down = excluded.is_limit_down,
                        is_st = excluded.is_st,
                        is_delisting_risk = excluded.is_delisting_risk,
                        board = excluded.board,
                        sector = excluded.sector,
                        data_quality = excluded.data_quality,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    row,
                )
        return {"upserted": int(len(frame))}

    def get_universe(self, active_only: bool = True) -> pd.DataFrame:
        query = "SELECT * FROM stock_universe"
        if active_only:
            query += " WHERE is_active = 1"
        query += " ORDER BY symbol"
        with self._connect() as conn:
            return pd.read_sql_query(query, conn)

    def get_history(self, symbol: str, start_date: object = None, end_date: object = None) -> pd.DataFrame:
        params = [normalize_symbol(symbol)]
        query = "SELECT * FROM stock_daily_history WHERE symbol = ?"
        if start_date is not None:
            query += " AND trade_date >= ?"
            params.append(pd.to_datetime(start_date).strftime("%Y-%m-%d"))
        if end_date is not None:
            query += " AND trade_date <= ?"
            params.append(pd.to_datetime(end_date).strftime("%Y-%m-%d"))
        query += " ORDER BY trade_date"
        with self._connect() as conn:
            frame = pd.read_sql_query(query, conn, params=params)
        if "trade_date" in frame.columns:
            frame["trade_date"] = pd.to_datetime(frame["trade_date"])
        return frame

    def latest_trade_date(self, symbol: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MAX(trade_date) AS latest FROM stock_daily_history WHERE symbol = ?",
                (normalize_symbol(symbol),),
            ).fetchone()
        return str(row["latest"]) if row and row["latest"] else None

    def history_date_bounds(self, symbol: str) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT MIN(trade_date) AS start_date, MAX(trade_date) AS end_date, COUNT(*) AS row_count
                FROM stock_daily_history
                WHERE symbol = ?
                """,
                (normalize_symbol(symbol),),
            ).fetchone()
        return {
            "start_date": str(row["start_date"]) if row and row["start_date"] else "",
            "end_date": str(row["end_date"]) if row and row["end_date"] else "",
            "row_count": int(row["row_count"] or 0) if row else 0,
        }

    def history_covers_range(self, symbol: str, start_date: object, end_date: object) -> bool:
        bounds = self.history_date_bounds(symbol)
        if not bounds["start_date"] or not bounds["end_date"]:
            return False
        start_text = pd.to_datetime(start_date).strftime("%Y-%m-%d")
        end_text = pd.to_datetime(end_date).strftime("%Y-%m-%d")
        return str(bounds["start_date"]) <= start_text and str(bounds["end_date"]) >= end_text

    def record_sync_run(
        self,
        sync_type: str,
        start_date: object,
        end_date: object,
        status: str,
        universe_count: int,
        success_count: int,
        failed_count: int,
        failures: Iterable[dict],
        message: str = "",
        *,
        run_id: Optional[str] = None,
        skipped_count: int = 0,
        retry_count: int = 0,
        progress_percent: float = 0.0,
        started_at: Optional[str] = None,
        finished_at: Optional[str] = None,
    ) -> Dict[str, object]:
        now = _now()
        run_id = run_id or f"sync_{uuid.uuid4().hex[:12]}"
        payload = {
            "id": run_id,
            "sync_type": sync_type,
            "started_at": started_at or now,
            "finished_at": finished_at or now,
            "start_date": pd.to_datetime(start_date).strftime("%Y-%m-%d") if start_date is not None else "",
            "end_date": pd.to_datetime(end_date).strftime("%Y-%m-%d") if end_date is not None else "",
            "status": status,
            "universe_count": int(universe_count),
            "success_count": int(success_count),
            "failed_count": int(failed_count),
            "skipped_count": int(skipped_count),
            "retry_count": int(retry_count),
            "progress_percent": float(progress_percent or 0.0),
            "failures_json": json.dumps(list(failures), ensure_ascii=False, default=_json_default),
            "message": message,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO market_data_sync_runs
                (id, sync_type, started_at, finished_at, start_date, end_date, status,
                 universe_count, success_count, failed_count, skipped_count, retry_count, progress_percent, failures_json, message)
                VALUES
                (:id, :sync_type, :started_at, :finished_at, :start_date, :end_date, :status,
                 :universe_count, :success_count, :failed_count, :skipped_count, :retry_count, :progress_percent, :failures_json, :message)
                """,
                payload,
            )
        return payload

    def latest_sync_run(self) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM market_data_sync_runs
                ORDER BY finished_at DESC, started_at DESC, rowid DESC
                LIMIT 1
                """
            ).fetchone()
        return dict(row) if row else {}

    def get_recent_sync_runs(self, limit: int = 10) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query(
                "SELECT * FROM market_data_sync_runs ORDER BY finished_at DESC, started_at DESC, rowid DESC LIMIT ?",
                conn,
                params=(int(limit),),
            )

    def record_symbol_sync_status(
        self,
        *,
        run_id: str,
        sync_type: str,
        symbol: str,
        start_date: object,
        end_date: object,
        status: str,
        retry_count: int = 0,
        error_reason: str = "",
        row_count: int = 0,
        elapsed_seconds: float = 0.0,
    ) -> Dict[str, object]:
        now = _now()
        payload = {
            "run_id": run_id,
            "sync_type": sync_type,
            "symbol": normalize_symbol(symbol),
            "start_date": pd.to_datetime(start_date).strftime("%Y-%m-%d") if start_date is not None else "",
            "end_date": pd.to_datetime(end_date).strftime("%Y-%m-%d") if end_date is not None else "",
            "status": str(status),
            "retry_count": int(retry_count),
            "error_reason": str(error_reason or ""),
            "row_count": int(row_count),
            "elapsed_seconds": float(elapsed_seconds or 0.0),
            "updated_at": now,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO market_data_symbol_sync_status
                (run_id, sync_type, symbol, start_date, end_date, status, retry_count,
                 error_reason, row_count, elapsed_seconds, updated_at)
                VALUES
                (:run_id, :sync_type, :symbol, :start_date, :end_date, :status, :retry_count,
                 :error_reason, :row_count, :elapsed_seconds, :updated_at)
                ON CONFLICT(run_id, symbol) DO UPDATE SET
                    sync_type = excluded.sync_type,
                    start_date = excluded.start_date,
                    end_date = excluded.end_date,
                    status = excluded.status,
                    retry_count = excluded.retry_count,
                    error_reason = excluded.error_reason,
                    row_count = excluded.row_count,
                    elapsed_seconds = excluded.elapsed_seconds,
                    updated_at = excluded.updated_at
                """,
                payload,
            )
        return payload

    def get_symbol_sync_statuses(self, run_id: Optional[str] = None, limit: int = 50) -> pd.DataFrame:
        params: list[object] = []
        query = "SELECT * FROM market_data_symbol_sync_status"
        if run_id:
            query += " WHERE run_id = ?"
            params.append(run_id)
        query += " ORDER BY updated_at DESC, symbol LIMIT ?"
        params.append(int(limit))
        with self._connect() as conn:
            return pd.read_sql_query(query, conn, params=params)

    def get_market_sync_snapshot(self, limit: int = 20) -> Dict[str, object]:
        latest = self.latest_sync_run()
        run_id = str(latest.get("id") or "")
        statuses = self.get_symbol_sync_statuses(run_id=run_id, limit=limit) if run_id else pd.DataFrame()
        recent_runs = self.get_recent_sync_runs(limit=10)
        failures = statuses[statuses["status"].isin(["FAILED", "待重试"])] if not statuses.empty else pd.DataFrame()
        total = int(latest.get("universe_count") or 0) if latest else 0
        complete = int(latest.get("success_count") or 0) + int(latest.get("skipped_count") or 0)
        progress = round(complete / total * 100, 2) if total else 0.0
        return {
            "latest_run": latest,
            "recent_runs": recent_runs.to_dict("records") if not recent_runs.empty else [],
            "symbol_statuses": statuses.to_dict("records") if not statuses.empty else [],
            "failures": failures.to_dict("records") if not failures.empty else [],
            "progress_percent": progress,
        }

    def upsert_daily_recommendation(self, recommendation_date: object, payload: Dict[str, object]) -> Dict[str, object]:
        date_text = pd.to_datetime(recommendation_date).strftime("%Y-%m-%d")
        now = _now()
        stored = {
            "recommendation_date": date_text,
            "status": str(payload.get("status") or "DATA_NOT_READY"),
            "symbol": normalize_symbol(payload.get("symbol")),
            "name": str(payload.get("name") or ""),
            "board": str(payload.get("board") or ""),
            "sector": str(payload.get("sector") or ""),
            "close": _to_float(payload.get("close"), np.nan),
            "score": _to_float(payload.get("score"), 0.0),
            "reason": str(payload.get("reason") or ""),
            "filter_summary": str(payload.get("filter_summary") or ""),
            "data_quality": str(payload.get("data_quality") or ""),
            "source_run_id": str(payload.get("source_run_id") or ""),
            "payload_json": json.dumps(payload.get("payload", payload), ensure_ascii=False, default=_json_default),
            "created_at": now,
            "updated_at": now,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_recommendations
                (recommendation_date, status, symbol, name, board, sector, close, score, reason,
                 filter_summary, data_quality, source_run_id, payload_json, created_at, updated_at)
                VALUES
                (:recommendation_date, :status, :symbol, :name, :board, :sector, :close, :score, :reason,
                 :filter_summary, :data_quality, :source_run_id, :payload_json, :created_at, :updated_at)
                ON CONFLICT(recommendation_date) DO UPDATE SET
                    status = excluded.status,
                    symbol = excluded.symbol,
                    name = excluded.name,
                    board = excluded.board,
                    sector = excluded.sector,
                    close = excluded.close,
                    score = excluded.score,
                    reason = excluded.reason,
                    filter_summary = excluded.filter_summary,
                    data_quality = excluded.data_quality,
                    source_run_id = excluded.source_run_id,
                    payload_json = excluded.payload_json,
                    updated_at = excluded.updated_at
                """,
                stored,
            )
        return stored

    def get_latest_daily_recommendation(self) -> Dict[str, object]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_recommendations ORDER BY recommendation_date DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else {}

    def get_recent_daily_recommendations(self, limit: int = 20) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query(
                "SELECT * FROM daily_recommendations ORDER BY recommendation_date DESC LIMIT ?",
                conn,
                params=(int(limit),),
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_universe (
                    symbol TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    board TEXT NOT NULL DEFAULT '',
                    sector TEXT NOT NULL DEFAULT '',
                    is_st INTEGER NOT NULL DEFAULT 0,
                    is_delisting_risk INTEGER NOT NULL DEFAULT 0,
                    listed_date TEXT NOT NULL DEFAULT '',
                    latest_price REAL,
                    latest_amount REAL,
                    data_source TEXT NOT NULL DEFAULT '',
                    data_quality TEXT NOT NULL DEFAULT 'unknown',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_daily_history (
                    symbol TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    open REAL,
                    high REAL,
                    low REAL,
                    close REAL,
                    volume REAL,
                    amount REAL,
                    pct_change REAL,
                    turnover_rate REAL,
                    is_suspended INTEGER NOT NULL DEFAULT 0,
                    is_limit_up INTEGER NOT NULL DEFAULT 0,
                    is_limit_down INTEGER NOT NULL DEFAULT 0,
                    is_st INTEGER NOT NULL DEFAULT 0,
                    is_delisting_risk INTEGER NOT NULL DEFAULT 0,
                    board TEXT NOT NULL DEFAULT '',
                    sector TEXT NOT NULL DEFAULT '',
                    data_quality TEXT NOT NULL DEFAULT 'ok',
                    source TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (symbol, trade_date)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_data_sync_runs (
                    id TEXT PRIMARY KEY,
                    sync_type TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    start_date TEXT,
                    end_date TEXT,
                    status TEXT NOT NULL,
                    universe_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    skipped_count INTEGER NOT NULL DEFAULT 0,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    progress_percent REAL NOT NULL DEFAULT 0,
                    failures_json TEXT NOT NULL DEFAULT '[]',
                    message TEXT NOT NULL DEFAULT ''
                )
                """
            )
            self._ensure_columns(
                conn,
                "market_data_sync_runs",
                {
                    "skipped_count": "INTEGER NOT NULL DEFAULT 0",
                    "progress_percent": "REAL NOT NULL DEFAULT 0",
                },
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_data_symbol_sync_status (
                    run_id TEXT NOT NULL,
                    sync_type TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    start_date TEXT NOT NULL DEFAULT '',
                    end_date TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    error_reason TEXT NOT NULL DEFAULT '',
                    row_count INTEGER NOT NULL DEFAULT 0,
                    elapsed_seconds REAL NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, symbol)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_recommendations (
                    recommendation_date TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    symbol TEXT,
                    name TEXT,
                    board TEXT,
                    sector TEXT,
                    close REAL,
                    score REAL,
                    reason TEXT NOT NULL DEFAULT '',
                    filter_summary TEXT NOT NULL DEFAULT '',
                    data_quality TEXT NOT NULL DEFAULT '',
                    source_run_id TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _ensure_columns(self, conn: sqlite3.Connection, table: str, columns: Dict[str, str]) -> None:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for column, definition in columns.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _prepare_universe(self, spot_quotes: pd.DataFrame) -> pd.DataFrame:
        frame = (spot_quotes if spot_quotes is not None else pd.DataFrame()).copy()
        if frame.empty:
            return pd.DataFrame(columns=["symbol", "name", "board", "sector", "is_st", "is_delisting_risk"])
        frame["symbol"] = frame.get("symbol", "").map(normalize_symbol)
        frame = frame[frame["symbol"].ne("")].copy()
        frame["name"] = _series(frame, "name", "").fillna(frame["symbol"]).astype(str)
        frame.loc[frame["name"].eq(""), "name"] = frame.loc[frame["name"].eq(""), "symbol"]
        frame["board"] = _series(frame, "board", "").fillna("").astype(str)
        frame.loc[frame["board"].eq(""), "board"] = frame.loc[frame["board"].eq(""), "symbol"].map(infer_board)
        frame["sector"] = _series(frame, "sector", "").fillna("").astype(str)
        missing_sector = frame["sector"].eq("")
        frame.loc[missing_sector, "sector"] = frame.loc[missing_sector].apply(
            lambda row: infer_sector(row["symbol"], row["name"]), axis=1
        )
        st_default = frame["name"].map(infer_st_risk)
        delisting_default = frame["name"].map(infer_delisting_risk)
        frame["is_st"] = _series_or_default(frame, "is_st", st_default).map(_to_bool_int)
        frame["is_delisting_risk"] = _series_or_default(frame, "is_delisting_risk", delisting_default).map(_to_bool_int)
        frame["listed_date"] = _series(frame, "listed_date", "").fillna("").astype(str)
        frame["latest_price"] = _series(frame, "latest_price", np.nan).map(lambda value: _to_float(value, np.nan))
        amount_source = _series(frame, "amount", np.nan) if "amount" in frame.columns else _series(frame, "latest_amount", np.nan)
        frame["latest_amount"] = amount_source.map(lambda value: _to_float(value, np.nan))
        frame["data_source"] = _series(frame, "source", "spot_quote").fillna("spot_quote").astype(str)
        frame["data_quality"] = _series(frame, "data_quality", "ok").fillna("ok").astype(str)
        frame["updated_at"] = _now()
        return frame.drop_duplicates(subset=["symbol"], keep="last").reset_index(drop=True)

    def _prepare_history(self, symbol: str, history: pd.DataFrame) -> pd.DataFrame:
        frame = (history if history is not None else pd.DataFrame()).copy()
        if frame.empty:
            return pd.DataFrame()
        normalized = normalize_symbol(symbol)
        date_column = "trade_date" if "trade_date" in frame.columns else "date"
        frame["trade_date"] = pd.to_datetime(frame[date_column], errors="coerce").dt.strftime("%Y-%m-%d")
        frame["symbol"] = _series(frame, "symbol", normalized).map(normalize_symbol).replace("", normalized)
        frame = frame[frame["trade_date"].notna()].copy()
        for column in ["open", "high", "low", "close", "volume", "amount", "pct_change", "turnover_rate"]:
            if column not in frame.columns:
                frame[column] = np.nan
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        frame["board"] = _series(frame, "board", "").fillna("").astype(str)
        frame.loc[frame["board"].eq(""), "board"] = frame.loc[frame["board"].eq(""), "symbol"].map(infer_board)
        frame["sector"] = _series(frame, "sector", "").fillna("").astype(str)
        frame["is_st"] = _series(frame, "is_st", False).map(_to_bool_int)
        frame["is_delisting_risk"] = _series(frame, "is_delisting_risk", False).map(_to_bool_int)
        frame = frame.sort_values(["symbol", "trade_date"]).reset_index(drop=True)
        previous_close = frame.groupby("symbol")["close"].shift(1)
        pct_from_previous = frame["close"] / previous_close.replace(0, np.nan) - 1
        limit_rates = frame.apply(lambda row: _limit_rate(row["board"], bool(row["is_st"])), axis=1)
        inferred_limit_up = pct_from_previous >= (limit_rates - 0.002)
        inferred_limit_down = pct_from_previous <= (-limit_rates + 0.002)
        frame["is_limit_up"] = _series_or_default(frame, "is_limit_up", inferred_limit_up).map(_to_bool_int)
        frame["is_limit_down"] = _series_or_default(frame, "is_limit_down", inferred_limit_down).map(_to_bool_int)
        inferred_suspended = frame["close"].isna() | frame["amount"].fillna(0).le(0)
        frame["is_suspended"] = _series_or_default(frame, "is_suspended", inferred_suspended).map(_to_bool_int)
        inferred_quality = np.where(frame["is_suspended"].astype(bool), "inferred_suspended", "ok")
        frame["data_quality"] = _series_or_default(frame, "data_quality", pd.Series(inferred_quality, index=frame.index)).fillna("ok").astype(str)
        frame["source"] = _series(frame, "source", "history").fillna("history").astype(str)
        frame["updated_at"] = _now()
        return frame[
            [
                "symbol",
                "trade_date",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "amount",
                "pct_change",
                "turnover_rate",
                "is_suspended",
                "is_limit_up",
                "is_limit_down",
                "is_st",
                "is_delisting_risk",
                "board",
                "sector",
                "data_quality",
                "source",
                "updated_at",
            ]
        ].drop_duplicates(subset=["symbol", "trade_date"], keep="last")


class DailyRecommendationService:
    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH):
        self.store = MarketDataStore(db_path)

    def get_latest_daily_recommendation(self) -> Dict[str, object]:
        return self.store.get_latest_daily_recommendation()

    def get_recent_daily_recommendations(self, limit: int = 20) -> pd.DataFrame:
        return self.store.get_recent_daily_recommendations(limit=limit)


def _limit_rate(board: str, is_st: bool) -> float:
    if is_st:
        return 0.05
    if board in {"创业板", "科创板"}:
        return 0.20
    if board == "北交所":
        return 0.30
    return 0.10


def _progress(callback: Optional[Callable[[dict], None]], event: dict) -> None:
    if callback is not None:
        callback(event)


def _symbol_fetch_window(
    store: MarketDataStore,
    symbol: str,
    start_date: object,
    end_date: object,
    *,
    resume: bool,
) -> tuple[Optional[pd.Timestamp], Optional[pd.Timestamp], str]:
    start = pd.to_datetime(start_date)
    end = pd.to_datetime(end_date)
    if resume and store.history_covers_range(symbol, start, end):
        return None, None, "SKIPPED"
    bounds = store.history_date_bounds(symbol)
    latest = pd.to_datetime(bounds["end_date"]) if resume and bounds["end_date"] else None
    fetch_start = latest + timedelta(days=1) if latest is not None and latest >= start else start
    if fetch_start > end:
        return None, None, "SKIPPED"
    return fetch_start, end, "FETCH"


def _sync_symbol_history(
    *,
    db_path: Path | str,
    provider: object,
    run_id: str,
    sync_type: str,
    symbol: str,
    start_date: object,
    end_date: object,
    retry_attempts: int,
    resume: bool,
) -> Dict[str, object]:
    store = MarketDataStore(db_path)
    started = time.monotonic()
    fetch_start, fetch_end, action = _symbol_fetch_window(store, symbol, start_date, end_date, resume=resume)
    if action == "SKIPPED":
        payload = store.record_symbol_sync_status(
            run_id=run_id,
            sync_type=sync_type,
            symbol=symbol,
            start_date=start_date,
            end_date=end_date,
            status="SKIPPED",
            row_count=0,
            elapsed_seconds=time.monotonic() - started,
        )
        return {**payload, "status": "SKIPPED"}

    attempts = max(int(retry_attempts or 1), 1)
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            frame = provider.get_stock_history(symbol, fetch_start, fetch_end)
            if frame is None or frame.empty:
                raise RuntimeError("history empty")
            upserted = store.upsert_history(symbol, frame)
            payload = store.record_symbol_sync_status(
                run_id=run_id,
                sync_type=sync_type,
                symbol=symbol,
                start_date=fetch_start,
                end_date=fetch_end,
                status="SUCCESS",
                retry_count=attempt - 1,
                row_count=int(upserted.get("upserted", 0)),
                elapsed_seconds=time.monotonic() - started,
            )
            return {**payload, "status": "SUCCESS"}
        except Exception as exc:
            last_error = str(exc)
            if attempt < attempts:
                time.sleep(min(0.2 * attempt, 1.0))

    payload = store.record_symbol_sync_status(
        run_id=run_id,
        sync_type=sync_type,
        symbol=symbol,
        start_date=fetch_start,
        end_date=fetch_end,
        status="FAILED",
        retry_count=attempts,
        error_reason=last_error,
        row_count=0,
        elapsed_seconds=time.monotonic() - started,
    )
    return {**payload, "status": "FAILED", "reason": last_error}


def _summarize_sync_results(
    *,
    store: MarketDataStore,
    run_id: str,
    sync_type: str,
    start_date: object,
    end_date: object,
    universe_count: int,
    results: list[Dict[str, object]],
    started_at: str,
) -> Dict[str, object]:
    success_count = sum(1 for item in results if item.get("status") == "SUCCESS")
    skipped_count = sum(1 for item in results if item.get("status") == "SKIPPED")
    failures = [
        {
            "symbol": item.get("symbol"),
            "reason": item.get("reason") or item.get("error_reason") or "",
            "retry_count": int(item.get("retry_count") or 0),
            "status": "待重试",
            "updated_at": item.get("updated_at") or _now(),
        }
        for item in results
        if item.get("status") == "FAILED"
    ]
    failed_count = len(failures)
    retry_count = sum(int(item.get("retry_count") or 0) for item in results)
    progress_percent = round((success_count + skipped_count) / universe_count * 100, 2) if universe_count else 0.0
    if failed_count == 0:
        status = "SUCCESS"
    elif success_count or skipped_count:
        status = "PARTIAL_SUCCESS"
    else:
        status = "FAILED" if sync_type == "backfill" else "DATA_NOT_READY"
    message = "同步完成" if failed_count == 0 else "部分股票同步失败，待重试"
    run = store.record_sync_run(
        sync_type,
        start_date,
        end_date,
        status,
        universe_count,
        success_count,
        failed_count,
        failures,
        message,
        run_id=run_id,
        skipped_count=skipped_count,
        retry_count=retry_count,
        progress_percent=progress_percent,
        started_at=started_at,
        finished_at=_now(),
    )
    return {
        "status": status,
        "sync_run_id": run["id"],
        "universe_count": universe_count,
        "success_count": success_count,
        "failed_count": failed_count,
        "skipped_count": skipped_count,
        "retry_count": retry_count,
        "progress_percent": progress_percent,
        "failures": failures,
    }


def backfill_full_market_history(
    db_path: Path | str,
    provider: object,
    start_date: object,
    end_date: object,
    *,
    max_workers: int = DEFAULT_SYNC_MAX_WORKERS,
    retry_attempts: int = DEFAULT_SYNC_RETRY_ATTEMPTS,
    resume: bool = True,
    limit: Optional[int] = None,
    progress_callback: Optional[Callable[[dict], None]] = None,
) -> Dict[str, object]:
    store = MarketDataStore(db_path)
    run_id = f"sync_{uuid.uuid4().hex[:12]}"
    started_at = _now()
    spot = provider.get_spot_quotes()
    store.upsert_universe(spot)
    symbols = [normalize_symbol(symbol) for symbol in spot.get("symbol", [])]
    symbols = [symbol for symbol in symbols if symbol]
    if limit is not None:
        symbols = symbols[: int(limit)]
    _progress(progress_callback, {"event": "start", "run_id": run_id, "sync_type": "backfill", "total": len(symbols)})
    results: list[Dict[str, object]] = []
    worker_count = max(int(max_workers or 1), 1)
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = {
            executor.submit(
                _sync_symbol_history,
                db_path=db_path,
                provider=provider,
                run_id=run_id,
                sync_type="backfill",
                symbol=symbol,
                start_date=start_date,
                end_date=end_date,
                retry_attempts=retry_attempts,
                resume=resume,
            ): symbol
            for symbol in symbols
        }
        for index, future in enumerate(as_completed(futures), start=1):
            result = future.result()
            results.append(result)
            _progress(progress_callback, {"event": "symbol_done", "done": index, "total": len(symbols), **result})
    summary = _summarize_sync_results(
        store=store,
        run_id=run_id,
        sync_type="backfill",
        start_date=start_date,
        end_date=end_date,
        universe_count=len(symbols),
        results=results,
        started_at=started_at,
    )
    _progress(progress_callback, {"event": "finish", **summary})
    return summary


def update_daily_market_history(
    db_path: Path | str,
    provider: object,
    as_of_date: object,
    *,
    max_workers: int = DEFAULT_SYNC_MAX_WORKERS,
    retry_attempts: int = DEFAULT_SYNC_RETRY_ATTEMPTS,
    resume: bool = True,
    limit: Optional[int] = None,
    progress_callback: Optional[Callable[[dict], None]] = None,
) -> Dict[str, object]:
    store = MarketDataStore(db_path)
    run_id = f"sync_{uuid.uuid4().hex[:12]}"
    started_at = _now()
    spot = provider.get_spot_quotes()
    if spot is not None and not spot.empty:
        store.upsert_universe(spot)
    universe = store.get_universe(active_only=True)
    symbols = [normalize_symbol(symbol) for symbol in universe.get("symbol", [])]
    as_of = pd.to_datetime(as_of_date)
    if limit is not None:
        symbols = symbols[: int(limit)]
    _progress(progress_callback, {"event": "start", "run_id": run_id, "sync_type": "incremental", "total": len(symbols)})
    tasks = []
    for symbol in symbols:
        latest = store.latest_trade_date(symbol)
        start = pd.to_datetime(latest) + timedelta(days=1) if latest else as_of - timedelta(days=7)
        tasks.append((symbol, start, as_of))
    results: list[Dict[str, object]] = []
    worker_count = max(int(max_workers or 1), 1)
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = {
            executor.submit(
                _sync_symbol_history,
                db_path=db_path,
                provider=provider,
                run_id=run_id,
                sync_type="incremental",
                symbol=symbol,
                start_date=start,
                end_date=end,
                retry_attempts=retry_attempts,
                resume=resume,
            ): symbol
            for symbol, start, end in tasks
        }
        for index, future in enumerate(as_completed(futures), start=1):
            result = future.result()
            results.append(result)
            _progress(progress_callback, {"event": "symbol_done", "done": index, "total": len(tasks), **result})
    summary = _summarize_sync_results(
        store=store,
        run_id=run_id,
        sync_type="incremental",
        start_date=as_of,
        end_date=as_of,
        universe_count=len(symbols),
        results=results,
        started_at=started_at,
    )
    _progress(progress_callback, {"event": "finish", **summary})
    return summary


def _config(config: DailyRecommendationConfig | dict | None) -> DailyRecommendationConfig:
    if config is None:
        return DailyRecommendationConfig()
    if isinstance(config, DailyRecommendationConfig):
        return config
    allowed = {
        "min_score_threshold",
        "min_avg_amount_20d",
        "min_history_days",
        "lookback_days",
        "min_risk_score",
    }
    return DailyRecommendationConfig(**{key: value for key, value in dict(config).items() if key in allowed})


def _clip_score(value: float) -> float:
    return float(np.clip(value, 0, 100))


def _bool_field(row: pd.Series, column: str) -> bool:
    return bool(_to_bool_int(row.get(column, False)))


def _history_date_column(frame: pd.DataFrame) -> str:
    return "trade_date" if "trade_date" in frame.columns else "date"


def _prepare_scoring_history(history: pd.DataFrame, recommendation_date: object, config: DailyRecommendationConfig) -> pd.DataFrame:
    frame = (history if history is not None else pd.DataFrame()).copy()
    if frame.empty:
        return pd.DataFrame()
    date_column = _history_date_column(frame)
    frame[date_column] = pd.to_datetime(frame[date_column], errors="coerce")
    frame = frame[frame[date_column].le(pd.to_datetime(recommendation_date))].copy()
    if frame.empty:
        return pd.DataFrame()
    for column in ["open", "high", "low", "close", "volume", "amount", "pct_change", "turnover_rate"]:
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    suspended = _series(frame, "is_suspended", False).map(_to_bool_int).astype(bool)
    frame = frame[frame["close"].notna() & frame["amount"].fillna(0).gt(0) & ~suspended].copy()
    return frame.sort_values(date_column).tail(config.lookback_days).reset_index(drop=True)


def _max_drawdown(close: pd.Series) -> float:
    clean = pd.to_numeric(close, errors="coerce").dropna().astype(float)
    if len(clean) < 2:
        return 0.0
    peaks = clean.cummax()
    return float((clean / peaks - 1).min())


def _return(close: pd.Series, days: int) -> float:
    clean = pd.to_numeric(close, errors="coerce").dropna().astype(float)
    if len(clean) <= days:
        first = clean.iloc[0] if len(clean) else np.nan
    else:
        first = clean.iloc[-days - 1]
    last = clean.iloc[-1] if len(clean) else np.nan
    if pd.isna(first) or pd.isna(last) or float(first) == 0:
        return 0.0
    return float(last / first - 1)


def _score_candidate(stock: pd.Series, history: pd.DataFrame, recommendation_date: object, config: DailyRecommendationConfig) -> Dict[str, object] | None:
    symbol = normalize_symbol(stock.get("symbol"))
    recent = _prepare_scoring_history(history, recommendation_date, config)
    if len(recent) < config.min_history_days:
        return {"filtered": True, "reason": f"{symbol} 历史不足", "symbol": symbol}

    latest = recent.tail(1).iloc[0]
    board = str(stock.get("board") or latest.get("board") or infer_board(symbol))
    if board in {"北交所", "科创板", "创业板"}:
        return {"filtered": True, "reason": f"{symbol} {board}", "symbol": symbol}
    if _bool_field(stock, "is_st") or _bool_field(stock, "is_delisting_risk") or _bool_field(latest, "is_st"):
        return {"filtered": True, "reason": f"{symbol} ST/退市风险", "symbol": symbol}
    if _bool_field(latest, "is_limit_up") or _bool_field(latest, "is_limit_down"):
        return {"filtered": True, "reason": f"{symbol} 不可交易状态", "symbol": symbol}

    amount_window = pd.to_numeric(recent.tail(20)["amount"], errors="coerce").fillna(0)
    avg_amount_20d = float(amount_window.mean()) if not amount_window.empty else 0.0
    if avg_amount_20d < config.min_avg_amount_20d:
        return {"filtered": True, "reason": f"{symbol} 成交额过低", "symbol": symbol}

    close = pd.to_numeric(recent["close"], errors="coerce").astype(float)
    latest_close = float(close.iloc[-1])
    ma5 = float(close.tail(5).mean())
    ma20 = float(close.tail(20).mean())
    return_20d = _return(close, min(20, len(close) - 1))
    return_5d = _return(close, min(5, len(close) - 1))
    return_3d = _return(close, min(3, len(close) - 1))
    max_drawdown_20d = _max_drawdown(close.tail(20))
    daily_returns = close.pct_change().dropna()
    volatility_20d = float(daily_returns.tail(20).std(ddof=0)) if not daily_returns.empty else 0.0
    recent_drawdown = float(latest_close / close.tail(5).max() - 1) if float(close.tail(5).max()) else 0.0
    latest_amount = float(amount_window.iloc[-1]) if not amount_window.empty else 0.0
    amount_ratio = latest_amount / avg_amount_20d if avg_amount_20d else 0.0
    amount_percentile = float((amount_window <= latest_amount).sum() / len(amount_window)) if len(amount_window) else 0.0

    trend_return_score = _clip_score(50 + return_20d / 0.20 * 50)
    ma_bias_score = _clip_score(50 + (latest_close / ma20 - 1 if ma20 else 0.0) / 0.08 * 50)
    ma_alignment_score = 70.0 if ma5 >= ma20 else 35.0
    trend_score = _clip_score(trend_return_score * 0.45 + ma_bias_score * 0.35 + ma_alignment_score * 0.20)

    amount_level_score = _clip_score(50 + (avg_amount_20d - config.min_avg_amount_20d) / 150000000.0 * 50)
    amount_ratio_score = _clip_score(50 + (amount_ratio - 1) / 1.0 * 35)
    liquidity_score = _clip_score(amount_level_score * 0.55 + amount_ratio_score * 0.25 + amount_percentile * 100 * 0.20)

    volatility_score = _clip_score(100 - volatility_20d / 0.04 * 70)
    drawdown_score = _clip_score(100 - abs(max_drawdown_20d) / 0.15 * 80)
    recent_drawdown_score = _clip_score(100 - abs(recent_drawdown) / 0.08 * 60)
    risk_score = _clip_score(volatility_score * 0.45 + drawdown_score * 0.40 + recent_drawdown_score * 0.15)
    if risk_score < config.min_risk_score:
        return {"filtered": True, "reason": f"{symbol} 波动风险过高", "symbol": symbol}

    return_5d_score = _clip_score(50 + return_5d / 0.08 * 50)
    return_3d_score = _clip_score(50 + return_3d / 0.05 * 45)
    pullback_score = _clip_score(100 - abs(recent_drawdown) / 0.08 * 50)
    momentum_score = _clip_score(return_5d_score * 0.50 + return_3d_score * 0.30 + pullback_score * 0.20)

    daily_score = _clip_score(
        trend_score * 0.35 + liquidity_score * 0.25 + risk_score * 0.25 + momentum_score * 0.15
    )
    reason = (
        f"趋势：近20日收益 {return_20d:.2%}，收盘价相对20日均线 {(latest_close / ma20 - 1 if ma20 else 0.0):.2%}；"
        f"成交量/流动性：近20日平均成交额 {avg_amount_20d:,.0f}，量能比 {amount_ratio:.2f}；"
        f"波动风险：20日波动率 {volatility_20d:.2%}，最大回撤 {max_drawdown_20d:.2%}；"
        f"收益回撤：近5日收益 {return_5d:.2%}，短期回撤 {recent_drawdown:.2%}"
    )
    return {
        "status": "READY",
        "symbol": symbol,
        "name": str(stock.get("name") or symbol),
        "board": board,
        "sector": str(stock.get("sector") or latest.get("sector") or ""),
        "close": latest_close,
        "score": daily_score,
        "daily_score": daily_score,
        "trend_score": trend_score,
        "liquidity_score": liquidity_score,
        "risk_score": risk_score,
        "momentum_score": momentum_score,
        "avg_amount_20d": avg_amount_20d,
        "effective_trade_days": int(len(recent)),
        "lookback_days": int(len(recent)),
        "latest_close": latest_close,
        "return_5d": return_5d,
        "return_20d": return_20d,
        "max_drawdown_20d": max_drawdown_20d,
        "volatility_20d": volatility_20d,
        "recent_drawdown": recent_drawdown,
        "reason": reason,
        "reason_details": {
            "trend": f"近20日收益 {return_20d:.2%}，均线偏离 {(latest_close / ma20 - 1 if ma20 else 0.0):.2%}",
            "liquidity": f"近20日平均成交额 {avg_amount_20d:,.0f}，量能比 {amount_ratio:.2f}",
            "risk": f"20日波动率 {volatility_20d:.2%}，最大回撤 {max_drawdown_20d:.2%}",
            "momentum": f"近5日收益 {return_5d:.2%}，短期回撤 {recent_drawdown:.2%}",
        },
    }


def score_daily_candidates(
    universe: pd.DataFrame,
    histories: Dict[str, pd.DataFrame],
    recommendation_date: object,
    config: DailyRecommendationConfig | dict | None = None,
) -> Dict[str, object]:
    cfg = _config(config)
    frame = (universe if universe is not None else pd.DataFrame()).copy()
    candidates = []
    filter_reasons = []
    if frame.empty:
        return {
            "status": "NO_RECOMMENDATION",
            "reason_code": "NO_ELIGIBLE_CANDIDATES",
            "reason": "暂无每日推荐",
            "filter_summary": "无达标候选",
            "payload": {"filter_reasons": []},
        }
    for _, stock in frame.iterrows():
        symbol = normalize_symbol(stock.get("symbol"))
        scored = _score_candidate(stock, histories.get(symbol, pd.DataFrame()), recommendation_date, cfg)
        if not scored:
            continue
        if scored.get("filtered"):
            filter_reasons.append(str(scored["reason"]))
            continue
        candidates.append(scored)

    ranked = sorted(candidates, key=lambda item: item["daily_score"], reverse=True)
    if not ranked:
        summary = "；".join(filter_reasons) if filter_reasons else "无达标候选"
        return {
            "status": "NO_RECOMMENDATION",
            "reason_code": "NO_ELIGIBLE_CANDIDATES",
            "reason": "暂无每日推荐",
            "filter_summary": summary,
            "payload": {"filter_reasons": filter_reasons, "top_candidates": []},
        }

    for index, candidate in enumerate(ranked, start=1):
        candidate["rank"] = index
    rank_gap = float(ranked[0]["daily_score"] - ranked[1]["daily_score"]) if len(ranked) > 1 else None
    if float(ranked[0]["daily_score"]) < cfg.min_score_threshold:
        return {
            "status": "NO_RECOMMENDATION",
            "reason_code": "TOP_SCORE_BELOW_THRESHOLD",
            "score": float(ranked[0]["daily_score"]),
            "reason": f"最高分 {ranked[0]['daily_score']:.1f} 未达到最低阈值 {cfg.min_score_threshold:.1f}",
            "filter_summary": "；".join(filter_reasons),
            "payload": {"filter_reasons": filter_reasons, "top_candidates": ranked[:20], "rank_gap": rank_gap},
        }

    top = dict(ranked[0])
    top["rank_gap"] = rank_gap
    top["filter_summary"] = "；".join(filter_reasons)
    top["data_quality"] = "ok"
    top["payload"] = {"filter_reasons": filter_reasons, "top_candidates": ranked[:20], "rank_gap": rank_gap}
    return top


def generate_daily_recommendation(db_path: Path | str, recommendation_date: object) -> Dict[str, object]:
    store = MarketDataStore(db_path)
    date_text = pd.to_datetime(recommendation_date).strftime("%Y-%m-%d")
    latest_run = store.latest_sync_run()
    if latest_run and latest_run.get("end_date") and str(latest_run["end_date"]) < date_text:
        result = {
            "status": "NO_RECOMMENDATION",
            "reason_code": "DATA_NOT_UPDATED",
            "filter_summary": "数据未更新，待重试",
            "reason": "数据未更新，未生成当日推荐",
        }
        store.upsert_daily_recommendation(date_text, result)
        return result
    universe = store.get_universe(active_only=True)
    histories = {normalize_symbol(symbol): store.get_history(symbol) for symbol in universe.get("symbol", [])}
    result = score_daily_candidates(universe, histories, recommendation_date)
    store.upsert_daily_recommendation(date_text, result)
    return result


def _load_default_provider() -> object:
    from . import data_provider

    return data_provider


class _FixtureMarketDataProvider:
    def __init__(self) -> None:
        self.spot = pd.DataFrame(
            {
                "symbol": ["000001", "600519", "000002", "300001"],
                "name": ["平安银行", "贵州茅台", "万科A", "创业样本"],
                "latest_price": [12.0, 1800.0, 8.0, 20.0],
                "amount": [120000000, 180000000, 90000000, 150000000],
            }
        )

    def get_spot_quotes(self) -> pd.DataFrame:
        return self.spot.copy()

    def get_stock_history(self, symbol: object, start_date: object, end_date: object, adjust: str = "qfq") -> pd.DataFrame:
        normalized = normalize_symbol(symbol)
        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)
        dates = pd.bdate_range(start, end)
        if dates.empty:
            return pd.DataFrame()
        drift_map = {"000001": 0.012, "600519": 0.004, "000002": -0.003, "300001": 0.018}
        amount_map = {"000001": 120000000, "600519": 180000000, "000002": 90000000, "300001": 150000000}
        drift = drift_map.get(normalized, 0.002)
        base = 10.0 + (int(normalized[-2:] or "0") % 20)
        rows = []
        for index, day in enumerate(dates):
            close = base * (1 + drift) ** index
            rows.append(
                {
                    "date": day,
                    "symbol": normalized,
                    "open": close * 0.995,
                    "high": close * 1.01,
                    "low": close * 0.99,
                    "close": close,
                    "volume": 1000000 + index * 1000,
                    "amount": amount_map.get(normalized, 80000000),
                    "pct_change": drift * 100,
                    "turnover_rate": 1.2,
                    "source": "fixture",
                    "data_quality": "fixture_inferred",
                }
            )
        return pd.DataFrame(rows)


def _load_fixture_provider() -> object:
    return _FixtureMarketDataProvider()


def _cli_progress(event: dict) -> None:
    if event.get("event") == "symbol_done":
        print(
            f"[{event.get('sync_type', 'sync')}] {event.get('done')}/{event.get('total')} "
            f"{event.get('symbol')} {event.get('status')}",
            file=sys.stderr,
            flush=True,
        )
    elif event.get("event") == "start":
        print(f"[{event.get('sync_type', 'sync')}] start total={event.get('total')}", file=sys.stderr, flush=True)
    elif event.get("event") == "finish":
        print(
            f"[{event.get('sync_run_id')}] finish status={event.get('status')} "
            f"success={event.get('success_count')} skipped={event.get('skipped_count')} failed={event.get('failed_count')}",
            file=sys.stderr,
            flush=True,
        )


def run_backfill_cli(argv: Optional[list[str]] = None) -> Dict[str, object]:
    parser = argparse.ArgumentParser(description="Backfill full-market A-share history into SQLite.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--max-workers", type=int, default=DEFAULT_SYNC_MAX_WORKERS)
    parser.add_argument("--retry-attempts", type=int, default=DEFAULT_SYNC_RETRY_ATTEMPTS)
    parser.add_argument("--resume", action="store_true", default=True)
    parser.add_argument("--no-resume", dest="resume", action="store_false")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        return {
            "status": "DRY_RUN",
            "db_path": args.db_path,
            "start_date": args.start_date,
            "end_date": args.end_date,
            "max_workers": args.max_workers,
            "retry_attempts": args.retry_attempts,
            "resume": args.resume,
            "limit": args.limit,
            "fixture": args.fixture,
        }
    provider = _load_fixture_provider() if args.fixture else _load_default_provider()
    return backfill_full_market_history(
        args.db_path,
        provider,
        args.start_date,
        args.end_date,
        max_workers=args.max_workers,
        retry_attempts=args.retry_attempts,
        resume=args.resume,
        limit=args.limit,
        progress_callback=_cli_progress,
    )


def run_update_cli(argv: Optional[list[str]] = None) -> Dict[str, object]:
    parser = argparse.ArgumentParser(description="Incrementally update daily A-share history into SQLite.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--as-of-date", required=True)
    parser.add_argument("--max-workers", type=int, default=DEFAULT_SYNC_MAX_WORKERS)
    parser.add_argument("--retry-attempts", type=int, default=DEFAULT_SYNC_RETRY_ATTEMPTS)
    parser.add_argument("--resume", action="store_true", default=True)
    parser.add_argument("--no-resume", dest="resume", action="store_false")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        return {
            "status": "DRY_RUN",
            "db_path": args.db_path,
            "as_of_date": args.as_of_date,
            "max_workers": args.max_workers,
            "retry_attempts": args.retry_attempts,
            "resume": args.resume,
            "limit": args.limit,
            "fixture": args.fixture,
        }
    provider = _load_fixture_provider() if args.fixture else _load_default_provider()
    return update_daily_market_history(
        args.db_path,
        provider,
        args.as_of_date,
        max_workers=args.max_workers,
        retry_attempts=args.retry_attempts,
        resume=args.resume,
        limit=args.limit,
        progress_callback=_cli_progress,
    )


def run_generate_cli(argv: Optional[list[str]] = None) -> Dict[str, object]:
    parser = argparse.ArgumentParser(description="Generate one daily recommendation from SQLite market data.")
    parser.add_argument("--db-path", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--recommendation-date", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        return {"status": "DRY_RUN", "db_path": args.db_path, "recommendation_date": args.recommendation_date}
    return generate_daily_recommendation(args.db_path, args.recommendation_date)
