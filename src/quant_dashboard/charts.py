from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


NIGHT_PAPER = "#151b22"
NIGHT_PLOT = "#10161d"
NIGHT_TEXT = "#e6edf3"
NIGHT_GRID = "#293542"


def _apply_night_layout(fig: go.Figure) -> go.Figure:
    fig.update_layout(
        template="plotly_dark",
        paper_bgcolor=NIGHT_PAPER,
        plot_bgcolor=NIGHT_PLOT,
        font=dict(color=NIGHT_TEXT),
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color=NIGHT_TEXT)),
    )
    fig.update_xaxes(gridcolor=NIGHT_GRID, zerolinecolor=NIGHT_GRID, color=NIGHT_TEXT)
    fig.update_yaxes(gridcolor=NIGHT_GRID, zerolinecolor=NIGHT_GRID, color=NIGHT_TEXT)
    return fig


def _empty_figure(title: str) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(
        text="刷新数据后显示图表",
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
        showarrow=False,
        font=dict(size=14, color="#7b8794"),
    )
    fig.update_layout(
        title=title,
        template="plotly_dark",
        height=260,
        margin=dict(l=24, r=24, t=48, b=24),
        xaxis=dict(visible=False),
        yaxis=dict(visible=False),
    )
    fig.update_xaxes(visible=False, showgrid=False, zeroline=False)
    fig.update_yaxes(visible=False, showgrid=False, zeroline=False)
    return _apply_night_layout(fig)


def create_price_volume_figure(history: pd.DataFrame) -> go.Figure:
    if history.empty:
        return _empty_figure("K线与成交量")

    df = history.sort_values("date")
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.72, 0.28])
    fig.add_trace(
        go.Candlestick(
            x=df["date"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="K线",
            increasing_line_color="#d94f45",
            decreasing_line_color="#27845f",
        ),
        row=1,
        col=1,
    )
    if "buy_score" in df.columns:
        strong = df[df["buy_score"] >= 80]
        if not strong.empty:
            fig.add_trace(
                go.Scatter(
                    x=strong["date"],
                    y=strong["low"],
                    mode="markers",
                    name="强推荐",
                    marker=dict(symbol="triangle-up", size=10, color="#1f77b4"),
                ),
                row=1,
                col=1,
            )
    fig.add_trace(
        go.Bar(x=df["date"], y=df["volume"], name="成交量", marker_color="#8aa0b3"),
        row=2,
        col=1,
    )
    fig.update_layout(
        title="K线与成交量",
        height=520,
        margin=dict(l=40, r=20, t=48, b=36),
        xaxis_rangeslider_visible=False,
        legend_orientation="h",
    )
    fig.update_yaxes(title_text="价格", row=1, col=1)
    fig.update_yaxes(title_text="成交量", row=2, col=1)
    return _apply_night_layout(fig)


def create_recommendation_figure(scored_history: pd.DataFrame) -> go.Figure:
    if scored_history.empty or "buy_score" not in scored_history.columns:
        return _empty_figure("购买推荐指数")
    df = scored_history.sort_values("date")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["date"], y=df["buy_score"], mode="lines+markers", name="推荐指数"))
    component_names = {
        "technical_score": "技术面分",
        "capital_score": "资金面分",
        "fundamental_score": "基本面/估值分",
        "sentiment_score": "政策情绪分",
    }
    for column, label in component_names.items():
        if column in df.columns:
            fig.add_trace(
                go.Scatter(
                    x=df["date"],
                    y=df[column],
                    mode="lines",
                    name=label,
                    line=dict(width=1.4),
                    opacity=0.72,
                )
            )
    fig.add_hline(y=80, line_dash="dash", line_color="#d94f45", annotation_text="强推荐")
    fig.add_hline(y=60, line_dash="dot", line_color="#8aa0b3", annotation_text="观察")
    fig.update_layout(
        title="推荐指数与因子拆分",
        height=320,
        margin=dict(l=40, r=20, t=48, b=36),
        yaxis=dict(range=[0, 100]),
        legend_orientation="h",
    )
    return _apply_night_layout(fig)


def create_equity_figure(backtest: pd.DataFrame) -> go.Figure:
    if backtest.empty:
        return _empty_figure("策略净值")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(x=backtest["date"], y=backtest["strategy_net_value"], mode="lines", name="策略净值")
    )
    fig.add_trace(
        go.Scatter(x=backtest["date"], y=backtest["benchmark_net_value"], mode="lines", name="基准净值")
    )
    fig.update_layout(
        title="策略净值 vs 基准净值",
        height=320,
        margin=dict(l=40, r=20, t=48, b=36),
        legend_orientation="h",
    )
    return _apply_night_layout(fig)


def create_drawdown_figure(backtest: pd.DataFrame) -> go.Figure:
    if backtest.empty:
        return _empty_figure("策略回撤")
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=backtest["date"],
            y=backtest["drawdown"],
            mode="lines",
            fill="tozeroy",
            name="回撤",
            line=dict(color="#8a4f4f"),
        )
    )
    fig.update_layout(
        title="策略回撤",
        height=300,
        margin=dict(l=40, r=20, t=48, b=36),
        yaxis_tickformat=".1%",
    )
    return _apply_night_layout(fig)
