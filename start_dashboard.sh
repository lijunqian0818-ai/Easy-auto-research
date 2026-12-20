#!/bin/sh
# Open the research team dashboard (macOS / Linux). Windows: double-click 启动面板.bat
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then exec python3 tools/dashboard.py --open; fi
exec python tools/dashboard.py --open
