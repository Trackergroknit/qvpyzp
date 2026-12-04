#!/bin/zsh
# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
set -eu

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

ROOT="/Users/Admin/Documents/van_retail"
REPORT_DIR="$ROOT/docs/pm"
LATEST="$REPORT_DIR/master-progress-latest.md"
LOG="$REPORT_DIR/master-progress-reports.md"
SUPERVISION="$REPORT_DIR/master-supervision-latest.md"
SUPERVISION_LOG="$REPORT_DIR/master-supervision-audit.md"
PM_AUDIT="$REPORT_DIR/pm-followup-audit.md"
STOP_FILE="$REPORT_DIR/master-progress-watch.stop"
ACCEPTANCE_FILE="$REPORT_DIR/iteration-acceptance-status.md"
NOW="$(date '+%Y-%m-%d %H:%M:%S %Z')"
RUN_ID="$(date '+%Y%m%d%H%M%S')"

cd "$ROOT"

mkdir -p "$REPORT_DIR"

if [[ -f "$STOP_FILE" ]]; then
  exit 0
fi

if [[ -f "$ACCEPTANCE_FILE" ]] && /usr/bin/grep -q '状态：已验收' "$ACCEPTANCE_FILE"; then
  exit 0
fi

REQ_P1_008_STATUS="$(rg -n 'REQ-P1-008|全量行情同步加速|market-sync|每日推荐.*同步' docs scripts src tests 2>/dev/null | head -n 20 || true)"
WORKTREE_STATUS="$(git status --short 2>/dev/null || true)"
PM_TODO="$(rg -n '待 PM|待验收|开发中|实现拆解中|证据包|待重试|REQ-P1-008' docs/pm 2>/dev/null | head -n 30 || true)"

if [[ -z "$REQ_P1_008_STATUS" ]]; then
  REQ_P1_008_STATUS="未在文档或代码中检索到 REQ-P1-008 正式登记。"
fi

if [[ -z "$WORKTREE_STATUS" ]]; then
  WORKTREE_STATUS="工作树无未提交变化。"
fi

if [[ -z "$PM_TODO" ]]; then
  PM_TODO="未检索到 PM 待办关键词。"
fi

LAST_PM_FOLLOWUP="尚未登记 PM 追问记录。"
if [[ -f "$PM_AUDIT" ]]; then
  LAST_PM_FOLLOWUP="$(tail -n 40 "$PM_AUDIT" | sed -n '/^## /,$p' | head -n 40 || true)"
  if [[ -z "$LAST_PM_FOLLOWUP" ]]; then
    LAST_PM_FOLLOWUP="PM 追问审计文件存在，但未读到最近记录。"
  fi
fi

cat > "$LATEST" <<EOF
# Master 进度汇报

生成时间：$NOW

## 当前迭代

- 当前重点：REQ-P1-008 全量行情同步加速与进度运维页。
- Master 职责：跟踪 PM 拆解、要求证据包、最终验收；不直接越权执行开发。
- 汇报频率：每 2 分钟由本地定时任务刷新本文件，并追加到历史汇报。
- 停止条件：需求迭代验收完成，或创建 \`docs/pm/master-progress-watch.stop\`。

## REQ-P1-008 检索快照

\`\`\`
$REQ_P1_008_STATUS
\`\`\`

## PM 待跟踪项

\`\`\`
$PM_TODO
\`\`\`

## 工作树状态

\`\`\`
$WORKTREE_STATUS
\`\`\`

## Master 下一步催办口径

- 要求 Retail_PM 正式登记 REQ-P1-008 需求卡、派单和状态。
- 要求 PM 给出完整可验收证据包：脚本参数、同步进度记录、断点续跑证明、失败重试记录、/market-sync 页面截图、单测和路由验证。
- 在 PM 证据包完成前，Master 不宣布验收完成。

EOF

cat > "$SUPERVISION" <<EOF
# Master 监督机制状态

生成时间：$NOW

监督心跳 ID：$RUN_ID

## 用户可确认项

| 检查项 | 当前状态 | 用户确认口径 |
|---|---|---|
| 本地 2 分钟心跳 | 已生成本文件 | 本文件生成时间距离当前时间不超过 3 分钟 |
| Master 进度汇报 | 已刷新 \`docs/pm/master-progress-latest.md\` | 汇报文件时间同步更新 |
| PM 追问审计 | 见下方最近记录 | 每次真实追问 PM 后必须登记 |
| PM 证据包闭环 | 未验收前视为未闭环 | 只有 PM 提供证据包且 Master 复核后才能改为已验收 |
| 停止条件 | 未检测到停止标记 | 出现 \`master-progress-watch.stop\` 或迭代状态已验收才停止 |

## 最近一次 PM 追问记录

\`\`\`
$LAST_PM_FOLLOWUP
\`\`\`

## 当前监督结论

- 监督任务已生成本轮心跳；用户可用本文件时间戳确认监控是否仍在运行。
- 若本文件超过 3 分钟未刷新，视为监督机制异常，Master 必须先修复监督机制，再继续推进需求。
- 若 PM 追问审计超过 2 分钟未新增，视为 PM 沟通监督不完整，Master 必须补发追问并登记。
- REQ-P1-008 未完成正式需求卡、派单和证据包前，不允许进入验收完成状态。

EOF

{
  echo ""
  echo "---"
  cat "$SUPERVISION"
} >> "$SUPERVISION_LOG"

{
  echo ""
  echo "---"
  cat "$LATEST"
} >> "$LOG"
