# free signals: https://194-242-56-10.sslip.io/m/gh
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as dashboard_app
from app import app
from app import build_layout
from app import build_status
from app import count_available_symbols
from app import detect_new_symbols
from app import format_recommendation_records
from app import handle_manual_paper_order
from app import handle_paper_candidate_cancellation
from app import handle_paper_candidate_confirmation
from app import handle_paper_trade_action
from app import daily_recommendation_page
from app import market_sync_page
from app import load_symbol_pool
from app import paper_trading_dashboard
from app import RECOMMENDATION_COLUMNS
from app import save_symbol_pool
from app import selected_symbol_from_table_click
from app import summary_for_selected
from app import table_for_recommendations
from app import table_placeholder
from app import tab_visibility_styles
from app import route_visibility_styles


def walk_components(component):
    yield component
    children = getattr(component, "children", None)
    if children is None:
        return
    if not isinstance(children, (list, tuple)):
        children = [children]
    for child in children:
        if hasattr(child, "children") or hasattr(child, "id"):
            yield from walk_components(child)


def resolved_layout():
    return app.layout() if callable(app.layout) else app.layout


def find_component(component, component_id):
    for child in walk_components(component):
        if getattr(child, "id", None) == component_id:
            return child
    return None


def component_text(component):
    values = []
    for child in walk_components(component):
        children = getattr(child, "children", None)
        if isinstance(children, str):
            values.append(children)
    return " ".join(values)


def component_props(component):
    return component.to_plotly_json().get("props", {})


class LayoutTest(unittest.TestCase):
    def test_sidebar_uses_observation_pool_without_stock_code_filter(self):
        layout = resolved_layout()
        component_ids = {getattr(component, "id", None) for component in walk_components(layout)}
        labels = {
            getattr(component, "children", None)
            for component in walk_components(layout)
            if component.__class__.__name__ == "Label"
        }

        self.assertNotIn("selected-symbol", component_ids)
        self.assertNotIn("股票代码", labels)
        self.assertIn("symbol-pool", component_ids)
        self.assertIn("refresh-button", component_ids)
        self.assertIn(".pool-action-row", app.index_string)

    def test_browser_title_does_not_fall_back_to_updating(self):
        self.assertEqual(app.config.title, "A股量化交易推荐看板")
        self.assertIsNone(app.config.update_title)

    def test_index_string_uses_night_mode_palette(self):
        css = app.index_string

        self.assertIn("background: #090d10", css)
        self.assertIn("color: #e6edf3", css)
        self.assertIn(".sidebar { background: #111820", css)
        self.assertIn(".model-status { background: #151b22", css)
        self.assertIn(".summary div { background: #151b22", css)
        self.assertIn(".date-control .dash-datepicker { background: #0d1318", css)
        self.assertIn(".dash-header { background-color: #1d2732", css)

    def test_market_refresh_does_not_run_before_user_click(self):
        refresh_callbacks = [
            callback
            for callback in app._callback_list
            if "status.children" in callback.get("output", "")
            and any(item["id"] == "refresh-button" for item in callback.get("inputs", []))
        ]

        self.assertEqual(len(refresh_callbacks), 1)
        self.assertTrue(refresh_callbacks[0].get("prevent_initial_call"))

    def test_sidebar_exposes_historical_symbol_pool_dropdown(self):
        layout = resolved_layout()
        component_ids = {getattr(component, "id", None) for component in walk_components(layout)}
        labels = {
            getattr(component, "children", None)
            for component in walk_components(layout)
            if component.__class__.__name__ == "Label"
        }

        self.assertIn("symbol-pool-history", component_ids)
        self.assertIn("历史观察池", labels)

    def test_daily_recommendation_page_is_independent_route(self):
        layout = resolved_layout()
        component_ids = {getattr(component, "id", None) for component in walk_components(layout)}
        text = component_text(layout)

        self.assertIn("url", component_ids)
        self.assertIn("daily-recommendation-nav", component_ids)
        self.assertIn("daily-recommendation-page", component_ids)
        self.assertIn("每日推荐分析", text)
        self.assertIn("/daily-recommendation", text)

        (
            selected_style,
            model_style,
            tabs_style,
            rec_style,
            paper_style,
            charts_style,
            daily_style,
            market_style,
        ) = route_visibility_styles(
            "/daily-recommendation",
            "recommendations-tab",
        )

        self.assertEqual(daily_style, {})
        self.assertEqual(market_style["display"], "none")
        self.assertEqual(selected_style["display"], "none")
        self.assertEqual(model_style["display"], "none")
        self.assertEqual(tabs_style["display"], "none")
        self.assertEqual(rec_style["display"], "none")
        self.assertEqual(paper_style["display"], "none")
        self.assertEqual(charts_style["display"], "none")

    def test_market_sync_page_is_independent_route(self):
        layout = resolved_layout()
        component_ids = {getattr(component, "id", None) for component in walk_components(layout)}
        text = component_text(layout)

        self.assertIn("market-sync-nav", component_ids)
        self.assertIn("market-sync-page", component_ids)
        self.assertIn("全量行情同步运维", text)
        self.assertIn("/market-sync", text)

        (
            selected_style,
            model_style,
            tabs_style,
            rec_style,
            paper_style,
            charts_style,
            daily_style,
            market_style,
        ) = route_visibility_styles(
            "/market-sync",
            "recommendations-tab",
        )

        self.assertEqual(market_style, {})
        self.assertEqual(selected_style["display"], "none")
        self.assertEqual(model_style["display"], "none")
        self.assertEqual(tabs_style["display"], "none")
        self.assertEqual(rec_style["display"], "none")
        self.assertEqual(paper_style["display"], "none")
        self.assertEqual(charts_style["display"], "none")
        self.assertEqual(daily_style["display"], "none")

    def test_market_sync_empty_state_explains_no_run(self):
        page = market_sync_page({})
        component_ids = {getattr(component, "id", None) for component in walk_components(page)}
        text = component_text(page)

        self.assertIn("market-sync-empty-state", component_ids)
        self.assertIn("market-sync-risk-note", component_ids)
        self.assertIn("暂无同步运行记录", text)
        self.assertIn("等待全量行情同步任务写入 SQLite", text)
        self.assertIn("数据说明", text)

    def test_market_sync_fixture_renders_progress_failures_symbols_and_history(self):
        snapshot = {
            "latest_run": {
                "id": "sync_demo",
                "sync_type": "backfill",
                "started_at": "2026-07-03 09:00:00",
                "finished_at": "2026-07-03 09:03:00",
                "start_date": "2025-01-01",
                "end_date": "2026-07-03",
                "status": "PARTIAL_SUCCESS",
                "universe_count": 10,
                "success_count": 7,
                "failed_count": 1,
                "skipped_count": 1,
                "retry_count": 2,
                "message": "部分标的失败，等待重试",
            },
            "progress_percent": 80.0,
            "failures": [
                {
                    "symbol": "000001",
                    "status": "FAILED",
                    "retry_count": 2,
                    "error_reason": "接口超时",
                    "updated_at": "2026-07-03 09:03:00",
                }
            ],
            "symbol_statuses": [
                {"symbol": "000001", "status": "FAILED", "row_count": 0, "retry_count": 2, "error_reason": "接口超时"},
                {"symbol": "600519", "status": "SUCCESS", "row_count": 320, "retry_count": 0, "error_reason": ""},
            ],
            "recent_runs": [
                {"id": "sync_demo", "sync_type": "backfill", "status": "PARTIAL_SUCCESS", "progress": "80.0%"},
            ],
        }

        page = market_sync_page(snapshot)
        component_ids = {getattr(component, "id", None) for component in walk_components(page)}
        text = component_text(page)

        self.assertIn("market-sync-latest-run", component_ids)
        self.assertIn("market-sync-progress", component_ids)
        self.assertIn("market-sync-failure-table", component_ids)
        self.assertIn("market-sync-symbol-status-table", component_ids)
        self.assertIn("market-sync-recent-runs-table", component_ids)
        self.assertIn("80.0%", text)
        self.assertIn("成功", text)
        self.assertIn("失败", text)
        self.assertIn("跳过", text)
        self.assertIn("重试", text)
        self.assertIn("接口超时", text)

    def test_daily_recommendation_empty_state_explains_no_pick(self):
        page = daily_recommendation_page()
        component_ids = {getattr(component, "id", None) for component in walk_components(page)}
        text = component_text(page)

        self.assertIn("daily-empty-state", component_ids)
        self.assertIn("daily-risk-disclaimer", component_ids)
        self.assertIn("暂无每日推荐", text)
        self.assertIn("等待 Data/Model 服务提供每日推荐结果", text)
        self.assertIn("不构成投资建议", text)

    def test_daily_recommendation_fixture_renders_top_pick_history_and_candidate_action(self):
        payload = {
            "generated_at": "2026-07-01 09:35",
            "data_date": "2026-06-30",
            "data_range": "2026-06-01 至 2026-06-30",
            "top_pick": {
                "symbol": "000001",
                "name": "平安银行",
                "daily_score": 86.2,
                "core_reasons": ["20日成交额稳定放大", "收盘价站上短期均线"],
                "month_trend_summary": "近一个月趋势偏强，回撤处于可控区间。",
                "risk_notice": "需关注银行板块轮动和放量回落风险。",
            },
            "filter_stats": {
                "input_count": 10,
                "scored_count": 8,
                "eligible_count": 1,
                "reasons": [{"reason": "数据完整率不足", "count": 2}],
            },
            "history": [
                {
                    "date": "2026-06-30",
                    "symbol": "000001",
                    "name": "平安银行",
                    "daily_score": 86.2,
                    "reason": "放量突破",
                    "risk": "中",
                }
            ],
        }

        page = daily_recommendation_page(payload)
        component_ids = {getattr(component, "id", None) for component in walk_components(page)}
        text = component_text(page)

        self.assertIn("daily-top-pick-card", component_ids)
        self.assertIn("daily-filter-summary", component_ids)
        self.assertIn("daily-history-table", component_ids)
        self.assertIn("daily-paper-candidate-action", component_ids)
        self.assertIn("平安银行", text)
        self.assertIn("86.2", text)
        self.assertIn("20日成交额稳定放大", text)
        self.assertIn("最近 20 条", text)

    def test_symbol_pool_history_persists_named_code_sets(self):
        self.assertTrue(hasattr(dashboard_app, "save_symbol_pool_history"))
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "observation_pool_history.json"

            history = dashboard_app.save_symbol_pool_history(
                ["000001", "600519"],
                name_map={"000001": "平安银行", "600519": "贵州茅台"},
                path=path,
            )
            loaded = dashboard_app.load_symbol_pool_history(path=path)
            options = dashboard_app.format_symbol_pool_history_options(loaded)

            self.assertEqual(history[0]["symbols"], ["000001", "600519"])
            self.assertIn("平安银行", loaded[0]["label"])
            self.assertIn("贵州茅台", loaded[0]["label"])
            self.assertEqual(options[0]["value"], "000001,600519")

    def test_history_selection_formats_codes_for_observation_pool(self):
        self.assertTrue(hasattr(dashboard_app, "symbol_pool_value_from_history"))

        value = dashboard_app.symbol_pool_value_from_history("600519,997")

        self.assertEqual(value, "600519,000997")

    def test_layout_uses_hover_tooltips_without_indicator_guide_section(self):
        layout = resolved_layout()

        guide = find_component(layout, "indicator-guide")

        self.assertIsNone(guide)
        self.assertIn(".metric-tooltip:hover::after", app.index_string)
        self.assertNotIn(".indicator-guide", app.index_string)

    def test_summary_metric_cards_expose_hover_tooltips(self):
        summary = summary_for_selected(
            pd.DataFrame(
                {
                    "date": pd.to_datetime(["2024-01-02", "2024-01-02"]),
                    "symbol": ["000001", "600519"],
                    "name": ["平安银行", "贵州茅台"],
                    "market_return_1d": [0.012, 0.012],
                    "market_return_5d": [0.034, 0.034],
                }
            ),
            pd.DataFrame(
                {
                    "symbol": ["000001", "600519"],
                    "name": ["平安银行", "贵州茅台"],
                    "buy_score": [65, 55],
                    "risk_level": ["低", "高"],
                    "predicted_return_5d": [0.0321, -0.011],
                }
            ),
            pd.DataFrame({"group": ["高分组"], "avg_future_return_5d": [0.049]}),
        )

        cards = [
            component
            for component in walk_components(summary)
            if "summary-card" in str(component_props(component).get("className", ""))
        ]

        self.assertEqual(len(cards), 6)
        tooltips = [component_props(card).get("data-tooltip", "") for card in cards]
        self.assertTrue(all(tooltips))
        self.assertIn("观察池最新市场环境的平均近1日涨跌", " ".join(tooltips))
        self.assertIn("高风险标的数 / 观察池标的总数", " ".join(tooltips))
        self.assertTrue(all("title" not in component_props(card) for card in cards))

    def test_recommendation_table_headers_expose_hover_tooltips(self):
        grid = table_for_recommendations(pd.DataFrame())

        tooltip_header = grid.tooltip_header

        self.assertIn("buy_score", tooltip_header)
        self.assertIn("推荐指数", tooltip_header["buy_score"])
        self.assertIn("model_confidence", tooltip_header)
        self.assertIn("数据完整度", tooltip_header["model_confidence"])
        self.assertIn("predicted_return_5d", tooltip_header)
        self.assertIn("technical_score", tooltip_header)
        self.assertIn("data_completeness", tooltip_header)

    def test_recommendation_table_exposes_clickable_name_column(self):
        grids = [component for component in walk_components(table_for_recommendations(pd.DataFrame())) if getattr(component, "id", None) == "recommendations-grid"]

        self.assertEqual(len(grids), 1)
        column_ids = [column["id"] for column in grids[0].columns]
        self.assertIn("name", column_ids)
        self.assertIn(".dash-cell.column-1", app.index_string)

    def test_initial_layout_uses_empty_state_before_data_is_loaded(self):
        layout = resolved_layout()
        text = component_text(layout)

        self.assertIsNone(find_component(layout, "recommendations-grid"))
        self.assertIsNone(find_component(layout, "price-volume-chart"))
        self.assertIn("点击刷新数据并评分", text)
        self.assertIn("刷新后显示推荐列表", text)
        self.assertIn("刷新后显示K线、推荐指数和回测图表", text)

    def test_table_placeholder_has_readable_empty_state_copy(self):
        placeholder = table_placeholder()
        text = component_text(placeholder)

        self.assertIn("刷新后显示推荐列表", text)
        self.assertIn("不会显示空表格", text)

    def test_recommendation_table_exposes_predicted_future_return_column(self):
        column_map = {column["id"]: column["name"] for column in RECOMMENDATION_COLUMNS}

        self.assertEqual(column_map["predicted_return_5d"], "预测5日收益")
        self.assertEqual(column_map["buy_probability"], "买入信号概率")
        self.assertEqual(column_map["model_confidence"], "模型置信度")
        self.assertEqual(column_map["technical_score"], "技术面分")
        self.assertEqual(column_map["position_suggestion"], "仓位建议")
        self.assertEqual(column_map["score_percentile"], "历史分位")
        self.assertEqual(column_map["relative_rank"], "池内排名")
        self.assertEqual(column_map["dynamic_label_reason"], "标签原因")
        self.assertEqual(column_map["data_quality_reason"], "数据质量原因")

    def test_layout_exposes_paper_trading_tab_and_quick_candidate_column(self):
        layout = resolved_layout()
        component_ids = {getattr(component, "id", None) for component in walk_components(layout)}
        column_map = {column["id"]: column["name"] for column in RECOMMENDATION_COLUMNS}

        self.assertIn("main-tabs", component_ids)
        self.assertIn("paper-trading-panel", component_ids)
        self.assertEqual(column_map["paper_trade_action"], "模拟交易")

    def test_main_tabs_toggle_recommendation_and_paper_trading_sections(self):
        recommendation_style, paper_style, charts_style = tab_visibility_styles("recommendations-tab")
        self.assertEqual(recommendation_style, {})
        self.assertEqual(paper_style["display"], "none")
        self.assertEqual(charts_style, {})

        recommendation_style, paper_style, charts_style = tab_visibility_styles("paper-trading-tab")
        self.assertEqual(recommendation_style["display"], "none")
        self.assertEqual(paper_style, {})
        self.assertEqual(charts_style["display"], "none")

    def test_paper_trade_action_creates_candidate_from_recommendation_row(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            result = handle_paper_trade_action(
                {"row": 0, "column_id": "paper_trade_action"},
                [
                    {
                        "symbol": "000001",
                        "name": "平安银行",
                        "close": "12.50",
                        "recommendation_label": "强推荐",
                        "buy_score": 86,
                        "risk_level": "低",
                        "data_completeness": "90.0%",
                    }
                ],
                db_path=Path(temp_dir) / "paper.sqlite3",
            )

            self.assertIn("已生成模拟交易候选单", result)

    def test_paper_trade_confirmation_uses_recommendation_latest_price(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_paper_trade_action(
                {"row": 0, "column_id": "paper_trade_action"},
                [
                    {
                        "symbol": "000001",
                        "name": "平安银行",
                        "close": "12.50",
                        "recommendation_label": "强推荐",
                        "buy_score": 86,
                        "risk_level": "低",
                        "data_completeness": "90.0%",
                    }
                ],
                db_path=db_path,
            )
            service = dashboard_app.paper_trading_service(db_path)
            account = service.get_or_create_default_account()
            candidate = service.list_candidates(account["id"])[0]

            result = handle_paper_candidate_confirmation(candidate["id"], db_path=db_path)
            trade = service.list_trades(account["id"])[0]

            self.assertIn("模拟成交成功", result)
            self.assertAlmostEqual(trade["quote_price"], 12.50, places=2)

    def test_paper_trading_dashboard_shows_account_candidates_positions_and_trades(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_paper_trade_action(
                {"row": 0, "column_id": "paper_trade_action"},
                [
                    {
                        "symbol": "000001",
                        "name": "平安银行",
                        "recommendation_label": "强推荐",
                        "buy_score": 86,
                        "risk_level": "低",
                        "data_completeness": "90.0%",
                    }
                ],
                db_path=db_path,
            )

            dashboard = paper_trading_dashboard(db_path=db_path)
            text = component_text(dashboard)

            self.assertIn("账户总资产", text)
            self.assertIn("候选单", text)
            self.assertIn("平安银行", text)
            self.assertIn("模拟交易仅用于量化分析验证", text)

    def test_paper_candidate_confirmation_fills_trade_and_updates_dashboard_feedback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_paper_trade_action(
                {"row": 0, "column_id": "paper_trade_action"},
                [
                    {
                        "symbol": "000001",
                        "name": "平安银行",
                        "close": "10.00",
                        "recommendation_label": "强推荐",
                        "buy_score": 86,
                        "risk_level": "低",
                        "data_completeness": "90.0%",
                    }
                ],
                db_path=db_path,
            )
            dashboard = paper_trading_dashboard(db_path=db_path)
            candidate_id = dashboard_app.paper_trading_service(db_path).list_candidates(
                dashboard_app.paper_trading_service(db_path).get_or_create_default_account()["id"]
            )[0]["id"]

            result = handle_paper_candidate_confirmation(candidate_id, db_path=db_path)
            dashboard = paper_trading_dashboard(db_path=db_path, status_message=result)
            text = component_text(dashboard)

            self.assertIn("模拟成交成功", result)
            self.assertIn("成交", text)
            self.assertIn("委托", text)
            self.assertIn("模型反评估", text)
            self.assertIn("成交率", text)

    def test_paper_trading_dashboard_shows_equity_and_drawdown_charts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_manual_paper_order("000001", "买入", 100, "10.00", db_path=db_path)
            service = dashboard_app.paper_trading_service(db_path)
            account = service.get_or_create_default_account()
            candidate = service.list_candidates(account["id"])[0]
            handle_paper_candidate_confirmation(candidate["id"], db_path=db_path)

            dashboard = paper_trading_dashboard(db_path=db_path)
            text = component_text(dashboard)

            self.assertIsNotNone(find_component(dashboard, "paper-equity-curve-chart"))
            self.assertIsNotNone(find_component(dashboard, "paper-drawdown-chart"))
            self.assertIn("分组维度", text)

    def test_manual_paper_order_creates_pending_candidate_from_form_input(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"

            result = handle_manual_paper_order("000001", "买入", 100, "10.00", db_path=db_path)
            dashboard = paper_trading_dashboard(db_path=db_path, status_message=result)
            text = component_text(dashboard)

            self.assertIn("已生成手动模拟候选单", result)
            self.assertIn("手动下单", text)
            self.assertIn("候选单", text)
            self.assertIn("000001", text)

    def test_paper_candidate_cancellation_marks_candidate_cancelled(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_manual_paper_order("000001", "买入", 100, "10.00", db_path=db_path)
            service = dashboard_app.paper_trading_service(db_path)
            account = service.get_or_create_default_account()
            candidate = service.list_candidates(account["id"])[0]

            result = handle_paper_candidate_cancellation(candidate["id"], db_path=db_path)
            dashboard = paper_trading_dashboard(db_path=db_path, status_message=result)
            text = component_text(dashboard)

            self.assertIn("已取消模拟交易候选单", result)
            self.assertIn("CANCELLED", text)
            self.assertIn("取消", text)

    def test_paper_candidate_rejection_shows_risk_reason(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "paper.sqlite3"
            handle_manual_paper_order("000001", "卖出", 100, "10.00", db_path=db_path)
            service = dashboard_app.paper_trading_service(db_path)
            account = service.get_or_create_default_account()
            candidate = service.list_candidates(account["id"])[0]

            result = handle_paper_candidate_confirmation(candidate["id"], db_path=db_path)
            dashboard = paper_trading_dashboard(db_path=db_path, status_message=result)
            text = component_text(dashboard)

            self.assertIn("模拟成交失败", result)
            self.assertIn("可用持仓不足", text)
            self.assertIn("REJECTED", text)

    def test_paper_trading_callback_accepts_quick_manual_and_candidate_confirmation_inputs(self):
        paper_callbacks = [
            callback
            for callback in app._callback_list
            if "paper-trading-section.children" in callback.get("output", "")
        ]
        input_ids = {item["id"] for callback in paper_callbacks for item in callback.get("inputs", [])}

        self.assertIn("recommendations-grid", input_ids)
        self.assertIn("manual-paper-submit", input_ids)
        self.assertIn("paper-candidates-grid", input_ids)

    def test_format_recommendation_records_formats_predicted_return_as_percent(self):
        records = format_recommendation_records(
            pd.DataFrame(
                {
                    "symbol": ["000997"],
                    "name": ["新大陆"],
                    "close": [17.84],
                    "buy_score": [65],
                    "technical_score": [68],
                    "capital_score": [55],
                    "fundamental_score": [50],
                    "sentiment_score": [52],
                    "risk_penalty": [8],
                    "buy_probability": [0.65],
                    "predicted_return_5d": [0.0321],
                    "predicted_return_range": ["1.00% ~ 5.00%"],
                    "model_confidence": [0.24],
                    "data_completeness": [0.8],
                    "risk_level": ["中"],
                    "position_suggestion": ["0%-10%"],
                    "recommendation_label": ["观察"],
                    "score_percentile": [0.73],
                    "relative_rank": [2],
                    "dynamic_label_reason": ["达到动态阈值，风险可控"],
                    "data_quality_reason": ["基本面/估值缺失：roe、revenue_growth"],
                    "paper_trade_action": ["生成候选单"],
                    "top_factors": [["近5日收益率上升 3.20%"]],
                }
            )
        )

        self.assertEqual(records[0]["predicted_return_5d"], "3.21%")
        self.assertEqual(records[0]["model_confidence"], "24.0%")
        self.assertEqual(records[0]["data_completeness"], "80.0%")
        self.assertEqual(records[0]["score_percentile"], "73.0%")
        self.assertEqual(records[0]["relative_rank"], "2")
        self.assertEqual(records[0]["dynamic_label_reason"], "达到动态阈值，风险可控")
        self.assertEqual(records[0]["data_quality_reason"], "基本面/估值缺失：roe、revenue_growth")

    def test_summary_shows_market_and_sector_overview_without_stock_identity(self):
        summary = summary_for_selected(
            pd.DataFrame(
                {
                    "date": pd.to_datetime(["2024-01-02", "2024-01-02"]),
                    "symbol": ["000001", "600519"],
                    "name": ["平安银行", "贵州茅台"],
                    "market_return_1d": [0.012, 0.012],
                    "market_return_5d": [0.034, 0.034],
                }
            ),
            pd.DataFrame(
                {
                    "symbol": ["000001", "600519"],
                    "name": ["平安银行", "贵州茅台"],
                    "buy_score": [65, 55],
                    "recommendation_label": ["观察", "不推荐"],
                    "risk_level": ["低", "高"],
                    "predicted_return_5d": [0.0321, -0.011],
                }
            ),
            pd.DataFrame({"group": ["高分组"], "avg_future_return_5d": [0.049]}),
        )
        text = component_text(summary)

        self.assertIn("大盘近1日", text)
        self.assertIn("大盘近5日", text)
        self.assertIn("北向资金", text)
        self.assertIn("两融变化", text)
        self.assertIn("强势板块", text)
        self.assertIn("市场风险", text)
        self.assertNotIn("当前标的", text)
        self.assertNotIn("000001", text)
        self.assertNotIn("平安银行", text)

    def test_name_column_click_selects_symbol_from_table_row(self):
        rows = [{"symbol": "000001", "name": "平安银行"}, {"symbol": "600519", "name": "贵州茅台"}]

        selected = selected_symbol_from_table_click({"row": 1, "column_id": "name"}, rows, "000001")

        self.assertEqual(selected, "600519")
        self.assertEqual(selected_symbol_from_table_click({"row": 1, "column_id": "buy_score"}, rows, "000001"), "000001")

    def test_status_mentions_unavailable_v11_enhanced_factors(self):
        status = build_status(
            symbol_count=10,
            model_name="RandomForest",
            used_sample_data=False,
            data_warning="",
            enhancement_warnings=["资金面因子不可用", "政策新闻情绪不可用"],
            model_status={"feature_availability_rate": 0.62, "train_sample_count": 100, "positive_label_rate": 0.43},
        )

        text = getattr(status, "children", "")
        self.assertIn("已更新 10 只标的", text)
        self.assertIn("部分增强因子不可用", text)
        self.assertIn("资金面因子不可用", text)
        self.assertIn("因子可用率 62.0%", text)
        self.assertIn("训练样本 100", text)
        self.assertIn("动态标签为量化甄别结果", text)
        self.assertEqual(status.className, "status-warning")

    def test_layout_exposes_model_status_cards(self):
        layout = resolved_layout()

        self.assertIsNotNone(find_component(layout, "model-status"))
        cards = dashboard_app.model_status_cards(
            {
                "training_mode": "RandomForest",
                "train_sample_count": 120,
                "positive_label_rate": 0.42,
                "feature_availability_rate": 0.76,
                "validation_method": "滚动样本外验证",
                "dynamic_thresholds": {
                    "strong_threshold": 78.4,
                    "observe_threshold": 52.6,
                    "method": "历史分位动态阈值",
                },
            }
        )
        text = component_text(cards)

        self.assertIn("模型状态", text)
        self.assertIn("样本数", text)
        self.assertIn("正样本比例", text)
        self.assertIn("因子可用率", text)
        self.assertIn("强推荐阈值", text)
        self.assertIn("观察阈值", text)
        self.assertIn("历史分位口径", text)

    def test_count_available_symbols_uses_unique_symbols_in_feature_frame(self):
        frame = pd.DataFrame({"symbol": ["600519", "600519", "000858"]})

        self.assertEqual(count_available_symbols(frame), 2)
        self.assertEqual(count_available_symbols(pd.DataFrame()), 0)

    def test_symbol_pool_persistence_round_trips_normalized_codes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "observation_pool.json"

            save_symbol_pool(["600519", "997", "600519"], path=path)

            self.assertEqual(load_symbol_pool(path=path), ["600519", "000997"])

    def test_layout_uses_last_saved_symbol_pool_value(self):
        layout = build_layout(saved_symbols=["600519", "000997"])

        pool = find_component(layout, "symbol-pool")

        self.assertIsNotNone(pool)
        self.assertEqual(pool.value, "600519,000997")

    def test_detect_new_symbols_compares_current_pool_to_saved_pool(self):
        new_symbols = detect_new_symbols(["000001", "600519", "000997"], ["000001", "600519"])

        self.assertEqual(new_symbols, ["000997"])

    def test_status_mentions_new_symbols_when_pool_expands(self):
        status = build_status(
            symbol_count=3,
            model_name="RandomForest",
            used_sample_data=False,
            data_warning="",
            enhancement_warnings=[],
            new_symbols=["000997"],
        )

        self.assertIn("新增代码已加入拉取：000997", getattr(status, "children", ""))

    def test_status_shows_data_source_chain_and_deduplicates_factor_warnings(self):
        status = build_status(
            symbol_count=10,
            model_name="RandomForest",
            used_sample_data=False,
            data_warning="",
            enhancement_warnings=["资金面因子不可用：File name too long", "资金面因子不可用"],
            source_status={
                "历史行情": "BaoStock",
                "资金面": "东财直连",
                "基本面/估值": "中性值",
                "政策新闻情绪": "AKShare",
            },
        )

        text = getattr(status, "children", "")
        self.assertIn("数据源：历史行情：BaoStock；资金面：东财直连；基本面/估值：中性值；政策新闻情绪：AKShare", text)
        self.assertEqual(text.count("资金面因子不可用"), 1)


if __name__ == "__main__":
    unittest.main()
