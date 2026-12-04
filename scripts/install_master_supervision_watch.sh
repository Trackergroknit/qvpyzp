#!/bin/zsh
set -eu

ROOT="/Users/Admin/Documents/van_retail"
APP_SUPPORT="$HOME/Library/Application Support/van_retail"
LAUNCH_AGENT="$HOME/Library/LaunchAgents/com.vanretail.master-progress-watch.plist"
RUNNER="$APP_SUPPORT/master_supervision_heartbeat.sh"

mkdir -p "$APP_SUPPORT" "$HOME/Library/LaunchAgents"

cat > "$RUNNER" <<'RUNNER_EOF'
#!/bin/zsh
set -eu

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

ROOT="/Users/Admin/Documents/van_retail"
APP_SUPPORT="$HOME/Library/Application Support/van_retail"
LATEST="$APP_SUPPORT/master-supervision-latest.md"
AUDIT="$APP_SUPPORT/master-supervision-audit.md"
NOW="$(date '+%Y-%m-%d %H:%M:%S %Z')"
RUN_ID="$(date '+%Y%m%d%H%M%S')"

PROJECT_ACCESS="OK"
PROJECT_NOTE="项目目录可访问。"
if [[ ! -d "$ROOT" ]]; then
  PROJECT_ACCESS="FAILED"
  PROJECT_NOTE="无法访问项目目录：$ROOT"
elif [[ ! -r "$ROOT/docs/pm" ]]; then
  PROJECT_ACCESS="FAILED"
  PROJECT_NOTE="无法读取项目 PM 文档目录，可能需要给终端/launchd Full Disk Access。"
elif [[ ! -w "$ROOT/docs/pm" ]]; then
  PROJECT_ACCESS="READ_ONLY"
  PROJECT_NOTE="无法写入项目 PM 文档目录，后台心跳保存在 Application Support。"
fi

cat > "$LATEST" <<EOF
# Master 监督后台心跳

生成时间：$NOW

监督心跳 ID：$RUN_ID

项目路径：$ROOT

项目访问状态：$PROJECT_ACCESS

项目访问说明：$PROJECT_NOTE

## 用户确认口径

- 本文件每 2 分钟刷新一次。
- 若本文件时间戳超过 3 分钟未刷新，说明后台监督任务异常。
- 若项目访问状态不是 OK，说明后台任务无法直接写入项目 MD，需要在当前 Codex 会话内同步项目内监督文件。
- 真正向 Retail_PM 线程发送消息仍必须由活跃 Codex 会话执行，并登记到项目内 \`docs/pm/pm-followup-audit.md\`。

EOF

{
  echo ""
  echo "---"
  cat "$LATEST"
} >> "$AUDIT"
RUNNER_EOF

chmod +x "$RUNNER"
xattr -c "$RUNNER" 2>/dev/null || true

cat > "$LAUNCH_AGENT" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.vanretail.master-progress-watch</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/zsh</string>
    <string>$RUNNER</string>
  </array>
  <key>StartInterval</key>
  <integer>120</integer>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$APP_SUPPORT/master-progress-watch.out.log</string>
  <key>StandardErrorPath</key>
  <string>$APP_SUPPORT/master-progress-watch.err.log</string>
</dict>
</plist>
EOF

launchctl unload "$LAUNCH_AGENT" 2>/dev/null || true
launchctl load "$LAUNCH_AGENT"

echo "Installed com.vanretail.master-progress-watch"
echo "Heartbeat: $APP_SUPPORT/master-supervision-latest.md"
