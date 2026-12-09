"""回归所用的“同一本机服务”生命周期。

三种模式：

- ``inprocess``（默认）：在本进程内用被测仓库的 ``corevellum.server.build_server``
  启动真实 ``ThreadingHTTPServer``（与 ``corevellum.rehearse`` 同一入口），
  所有流量走 loopback TCP；
- ``subprocess``：按 README 公布的启动命令
  ``python3 -m corevellum.server --port <port>`` 启动独立子进程；
- ``external``：连接调用方用 ``--base-url`` 指定的、已经启动的服务。

回归套件本身不直接调用任何领域函数；除启动服务器外，所有断言都经 HTTP。
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

from .client import ApiClient

PROJECT_ROOT = Path(__file__).resolve().parents[2]
READY_PATH = "/corevellum/api/examples"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_ready(client: ApiClient, deadline_seconds: float = 15.0) -> float:
    """轮询示例目录直到服务可响应；返回启动到就绪的秒数（调用方记起点）。"""
    started = time.perf_counter()
    last_error: Exception | None = None
    while time.perf_counter() - started < deadline_seconds:
        try:
            response = client.get(READY_PATH)
            if response.status == 200:
                return time.perf_counter() - started
        except Exception as exc:  # 服务尚未起来
            last_error = exc
        time.sleep(0.02)
    raise RuntimeError(f"local service not ready within {deadline_seconds}s: {last_error!r}")


@contextmanager
def managed_service(mode: str = "inprocess", base_url: str | None = None,
                    port: int | None = None, log_path: Path | None = None):
    """yield ``(base_url, cleanup_info)``；退出时释放服务资源。"""
    if mode == "external":
        if not base_url:
            raise ValueError("external mode requires --base-url")
        client = ApiClient(base_url)
        wait_ready(client)
        yield base_url, {"mode": "external", "process": None, "thread": None}
        return

    if mode == "inprocess":
        # 延迟导入：预言机与断言路径保持对 corevellum 的零导入，只有服务
        # 启动器复用仓库的真实服务器构建函数。
        from corevellum.server import build_server  # type: ignore

        chosen = port or free_port()
        server = build_server(chosen)
        thread = Thread(target=server.serve_forever,
                        kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        client = ApiClient(url)
        startup_ms = wait_ready(client) * 1000
        try:
            yield url, {"mode": "inprocess", "process": None, "thread": thread,
                        "startup_ms": startup_ms, "server": server}
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()
        return

    if mode == "subprocess":
        chosen = port or free_port()
        log_path = log_path or (PROJECT_ROOT / "regression-out" / "server.log")
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "wb")
        proc = subprocess.Popen(
            [sys.executable, "-m", "corevellum.server", "--port", str(chosen)],
            cwd=str(PROJECT_ROOT), stdout=log_file, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        url = f"http://127.0.0.1:{chosen}"
        client = ApiClient(url)
        try:
            startup_ms = wait_ready(client) * 1000
            yield url, {"mode": "subprocess", "process": proc, "thread": None,
                        "startup_ms": startup_ms, "log": str(log_path)}
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            log_file.close()
        return

    raise ValueError(f"unknown service mode {mode!r}")
