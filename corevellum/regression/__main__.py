"""``python3 -m corevellum.regression`` 入口。"""

from __future__ import annotations

import argparse
import sys
import time

from .runner import BUDGET_SECONDS, run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m corevellum.regression",
        description="Corevellum 两代扫描卷归档兼容回归（全字节前缀 + 整卷对照 + 交替恢复）")
    parser.add_argument("--mode", choices=("inprocess", "subprocess", "external"),
                        default="inprocess",
                        help="服务启动方式：inprocess=进程内真实 HTTP 服务线程（默认，"
                             "与 rehearse 同模式）；subprocess=启动 corevellum.server 子进程；"
                             "external=连接 --base-url 已运行的服务")
    parser.add_argument("--base-url", default=None,
                        help="external 模式下的服务地址，如 http://127.0.0.1:8092")
    parser.add_argument("--port", type=int, default=None,
                        help="inprocess/subprocess 模式绑定端口（默认随机回环端口）")
    parser.add_argument("--report-dir", default=None,
                        help="报告与台账目录（默认 项目根/regression-out）")
    parser.add_argument("--budget-seconds", type=float, default=BUDGET_SECONDS,
                        help="服务就绪后整套检查的时间预算（默认 10 秒）")
    args = parser.parse_args(argv)

    if args.mode == "external" and not args.base_url:
        parser.error("--mode external 需要 --base-url")

    started = time.perf_counter()
    try:
        code = run(mode=args.mode, base_url=args.base_url, port=args.port,
                   report_dir=args.report_dir, budget_seconds=args.budget_seconds)
    except KeyboardInterrupt:
        print("\n回归被中断", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"回归套件自身异常: {exc!r}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 2
    print(f"[corevellum.regression] 进程耗时 {time.perf_counter() - started:.3f}s，"
          f"退出码 {code}", flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
