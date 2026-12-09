#!/usr/bin/env bash
# Corevellum 交接包接收方一键复核包装脚本。
# 用法： bash handover/verify_handover.sh [--base-url URL] [--no-auto-start] [--json]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/verify_handover.py" "$@"
