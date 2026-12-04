# V2.1 PM 需求卡

## REQ-P0-001 基本面约束与推荐降级

需求标题：基本面约束层

提出人：Retail_PM

业务背景：

真实股票推荐不能只看技术趋势。600345 这类股票技术强、题材强，但估值高、扣非盈利弱、现金流承压，不能被系统误判为强推荐。

当前问题：

- 推荐标签缺少基本面准入门槛。
- 技术面和题材趋势可能覆盖基本面弱点。
- 页面没有展示“为什么不能强推荐”的限制因素。

目标效果：

- 增加基本面约束层，对高估值、扣非弱、现金流差、ROE 低的股票进行降级。
- 输出限制因素，让用户看到推荐被压制的原因。

不做范围：

- 不生成自动买卖指令。
- 不承诺基本面评分能预测短期涨跌。
- 不强制依赖 iFinD 或 Tushare Pro 授权。

涉及模块：

- 数据层
- 模型层
- 风控层
- 页面层
- 测试层

负责人角色：

- `Quant_Model_Engineer`

协作角色：

- `Quant_Data_Engineer`
- `Quant_Risk_Engineer`
- `Quant_Frontend_Engineer`
- `Quant_QA_Engineer`

输入数据：

- PE、PB、ROE、营收增长、净利润增长。
- 扣非净利润增长、经营现金流净额、经营现金流 / 净利润。
- 资产负债率、股息率、行业估值分位。
- 数据质量状态。

输出字段：

- `fundamental_constraint_score`
- `valuation_risk_flag`
- `cashflow_quality_flag`
- `deducted_profit_quality_flag`
- `fundamental_limit_reason`
- `recommendation_limit_reasons`

模型或风控规则：

- PE 或 PB 明显高于行业分位，且扣非利润弱，降级。
- 经营现金流 / 净利润低于阈值，降级。
- ROE 低且营收利润增长弱，降级。
- 数据完整度不足时，不允许强推荐。

页面展示：

- 推荐表格新增“限制因素”列。
- 标签原因中显示基本面约束结果。

验收标准：

- 600345 类型样本不得直接进入强推荐。
- 000690 类型样本应展示低估值/股息/现金流等正向支撑。
- 数据缺失时必须显示“基本面数据不足”。

测试计划：

- 构造高技术分、高估值、低现金流样本，验证被降级。
- 构造低估值、高股息、现金流稳定样本，验证不被错误降级。
- 构造基本面字段缺失样本，验证显示数据质量原因。

风险与限制：

- 公开源基本面字段可能滞后。
- 部分字段需要从年报/季报摘要推导。

优先级：P0

计划迭代：Iteration 1

状态：Master待验收

Master复核记录（2026-06-24）：

- 已实现模拟交易 Tab、推荐列表快捷候选单、手动候选单、候选单确认/取消、账户/订单/成交/持仓/净值持久化。
- 已实现成交价使用候选单捕获的最新可用行情价，并计入佣金、印花税和滑点。
- 已实现默认股票范围过滤和风控拒单原因：ST / 退市风险、北交所、科创板、创业板、低成交额、停牌、涨跌停、数据完整度、单股/单行业/现金/持仓限制。
- 已实现 5 日和 20 日模型反评估指标基础表。
- 2026-06-24 回归测试：`.venv/bin/python -m unittest discover -s tests -p 'test_*.py'`，98 tests OK。
- 2026-06-24 页面验证：Chrome headless 访问 `http://127.0.0.1:8051/`，模拟交易 Tab 可切换，桌面/移动端关键内容可见；净值曲线、回撤图、手动下单、模型反评估分组维度和风险提示均可见；移动端根页面不横向滚动；截图见 `/tmp/van_retail-paper-trading-desktop.png`、`/tmp/van_retail-paper-trading-mobile.png`。
- 2026-06-24 UX / 页面体验变更：全局背景调整为黑夜模式；侧栏、面板、卡片、DataTable、表单控件、DatePicker、分页按钮、Plotly 图表统一深色主题。
- 2026-06-24 黑夜模式页面验证：Chrome headless 访问 `http://127.0.0.1:8051/`；body 背景 `rgb(9, 13, 16)`，侧栏 `rgb(17, 24, 32)`，面板 `rgb(21, 27, 34)`；白底元素扫描为空；模拟交易 Tab 可切换；移动端 `scrollX=0`；控制台无 error/warning；截图见 `/tmp/van_retail-night-desktop.png`、`/tmp/van_retail-night-mobile.png`。
- PM 归属判断：黑夜模式属于 REQ-P0-006 页面体验验收增强，纳入本需求证据包；不另立 P1 UX 优化卡。若后续用户要求主题切换、主题配置或无障碍对比度体系，再单独拆 P1 UX 优化卡。

## REQ-P1-002 股票风格分类

需求标题：股票风格分类与解释

提出人：Retail_PM

业务背景：

不同股票的市场逻辑不同。低估值高股息股、题材趋势股、周期修复股和基本面弱技术强股票不能用同一种推荐解释。

当前问题：

- 页面只有推荐标签，没有股票风格。
- 用户无法区分“价值支撑”和“题材趋势”。

目标效果：

- 为每只股票输出风格分类和风格原因。
- 推荐解释根据风格变化。

涉及模块：

- 数据层
- 模型层
- 页面层
- 测试层

负责人角色：

- `Quant_Model_Engineer`

协作角色：

- `Quant_Data_Engineer`
- `Quant_Frontend_Engineer`
- `Quant_QA_Engineer`

输出字段：

- `stock_style`
- `style_reason`

第一版分类：

- `低估值高股息`
- `题材趋势`
- `周期修复`
- `现金流稳健`
- `基本面弱技术强`
- `高估值高波动`
- `数据不足`

验收标准：

- 000690 可识别为低估值高股息或周期修复。
- 600345 可识别为题材趋势或基本面弱技术强。
- 页面展示风格和原因。

优先级：P1

计划迭代：Iteration 2

状态：待开发

## REQ-P1-008 全量行情同步加速与进度运维页

需求标题：全量行情同步加速与进度运维页

提出人：Retail_Master

承接人：Retail_PM

业务背景：

REQ-P1-007 每日推荐股票依赖本地 SQLite 全 A 行情库。首次近一年全量回填和每日增量更新需要可观测、可恢复、可审计，避免同步慢、失败不可见、页面无法判断数据是否已更新。

当前问题：

- 全量行情同步需要并发加速、失败不中断和 retry 证据。
- market data sync run、symbol 级状态、失败原因、待重试记录需要统一暴露给页面。
- Master 需要可验收的 `/market-sync` 进度运维页证据，而不是仅有脚本或后台日志。

目标效果：

- backfill / daily update 支持并发、retry、limit、resume 和 fixture 验证。
- SQLite 记录同步运行、symbol 级状态、失败原因、retry_count、progress_percent。
- 新增独立 `/market-sync` 页面，展示最新同步运行、进度、成功/失败/跳过/重试统计、失败列表、symbol 状态、最近运行记录和数据说明。
- 页面不与推荐看板、每日推荐页或模拟交易 Tab 混排。

不做范围：

- 不内置系统常驻调度器。
- 不连接券商、不执行实盘交易。
- 不用旧数据冒充当日数据已同步。
- 不把 HTTP 200 shell 返回视为页面验收完成。

涉及模块：

- 数据层
- 脚本层
- 页面层
- 测试层
- PM 证据包

负责人角色：

- `Retail_PM`

执行函数：

- `Quant_Data_Engineer`
- `Quant_Frontend_Engineer`
- `Quant_QA_Engineer`

输入数据：

- 本地 SQLite 行情库。
- 全 A 股票池与最近一年 OHLCV / 成交额 / 数据质量字段。
- backfill / update / generate 三类脚本参数。

输出字段：

- `market_data_sync_runs.status`
- `market_data_sync_runs.universe_count`
- `market_data_sync_runs.success_count`
- `market_data_sync_runs.failed_count`
- `market_data_sync_runs.skipped_count`
- `market_data_sync_runs.retry_count`
- `market_data_sync_runs.progress_percent`
- `market_data_sync_runs.failures_json`
- `market_data_symbol_sync_status.status`
- `market_data_symbol_sync_status.retry_count`
- `market_data_symbol_sync_status.error_reason`
- `market_data_symbol_sync_status.row_count`
- `market_data_symbol_sync_status.elapsed_seconds`

页面展示：

- 独立路由 `/market-sync`。
- 导航入口“行情同步运维”。
- 最新同步运行状态、进度条和百分比。
- 成功 / 失败 / 跳过 / 重试统计。
- 失败列表、symbol 同步状态和最近运行记录。
- 空态和数据说明。
- 黑夜模式一致，桌面和移动端均可读，移动端不横向滚动。

验收标准：

- Data 层能返回 `get_market_sync_snapshot()`，包含 latest_run、recent_runs、symbol_statuses、failures、progress_percent。
- backfill / update 支持并发、retry、失败不中断、resume 和 fixture 验证。
- 三类脚本 dry-run 或 fixture 输出可复制。
- `/market-sync` 可直达和从导航进入，且不展示推荐看板、每日推荐页、模拟交易 Tab 主体。
- 页面展示同步进度、失败/重试、历史运行记录和数据说明。
- 全量 unittest 通过。
- 浏览器验证 HTTP 200、console 无 error/warning、桌面和移动端截图可见。

测试计划：

- 单测覆盖 progress_percent、失败 retry、断点 resume skip、fixture provider。
- Layout 测试覆盖 `/market-sync` 独立路由、空态、fixture 渲染。
- 脚本证据覆盖 backfill、daily update、generate recommendation。
- 浏览器证据覆盖直达、导航点击、桌面截图、移动端截图、数据说明可见。

风险与限制：

- 公开源行情可能延迟、失败或字段不完整。
- fixture 证据只验证本地流程和页面展示，不等同于公网全量 backfill 性能验收。
- Dash 对未知路由也可能返回 shell，页面验收必须以真实 DOM 内容和截图为准。

优先级：P1

计划迭代：Iteration 8

状态：已验收

PM 状态记录（2026-07-03 15:26 CST）：

- 已派单给 Data / Frontend / QA。
- Data 已回报同步状态接口、`progress_percent`、fixture provider、脚本 fixture / dry-run 证据。
- Frontend 已回报 `/market-sync` 独立页面、导航入口、layout 测试和浏览器截图证据。
- QA 仍需对最新 118 tests 与页面浏览器证据做最终整包复核。
- 当前不得提交 Master 最终验收。

PM 状态记录（2026-07-03 15:47 CST）：

- QA 已复核全量测试、脚本 dry-run / fixture、HTTP、DOM、截图和专项测试，建议从开发中推进到待验证。
- PM 已补充浏览器自动化日志：`/tmp/van_retail_market_sync_browser_evidence.json`。
- 浏览器日志显示 `/market-sync` direct OK、nav click OK、console errors/warnings = 0、mobile `scrollX=0`、移动端 `scrollWidth=390` / `innerWidth=390`。
- PM 判断证据包已具备提交 Master 验收条件，状态更新为 `Master待验收`。
- 最终是否 `已验收` 只能由 Retail_Master 确认。

Master 退回复核修正记录（2026-07-03）：

- Master 发现 latest sync run 秒级排序不稳定风险：backfill / incremental 同秒完成时，generate 可能取到较早 run 并误判 `DATA_NOT_UPDATED`。
- 已修正 `MarketDataStore.latest_sync_run()` 和 `get_recent_sync_runs()` 排序为 `finished_at DESC, started_at DESC, rowid DESC`。
- 已新增专项测试 `test_generate_uses_incremental_run_when_backfill_and_update_share_timestamp`，覆盖 backfill / update 同秒完成时 generate 不误判 `DATA_NOT_UPDATED`。
- 已修正 fixture Top1 证据口径：CLI fixture 测试明确断言 generate 返回 `READY / 000001 平安银行`，避免 PM 证据与可复现结果不一致。
- 补测命令：`.venv/bin/python -m unittest tests.test_daily_recommendation.DailyRecommendationTest.test_cli_fixture_outputs_sync_and_recommendation_without_real_provider tests.test_daily_recommendation.DailyRecommendationTest.test_generate_uses_incremental_run_when_backfill_and_update_share_timestamp -v`，2 tests OK。
- 串行脚本复测：`/tmp/van_retail_req_p1_008_fix.sqlite3` 上 backfill / update / generate 通过，generate 返回 `READY / 000001 平安银行`。
- 全量回归：`.venv/bin/python -m unittest discover -s tests`，119 tests OK。
- Retail_Master 再次复核通过，状态更新为 `已验收`。

Master 最终验收记录（2026-07-03）：

- Retail_Master 已复核 PM 二次提交证据。
- 代码复核：`MarketDataStore.latest_sync_run()` 与 `get_recent_sync_runs()` 已使用 `finished_at DESC, started_at DESC, rowid DESC` 稳定排序。
- 专项测试复核：`.venv/bin/python -m unittest tests.test_daily_recommendation.DailyRecommendationTest.test_cli_fixture_outputs_sync_and_recommendation_without_real_provider tests.test_daily_recommendation.DailyRecommendationTest.test_generate_uses_incremental_run_when_backfill_and_update_share_timestamp -v`，2 tests OK。
- 全量回归复核：`.venv/bin/python -m unittest discover -s tests`，119 tests OK。
- 串行 fixture 脚本复核：backfill / update / generate 使用同一临时 DB 通过，generate 返回 `READY / 000001 平安银行`。
- 页面证据复核：`/tmp/van_retail_market_sync_browser_evidence.json` 显示 `/market-sync` direct/nav/mobile OK，console errors/warnings = 0，移动端无横向滚动。
- Master 结论：REQ-P1-008 验收通过，状态更新为 `已验收`。

## REQ-P1-003 推荐限制因素页面化

需求标题：推荐限制因素展示

提出人：Retail_PM

业务背景：

用户需要知道为什么股票只是观察、为什么不推荐、为什么不能强推荐。

当前问题：

- 当前页面有标签原因和数据质量原因，但缺少统一限制因素。

目标效果：

- 推荐表格新增“限制因素”。
- 状态区展示强推荐准入规则。

负责人角色：

- `Quant_Frontend_Engineer`

协作角色：

- `Quant_Model_Engineer`
- `Quant_Risk_Engineer`
- `Quant_QA_Engineer`

输出字段：

- `recommendation_limit_reasons`

验收标准：

- 高风险、高估值、现金流弱、数据缺失均可展示限制因素。
- 表格文字不溢出，不影响移动和桌面视图阅读。

优先级：P1

计划迭代：Iteration 3

状态：待开发

## REQ-P2-004 真实回测增强

需求标题：真实交易约束回测

提出人：Retail_PM

业务背景：

不含交易成本、涨跌停、停牌和流动性约束的回测容易高估策略效果。

当前问题：

- 当前回测偏简化。
- 推荐标签缺少真实成交约束验证。

目标效果：

- 回测加入手续费、印花税、滑点、停牌、涨跌停和成交额过滤。
- 输出完整收益风险指标。

负责人角色：

- `Quant_Backtest_Engineer`

协作角色：

- `Quant_Risk_Engineer`
- `Quant_Model_Engineer`
- `Quant_QA_Engineer`

输出指标：

- 年化收益、年化波动、夏普、最大回撤、Calmar。
- 胜率、盈亏比、换手率、超额收益。
- 无法成交次数。

验收标准：

- 涨停日不能买入。
- 跌停日不能卖出。
- 停牌日不能交易。
- 交易成本会降低净值。

优先级：P2

计划迭代：Iteration 4

状态：待开发

## REQ-P0-005 无授权数据源质量策略

需求标题：无正式授权接口阶段的数据质量策略

提出人：Retail_PM

业务背景：

当前没有正式或试用授权数据接口，系统必须依赖公开源、缓存、历史推导和中性兜底。PM 要求所有数据质量必须透明展示。

当前问题：

- 公开源字段不稳定。
- 财务、资金面、政策情绪存在缺失。
- 用户容易误解中性值为真实数据。

目标效果：

- 字段级标记真实公开源、缓存、历史推导、中性兜底。
- 页面展示缺失字段和兜底原因。

负责人角色：

- `Quant_Data_Engineer`

协作角色：

- `Quant_Frontend_Engineer`
- `Quant_QA_Engineer`

输出字段：

- `source_status`
- `factor_field_status`
- `missing_fields`
- `fallback_fields`
- `data_quality_reason`

验收标准：

- 真实来源的 0 值不直接判缺失。
- 中性兜底不计为真实完整数据。
- 缓存超过有效期不得按完整真实数据计入。

优先级：P0

计划迭代：持续执行

状态：开发中

## REQ-P0-006 模拟交易与推荐信号闭环评估

需求标题：模拟交易账户、信号候选单与模型反评估

提出人：Retail_Master

业务背景：

推荐看板需要从“只展示推荐结果”升级为“可验证推荐结果”。模拟交易用于纸面验证推荐信号、训练用户决策流程、记录组合表现，并将模拟交易结果反向用于评估推荐模型质量。该功能不连接券商、不执行实盘下单、不构成投资建议。

当前问题：

- 推荐信号缺少持仓、成交和后续表现闭环。
- 用户无法在页面内记录基于推荐信号的模拟决策。
- 模型评估主要依赖回测和样本外验证，缺少面向当前推荐流的持续纸面交易反馈。
- 推荐列表和组合风险之间缺少交易层验证。

目标效果：

- 新增“模拟交易”Tab，展示模拟账户、持仓、委托、成交、盈亏和模型反评估。
- 推荐列表保留快捷下单按钮，可生成模拟候选单。
- 支持手动模拟下单和推荐信号自动生成候选单。
- 候选单必须由用户确认后才进入模拟交易。
- 使用最新可用行情价成交，并计入手续费、印花税和滑点。
- 默认启用股票范围过滤和风控限制。
- 持久化保存模拟账户、订单、成交、持仓、费用、盈亏和历史净值。
- 将模拟交易结果反向用于推荐模型评估。

不做范围：

- 不连接券商账户。
- 不执行实盘下单。
- 不做未经用户确认的自动模拟成交。
- 不承诺模拟收益可复现到真实交易。
- 不将买入、卖出、仓位表达包装为投资建议。

涉及模块：

- 数据层
- 模型层
- 风控层
- 模拟交易层
- 页面层
- 测试层

负责人角色：

- `Quant_Backtest_Engineer`

协作角色：

- `Quant_Data_Engineer`
- `Quant_Model_Engineer`
- `Quant_Risk_Engineer`
- `Quant_Frontend_Engineer`
- `Quant_QA_Engineer`

输入数据：

- 推荐列表和推荐标签。
- 推荐指数、风险等级、股票风格、数据完整度、限制因素。
- 最新可用行情价、成交额、停牌状态、涨跌停状态。
- 行业分类、ST / 退市风险、上市板块。
- 持久化账户状态、持仓、订单和成交记录。

默认参数：

- 初始模拟资金：100 万。
- 日成交额过低阈值：近 20 日平均成交额低于 5000 万元。
- 单股最大仓位：10%。
- 单行业最大仓位：30%。
- 现金保留比例提醒：低于 10%。
- 滑点：0.05%。
- 佣金：0.03%。
- 印花税：卖出收取 0.05%。

股票范围过滤：

- 默认过滤 ST / 退市风险股票。
- 默认过滤北交所。
- 默认过滤科创板。
- 默认过滤创业板。
- 默认过滤日成交额过低股票。

候选单规则：

- 强推荐：生成买入候选单。
- 观察：生成观察候选，不默认买入。
- 不推荐：不生成买入候选。
- 推荐指数明显下降或风险等级升高：生成减仓或卖出候选单。

输出字段：

- `paper_account_id`
- `paper_cash`
- `paper_total_asset`
- `paper_position_value`
- `paper_available_cash`
- `paper_order_id`
- `paper_order_status`
- `paper_trade_id`
- `paper_trade_price`
- `paper_trade_quantity`
- `paper_trade_fee`
- `paper_position_pnl`
- `paper_total_return`
- `paper_max_drawdown`
- `paper_signal_source`
- `paper_reject_reason`
- `simulation_feedback_metrics`

页面展示：

- 新增“模拟交易”Tab。
- 推荐列表保留快捷下单按钮。
- 模拟交易页展示账户概览、持仓、候选单、委托、成交、盈亏曲线和模型反评估。
- 每笔模拟交易展示当时的推荐指数、推荐标签、风险等级、股票风格、数据完整度和限制因素。
- 页面必须展示“模拟交易仅用于量化分析验证，不构成投资建议”。

模型反评估：

- 统计强推荐候选单确认后的 5 日和 20 日模拟收益。
- 统计观察候选转强推荐后的收益表现。
- 统计候选单确认率、成交率、拒单原因分布。
- 统计模拟交易胜率、盈亏比、最大回撤和相对基准收益。
- 按推荐标签、股票风格、数据完整度和风险等级分组评估模拟表现。

验收标准：

- 手动模拟买入和卖出可正确更新现金、持仓、费用和盈亏。
- 信号候选单必须用户确认后才可成交。
- 成交价格使用最新可用行情价，并计入佣金、印花税和滑点。
- 默认过滤 ST / 退市风险、北交所、科创板、创业板和低成交额股票。
- 默认启用单股、单行业、现金、数据质量、停牌、涨跌停和流动性风控。
- 现金不足、持仓不足、数据缺失、停牌、涨跌停和过滤范围内股票必须拒单或给出明确原因。
- 模拟账户、订单、成交、持仓、费用、盈亏和历史净值可持久化保存并恢复。
- 模拟交易结果可生成 5 日和 20 日模型反评估指标。
- 页面入口、快捷下单按钮、候选单确认和风险提示在桌面端和移动端均可读、可操作。

测试计划：

- 构造手动买入、手动卖出、现金不足、持仓不足样本。
- 构造强推荐、观察、不推荐三类候选单样本。
- 构造 ST、退市风险、北交所、科创板、创业板和低成交额过滤样本。
- 构造停牌、涨停不可买、跌停不可卖样本。
- 构造单股超 10%、单行业超 30%、现金低于 10% 样本。
- 验证账户持久化恢复后资产、持仓、订单和盈亏一致。
- 验证 5 日和 20 日模型反评估指标可生成。

风险与限制：

- 最新可用行情价不等同于真实可成交价格。
- 公开源行情可能延迟或缺失。
- 模拟成交无法完全复现实盘冲击成本、排队成交和盘口深度。
- 模拟收益仅用于量化分析辅助和模型评估，不构成投资建议或收益承诺。

优先级：P0

计划迭代：Iteration 6

状态：待开发


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
