from __future__ import annotations

import numpy as np
import pandas as pd


def run_threshold_backtest(scored_history: pd.DataFrame, threshold: int = 60) -> pd.DataFrame:
    """Backtest a simple next-day holding rule based on the daily buy score."""
    if scored_history.empty:
        return pd.DataFrame(columns=["date", "strategy_net_value", "benchmark_net_value", "drawdown"])

    df = scored_history.copy().sort_values("date").reset_index(drop=True)
    df["daily_return"] = pd.to_numeric(df["close"], errors="coerce").pct_change().fillna(0.0)
    df["position"] = (pd.to_numeric(df["buy_score"], errors="coerce").fillna(0) >= threshold).astype(float)
    df["strategy_return"] = df["daily_return"] * df["position"].shift(1).fillna(0.0)
    df["strategy_net_value"] = (1 + df["strategy_return"]).cumprod()
    df["benchmark_net_value"] = (1 + df["daily_return"]).cumprod()
    running_peak = df["strategy_net_value"].cummax()
    df["drawdown"] = df["strategy_net_value"] / running_peak - 1
    return df


def group_performance(scored_frame: pd.DataFrame) -> pd.DataFrame:
    groups = [
        ("高分组", scored_frame["buy_score"] >= 80),
        ("中分组", scored_frame["buy_score"].between(60, 79)),
        ("低分组", scored_frame["buy_score"] < 60),
    ]
    rows = []
    for name, mask in groups:
        bucket = scored_frame.loc[mask]
        rows.append(
            {
                "group": name,
                "count": int(len(bucket)),
                "avg_future_return_5d": float(bucket["future_return_5d"].mean()) if len(bucket) else 0.0,
            }
        )
    return pd.DataFrame(rows)


def run_realistic_backtest(
    scored_history: pd.DataFrame,
    threshold: int = 60,
    transaction_cost: float = 0.0013,
    slippage: float = 0.0005,
    stamp_tax: float = 0.001,
    min_amount: float = 0.0,
    max_position: float = 1.0,
) -> pd.DataFrame:
    """Backtest a threshold strategy with basic V2.1 trading frictions."""
    if scored_history.empty:
        return pd.DataFrame(
            columns=[
                "date",
                "strategy_net_value",
                "benchmark_net_value",
                "drawdown",
                "turnover",
                "transaction_cost",
            ]
        )

    df = scored_history.copy().sort_values("date").reset_index(drop=True)
    df["daily_return"] = pd.to_numeric(df["close"], errors="coerce").pct_change().fillna(0.0)
    score_signal = pd.to_numeric(df.get("buy_score", 0), errors="coerce").fillna(0) >= threshold
    amount = pd.to_numeric(df.get("amount", min_amount + 1), errors="coerce").fillna(0)
    tradable = df.get("is_tradable", pd.Series(True, index=df.index)).fillna(True).astype(bool)
    st_risk = df.get("is_st", pd.Series(False, index=df.index)).fillna(False).astype(bool)
    delisting_risk = df.get("is_delisting_risk", pd.Series(False, index=df.index)).fillna(False).astype(bool)
    limit_up = df.get("is_limit_up", pd.Series(False, index=df.index)).fillna(False).astype(bool)
    limit_down = df.get("is_limit_down", pd.Series(False, index=df.index)).fillna(False).astype(bool)
    liquid = amount >= float(min_amount)
    target_position = (score_signal & tradable & liquid & ~st_risk & ~delisting_risk).astype(float)
    target_position = target_position * float(np.clip(max_position, 0, 1))
    positions = []
    previous = 0.0
    for index, target in target_position.items():
        desired = float(target)
        if desired > previous and bool(limit_up.iloc[index]):
            desired = previous
        if desired < previous and bool(limit_down.iloc[index]):
            desired = previous
        positions.append(desired)
        previous = desired
    df["position"] = pd.Series(positions, index=df.index)
    previous_position = df["position"].shift(1).fillna(0.0)
    buy_turnover = (df["position"] - previous_position).clip(lower=0)
    sell_turnover = (previous_position - df["position"]).clip(lower=0)
    df["turnover"] = buy_turnover + sell_turnover
    df["transaction_cost"] = df["turnover"] * (float(transaction_cost) + float(slippage)) + sell_turnover * float(stamp_tax)
    df["strategy_return"] = df["daily_return"] * previous_position - df["transaction_cost"]
    df["strategy_net_value"] = (1 + df["strategy_return"]).cumprod()
    df["benchmark_net_value"] = (1 + df["daily_return"]).cumprod()
    running_peak = df["strategy_net_value"].cummax()
    df["drawdown"] = df["strategy_net_value"] / running_peak - 1
    return df


def summarize_backtest(backtest: pd.DataFrame) -> dict:
    if backtest.empty:
        return {
            "cumulative_return": 0.0,
            "annualized_return": 0.0,
            "annualized_volatility": 0.0,
            "sharpe": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "win_rate": 0.0,
            "profit_loss_ratio": 0.0,
            "average_holding_days": 0.0,
            "turnover": 0.0,
            "excess_return": 0.0,
            "drawdown_duration": 0,
        }

    returns = pd.to_numeric(backtest.get("strategy_return", 0), errors="coerce").fillna(0.0)
    benchmark = pd.to_numeric(backtest.get("benchmark_net_value", 1), errors="coerce").fillna(1.0)
    strategy = pd.to_numeric(backtest.get("strategy_net_value", 1), errors="coerce").fillna(1.0)
    periods = max(len(backtest), 1)
    cumulative_return = float(strategy.iloc[-1] - 1)
    benchmark_return = float(benchmark.iloc[-1] - 1)
    annualized_return = float((strategy.iloc[-1] ** (252 / periods)) - 1) if strategy.iloc[-1] > 0 else -1.0
    annualized_volatility = float(returns.std(ddof=0) * np.sqrt(252))
    sharpe = float(annualized_return / annualized_volatility) if annualized_volatility > 0 else 0.0
    max_drawdown = float(pd.to_numeric(backtest.get("drawdown", 0), errors="coerce").min())
    invested_returns = returns[returns != 0]
    wins = invested_returns[invested_returns > 0]
    losses = invested_returns[invested_returns < 0]
    position = pd.to_numeric(backtest.get("position", 0), errors="coerce").fillna(0.0)
    holding_streaks = []
    current_holding = 0
    for value in position:
        if value > 0:
            current_holding += 1
        elif current_holding:
            holding_streaks.append(current_holding)
            current_holding = 0
    if current_holding:
        holding_streaks.append(current_holding)
    drawdown_duration = 0
    current_drawdown = 0
    for value in pd.to_numeric(backtest.get("drawdown", 0), errors="coerce").fillna(0.0):
        if value < 0:
            current_drawdown += 1
            drawdown_duration = max(drawdown_duration, current_drawdown)
        else:
            current_drawdown = 0
    return {
        "cumulative_return": cumulative_return,
        "annualized_return": annualized_return,
        "annualized_volatility": annualized_volatility,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "calmar": float(annualized_return / abs(max_drawdown)) if max_drawdown < 0 else 0.0,
        "win_rate": float(len(wins) / len(invested_returns)) if len(invested_returns) else 0.0,
        "profit_loss_ratio": float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) else 0.0,
        "average_holding_days": float(np.mean(holding_streaks)) if holding_streaks else 0.0,
        "turnover": float(pd.to_numeric(backtest.get("turnover", 0), errors="coerce").sum()),
        "excess_return": cumulative_return - benchmark_return,
        "drawdown_duration": int(drawdown_duration),
    }
