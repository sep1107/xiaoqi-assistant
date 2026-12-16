#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS:/usr/bin:/bin:/usr/sbin:/sbin"
project="${1:-$HOME/Documents/Obsidian}"
if [[ ! -d "$project" ]]; then echo "找不到项目目录"; exit 1; fi
if [[ "$project" == "$HOME/Documents/Obsidian" && ! -s "$project/AGENTS.md" ]]; then
    echo "未找到 Obsidian 工作规则，已停止。"
    exit 1
fi
echo "小柒助手 · $(basename "$project")"
exec .venv/bin/python -uB mac/bridge.py "$project"
