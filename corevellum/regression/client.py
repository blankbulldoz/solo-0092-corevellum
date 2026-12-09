"""极小的 stdlib HTTP 客户端：每次调用独立连接（与仓库 rehearse 同模式）。

loopback 上短连接实测约 0.3 ms/调用，足以让近 1200 次前缀请求在秒级完成；
无第三方依赖，也不持有任何服务端状态。
"""

from __future__ import annotations

import json as json_module
import threading
import time
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    def json(self) -> object:
        return json_module.loads(self.body.decode("utf-8"))

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())


class ClientError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url: str, timeout: float = 10.0, retries: int = 1):
        parts = urlsplit(base_url)
        if parts.hostname is None:
            raise ClientError(f"bad base url: {base_url!r}")
        self.host = parts.hostname
        self.port = parts.port or (443 if parts.scheme == "https" else 80)
        self.timeout = timeout
        self.retries = retries
        self.calls = 0
        self._calls_lock = threading.Lock()

    def request(self, method: str, path: str, body: bytes | None = None,
                content_type: str = "application/octet-stream") -> Response:
        headers: dict[str, str] = {}
        if body is not None:
            headers["Content-Type"] = content_type
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            connection = HTTPConnection(self.host, self.port, timeout=self.timeout)
            try:
                connection.request(method, path, body=body, headers=headers)
                upstream = connection.getresponse()
                payload = upstream.read()
                response_headers = {k.lower(): v for k, v in upstream.getheaders()}
                with self._calls_lock:
                    self.calls += 1
                return Response(upstream.status, response_headers, payload)
            except (OSError, HTTPException) as exc:  # 连接重置等瞬时问题
                last_error = exc
                if attempt < self.retries:
                    time.sleep(0.05 * (attempt + 1))
            finally:
                connection.close()
        raise ClientError(f"HTTP {method} {path} failed: {last_error!r}")

    def get(self, path: str) -> Response:
        return self.request("GET", path)

    def post_volume(self, path: str, data: bytes) -> Response:
        return self.request("POST", path, body=data,
                            content_type="application/octet-stream")

    def post_json(self, path: str, payload: dict) -> Response:
        return self.request("POST", path,
                            body=json_module.dumps(payload, ensure_ascii=False,
                                                    separators=(",", ":")).encode("utf-8"),
                            content_type="application/json; charset=utf-8")


def api_path(operation: str, query: str = "") -> str:
    return "/corevellum/api/" + operation + (f"?{query}" if query else "")
