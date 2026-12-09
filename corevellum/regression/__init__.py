"""Corevellum 两代扫描卷归档兼容回归套件（本机可重复运行）。

入口：``python3 -m corevellum.regression`` 或
``bash scripts/run_compat_regression.sh``。

所有对被测工作台的判断都经过真实 HTTP 入口；期望值由
:mod:`corevellum.regression.oracle` 依据公开格式与已知扫描内容独立重算。
"""

__all__ = ["oracle", "client", "runner"]
