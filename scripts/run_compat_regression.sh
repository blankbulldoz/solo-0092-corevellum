#!/usr/bin/env bash
# Corevellum 归档兼容回归：本机可重复运行的一键入口。
#
# 用法：
#   bash scripts/run_compat_regression.sh                 # 自动起同一本机服务并跑全套
#   bash scripts/run_compat_regression.sh --mode external \
#       --base-url http://127.0.0.1:8092                 # 针对已启动的服务
#   bash scripts/run_compat_regression.sh --mode subprocess
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# 仅使用标准库；不依赖任何第三方包或网络。
exec python3 -m corevellum.regression "$@"
