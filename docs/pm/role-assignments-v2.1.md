# V2.1 角色分工与派单表

## 派单总览

| 需求编号 | 需求标题 | 主责角色 | 协作角色 | 优先级 | 状态 |
|---|---|---|---|---|---|
| REQ-P0-001 | 基本面约束层 | Quant_Model_Engineer | Data / Risk / Frontend / QA | P0 | 待开发 |
| REQ-P1-002 | 股票风格分类 | Quant_Model_Engineer | Data / Frontend / QA | P1 | 待开发 |
| REQ-P1-003 | 推荐限制因素展示 | Quant_Frontend_Engineer | Model / Risk / QA | P1 | 待开发 |
| REQ-P2-004 | 真实交易约束回测 | Quant_Backtest_Engineer | Risk / Model / QA | P2 | 待开发 |
| REQ-P0-005 | 无授权数据源质量策略 | Quant_Data_Engineer | Frontend / QA | P0 | 开发中 |
| REQ-P0-006 | 模拟交易与推荐信号闭环评估 | Quant_Backtest_Engineer | Data / Model / Risk / Frontend / QA | P0 | Master待验收 |
| REQ-P1-008 | 全量行情同步加速与进度运维页 | Retail_PM | Data / Frontend / QA | P1 | 已验收 |

## Quant_Data_Engineer 派单

当前任务：

- 完成 `factor_field_status` 字段级数据状态。
- 增强基本面公开源字段：PE、PB、ROE、营收增长、净利润增长、扣非净利、经营现金流。
- 标记字段来源：真实公开源、缓存、历史推导、中性兜底。
- 输出缺失字段列表和兜底字段列表。
- 为模拟交易输出最新可用行情价、停牌状态、涨跌停状态、上市板块、ST / 退市风险和近 20 日平均成交额。
- 为 REQ-P1-008 输出全量行情同步运维状态：sync run、symbol 状态、失败原因、retry_count、progress_percent、fixture provider、dry-run / fixture 脚本证据。

交付物：

- 数据接口 schema。
- 字段来源映射表。
- 缓存有效期策略。
- 数据质量单元测试。
- REQ-P1-008 数据侧证据包：`get_market_sync_snapshot()` 接口清单、backfill / update 并发 retry / resume 证据、脚本输出。

## Quant_Model_Engineer 派单

当前任务：

- 设计 `fundamental_constraint_score`。
- 设计 `stock_style` 和 `style_reason`。
- 将基本面约束接入推荐标签动态阈值。
- 技术强但基本面弱时进行推荐降级。
- 输出模拟候选单信号来源，定义强推荐、观察、不推荐、风险升高和推荐指数下降对应的候选单规则。
- 设计模拟交易结果反向评估推荐模型的分组指标。

交付物：

- 因子口径说明。
- 降级规则说明。
- 模型字段输出。
- 样本外验证结果。

## Quant_Risk_Engineer 派单

当前任务：

- 定义强推荐准入门槛。
- 定义高估值、高波动、低流动性、现金流弱、数据缺失降级规则。
- 设计仓位建议与风险等级联动。
- 定义模拟交易默认风控：单股 10%、单行业 30%、现金低于 10% 提示、数据质量、停牌、涨跌停和流动性限制。
- 定义 ST / 退市风险、北交所、科创板、创业板和低成交额过滤规则。

交付物：

- 风控规则表。
- 风险降级测试样本。
- 推荐标签准入验收清单。

## Quant_Backtest_Engineer 派单

当前任务：

- 增加交易成本。
- 增加涨跌停、停牌、成交额过滤。
- 增加收益风险指标。
- 设计模拟账户、手动下单、信号候选单、撮合、费用、盈亏和历史净值持久化。
- 生成 5 日和 20 日模拟交易模型反评估指标。

交付物：

- 真实回测模块。
- 回测指标表。
- 极端行情回测测试。
- 模拟交易账户和撮合模块。
- 模拟交易持久化 schema。
- 模型反评估指标表。

## Quant_Frontend_Engineer 派单

当前任务：

- 推荐表格新增“限制因素”和“股票风格”。
- 模型状态区展示强推荐准入规则。
- 数据质量原因和限制因素需要可读、可扫描、不溢出。
- 新增“模拟交易”Tab。
- 推荐列表保留快捷下单按钮。
- 模拟交易页展示账户概览、持仓、候选单、委托、成交、盈亏曲线和模型反评估。
- 页面展示“模拟交易仅用于量化分析验证，不构成投资建议”。
- 为 REQ-P1-008 新增独立 `/market-sync` 进度运维页、导航入口、夜间模式一致的同步状态面板、失败列表、symbol 状态表、最近运行记录和数据说明。

交付物：

- 表格列调整。
- 状态卡调整。
- 页面空态和移动端检查。
- REQ-P1-008 页面证据：layout / route 测试、HTTP 访问、console 检查、桌面和移动端截图。

## Quant_QA_Engineer 派单

当前任务：

- 构造 000690 和 600345 风格样本。
- 构造技术强但基本面弱、高风险、数据缺失、全部低分样本。
- 回归验证强推荐不会被误触发。
- 构造手动买卖、信号候选单、用户确认成交、拒单和持久化恢复样本。
- 构造 ST、退市风险、北交所、科创板、创业板、低成交额、停牌、涨停不可买和跌停不可卖样本。
- 验证模拟交易 5 日和 20 日模型反评估指标。
- 复核 REQ-P1-008 全量行情同步加速与进度运维页证据包：全量 unittest、脚本 dry-run / fixture、`/market-sync` 页面 HTTP / console / 截图、失败不中断、待重试、进度百分比和历史运行记录。

交付物：

- 单元测试。
- 集成测试。
- 页面回归测试。
- 验收报告。
- REQ-P1-008 QA 复核报告，明确是否可从开发中推进到待验证。

## REQ-P1-008 专项派单记录

状态：已验收

派单时间：2026-07-03 15:26 CST

PM 主责：

- Retail_PM 负责需求卡、派单账本、证据包整合和状态推进判断。

Data 交付：

- `MarketDataStore.get_market_sync_snapshot(limit)`。
- sync run / symbol status schema 与查询。
- backfill / update 并发、retry、resume、失败不中断。
- 三类脚本 dry-run / fixture 输出。

Frontend 交付：

- `/market-sync` 独立路由和导航入口。
- 最新运行、进度、失败、重试、symbol 状态、最近运行记录展示。
- 黑夜模式、空态、数据说明、桌面 / 移动端可读。

QA 交付：

- 单测和全量回归结果。
- 脚本 dry-run / fixture 结果复核。
- `/market-sync` HTTP、console、截图和移动端横向滚动检查。
- PM 申请 Master 验收前的证据完整性判断。

PM 提交 Master 验收记录（2026-07-03 15:47 CST）：

- 需求卡、角色派单、实现证据、测试证据和页面证据已补齐。
- 全量测试：`.venv/bin/python -m unittest discover -s tests`，118 tests OK。
- 页面截图：`/tmp/van_retail_market_sync_desktop.png`、`/tmp/van_retail_market_sync_mobile.png`、`/tmp/van_retail_market_sync_data_note_mobile.png`。
- 浏览器自动化日志：`/tmp/van_retail_market_sync_browser_evidence.json`。
- 状态更新为 `Master待验收`；`已验收` 等待 Retail_Master 最终确认。

Master 退回复核修正记录（2026-07-03）：

- Data 修正：latest sync run 排序由秒级 `started_at DESC` 调整为 `finished_at DESC, started_at DESC, rowid DESC`，降低同秒 backfill / incremental 误判风险。
- QA 补测：新增同秒排序回归测试，验证 generate 不误判 `DATA_NOT_UPDATED`。
- QA 补测：fixture CLI 测试明确断言 Top1 为 `000001 平安银行`。
- 修正后目标测试：2 tests OK。
- 修正后全量回归：`.venv/bin/python -m unittest discover -s tests`，119 tests OK。
- 修正后脚本证据：`/tmp/van_retail_req_p1_008_fix.sqlite3` 串行 backfill / update / generate 通过，generate 返回 `READY / 000001 平安银行`。
- Retail_Master 再次复核通过，状态更新为 `已验收`。

Master 最终验收记录（2026-07-03）：

- PM 二次提交的两个退回项已复核通过。
- latest sync run 同秒排序专项测试通过，generate 不再误判 `DATA_NOT_UPDATED`。
- fixture CLI 证据已可复现，generate 返回 `READY / 000001 平安银行`。
- Master 本地复跑全量测试：`.venv/bin/python -m unittest discover -s tests`，119 tests OK。
- 页面证据、截图和浏览器日志保留为 REQ-P1-008 验收证据包。
- Master 结论：REQ-P1-008 验收通过，状态为 `已验收`。


---

[📡 free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
