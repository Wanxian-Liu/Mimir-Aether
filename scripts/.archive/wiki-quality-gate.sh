#!/bin/bash
# RETIRED 2026-12-01 · 替代件=~/src/MimirAether/scripts/wiki_quality_report.py（判定真源 · 零 LLM）+ ~/.mimiraether/scripts/wiki_quality_gate_monitor.sh（壳）
#   归档原因=判定口径错（扫所有文件 / 不跳代码块与行内代码 / glob 判重），实测死链 42→3、重复页 0→7 组；会议卡 L524 立卡、wf-08 §G 处置。
# SUPERSEDED 2026-09-26（B2）：本脚本已不再被任何 cron job 引用。
#   替代者：repo scripts/wiki_quality_report.py（判定真源）+ home scripts/wiki_quality_gate_monitor.sh（壳）。
#   为什么退：它扫所有文件（不限 .md）、不跳代码块/行内代码、用 glob 判重。
#   实测口径差（真实 wiki · concepts+entities）：死链 42 条 -> 3 条（39 条口径错）；
#   重复页 0 组检出 -> 7 组真重复（旧 glob 只认含连字符的完全同名，7 组真重复全漏）。
#   保留本文件仅供回溯，勿再启用。
# Wiki Quality Gate — 每 12h 自动执行
# Replaces: old distillation script (kd compression)
# New role: wiki dedup + broken wikilinks + maturity promotion

WIKI_DIR="${HOME}/wiki"
LOG_FILE="$WIKI_DIR/log.md"
DATE_TAG=$(date '+%Y-%m-%d %H:%M:%S')
ISSUES=0

# 2026-09-19（B2 #3 · 刘哥批）：日志落点 /tmp -> ~/.mimiraether/logs。
# 为什么：/tmp 会被系统清理（实证：/tmp/wiki-quality-gate-last.log 不存在，8-19 起哑后
#   连证据都没留下）；且 /tmp 不进备份域 ⇒ 「跑了但判据不可寻」。
LOG_DIR="${HOME}/.mimiraether/logs"
mkdir -p "$LOG_DIR"
GATE_LOG="$LOG_DIR/wiki-quality-gate-last.log"

log() {
    echo "- $DATE_TAG — $1" >> "$LOG_FILE"
}

# 1. Check for duplicate pages (same name with different spacings)
DUPS=$(find "$WIKI_DIR/concepts" "$WIKI_DIR/entities" -name "*-*.md" 2>/dev/null | \
    sed 's/.*\///; s/\.md$//' | \
    sort | uniq -d)

if [ -n "$DUPS" ]; then
    echo "DUPLICATE_WARN|$DUPS" >> "$GATE_LOG"
    ISSUES=$((ISSUES+1))
    log "⚠ Duplicate page names detected: $DUPS"
fi

# 2. Check for broken wikilinks
BROKEN=$(grep -roP '\[\[([^\]]+)\]\]' "$WIKI_DIR/concepts" "$WIKI_DIR/entities" 2>/dev/null | \
    sed 's/.*\[\[//; s/\]\].*//' | \
    sort -u | \
    while read link; do
        # Normalise: remove anchors, strip dirs
        target=$(echo "$link" | sed 's|.*/||; s/#.*//')
        # Check if exists as file
        found=$(find "$WIKI_DIR" -name "${target}.md" 2>/dev/null | head -1)
        if [ -z "$found" ] && [ "$target" != "$link" ]; then
            # With anchor, check parent
            parent=$(find "$WIKI_DIR" -name "${target}.md" 2>/dev/null | head -1)
            if [ -z "$parent" ]; then
                echo "$link"
            fi
        elif [ -z "$found" ]; then
            echo "$link"
        fi
    done)

if [ -n "$BROKEN" ]; then
    echo "BROKEN_WIKILINKS|$BROKEN" >> "$GATE_LOG"
    ISSUES=$((ISSUES+1))
    log "⚠ Broken wikilinks: $(echo "$BROKEN" | wc -l) links"
fi

# 3. Scan for maturity promotion candidates in concept frontmatter
PROMOTABLE=$(grep -rl 'maturity: draft' "$WIKI_DIR/concepts" 2>/dev/null | head -5)
if [ -n "$PROMOTABLE" ]; then
    log "ℹ Draft pages ready for review: $(echo "$PROMOTABLE" | tr '\n' ' ')"
fi

# Summary
if [ $ISSUES -eq 0 ]; then
    log "✅ Wiki quality gate: clean (no issues)"
else
    log "❌ Wiki quality gate: $ISSUES issue(s) — see $GATE_LOG"
fi
