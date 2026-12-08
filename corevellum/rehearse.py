"""Run a bounded production workflow against an isolated HTTP server."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from hashlib import sha256
from threading import Thread
from time import perf_counter

from .server import build_server


@contextmanager
def desk():
    with build_server(0) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


class Client:
    def __init__(self, port):
        self.port = port
        self.calls = []

    def request(self, path, data=None, expected=200):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        started = perf_counter()
        try:
            connection.request("GET" if data is None else "POST", path, body=data)
            reply = connection.getresponse()
            content = reply.read()
            elapsed = round((perf_counter() - started) * 1000, 3)
            self.calls.append({"path": path, "status": reply.status, "bytes": len(content), "ms": elapsed})
            if reply.status != expected:
                raise RuntimeError(f"{path} returned {reply.status}: {content[:200]!r}")
            return content
        finally:
            connection.close()

    def api(self, path, data=None, expected=200):
        return self.request("/corevellum/api/" + path, data, expected)

    def report(self, path, data=None, expected=200):
        return json.loads(self.api(path, data, expected))


def compare_body(left, right):
    return json.dumps({"left": base64.b64encode(left).decode("ascii"),
                       "right": base64.b64encode(right).decode("ascii")}).encode()


def incoming(rows, version=2, encoding="plain", core="QV-17"):
    return json.dumps(dict(core=core, rows=rows, version=version, encoding=encoding)).encode()


def run(client, flow):
    normal = client.api("example?name=sealed")
    short = client.api("example?name=short")
    if flow == "write":
        first = dict(depth=15, samples=[0, 8192, 65535])
        rows = [first, dict(depth=18, samples=[2, 1])]
        written = client.api("write", incoming(rows))
        report = client.report("audit", written)["receipt"]
        rejected = client.report("write", incoming([first, dict(depth=17, samples=[7])]), 422)
        assert report["complete"] and report["verified_points"] == 5
        assert rejected["error"]["code"] == "depth_order"
        return dict(report=report, rejected=rejected)
    if flow == "audit":
        result = client.report("audit", normal)["receipt"]
        damaged = client.report("audit", short)["receipt"]
        assert result["complete"] and result["verified_rows"] == 3
        assert not damaged["complete"] and damaged["verified_rows"] == 2
        assert damaged["issue"]["code"] == "truncated"
        return dict(full=result, short=damaged)
    if flow == "window":
        selected = client.report("preview?row=0&start=29&count=3", normal)
        rejected = client.report("preview?row=2&start=0&count=1", short, 422)
        assert selected["samples"] == [29, 30, 31] and selected["stop"] == 44
        assert rejected["error"]["code"] == "unverified_row"
        return dict(selected=selected, rejected=rejected)
    if flow == "convert":
        old = client.api("example?name=historic")
        output = client.api("convert?version=2&encoding=compressed", old)
        old_receipt = client.report("receipt", old)
        converted = client.report("receipt", output)
        error = client.report("convert", short, 422)
        assert old_receipt["readings_id"] == converted["readings_id"] and old != output
        assert converted["complete"] and error["error"]["code"] == "incomplete_volume"
        return dict(input=old_receipt, output=converted, rejected=error)
    if flow == "compare":
        old = client.api("example?name=historic")
        same = client.report("compare", compare_body(old, normal))
        partial = client.report("compare", compare_body(normal, short))
        different_core = client.api("write", incoming([dict(depth=12, samples=[0])], core="QV-18"))
        error = client.report("compare", compare_body(old, different_core), 422)
        assert all(item["status"] == "same" for item in same["rows"])
        assert partial["rows"][-1]["status"] == "right_unconfirmed"
        assert error["error"]["code"] == "different_core"
        return dict(same=same, partial=partial, rejected=error)
    if flow == "receipt":
        full = client.report("receipt", normal)
        partial = client.report("receipt", short)
        assert full["volume_id"] == sha256(normal).hexdigest() and full["complete"]
        assert partial["volume_id"] == sha256(short).hexdigest() and not partial["complete"]
        assert partial["readings_id"] != full["readings_id"]
        return dict(full=full, partial=partial)
    if flow == "coverage":
        baseline = client.report("audit", normal)["coverage"]
        shortened = client.report("audit", short)["coverage"]
        expected = [{"kind": "gap", "start": 0, "stop": 12}, {"kind": "observed", "start": 12, "stop": 108}]
        assert baseline["segments"][:2] == shortened["segments"] == expected
        assert baseline["segments"][2] == {"kind": "gap", "start": 108, "stop": 160}
        assert not baseline["beyond_unknown"] and shortened["beyond_unknown"]
        return dict(full=baseline, short=shortened)
    if flow == "encode":
        compressed = client.api("convert?version=2&encoding=compressed", normal)
        plain = client.api("convert?version=1&encoding=plain", normal)
        rejected = client.report("convert?version=1&encoding=compressed", normal, 422)
        assert len(compressed) < len(plain) and rejected["error"]["code"] == "encoding"
        return dict(compressed_bytes=len(compressed), plain_bytes=len(plain), rejected=rejected)
    if flow == "example":
        menu = client.report("examples")
        a, b = (client.report("receipt", client.api(f"example?name={key}")) for key in ("transect", "transect-old"))
        missing = client.report("example?name=unknown", expected=422)
        assert a["readings_id"] == b["readings_id"] and a["verified_points"] == 393216
        assert set(menu) == {"historic", "sealed", "short", "transect", "transect-old"}
        return dict(compressed=a, plain=b, rejected=missing)
    if flow == "slice":
        return run_slice(client)
    page = client.request("/")
    script = client.request("/corevellum/desk.js")
    assert '查验扫描卷'.encode() in page and b"loadExample" in script
    clients = [Client(client.port) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        clean, bad = pool.map(lambda args: args[0].report("audit", args[1])["receipt"],
                              zip(clients, [normal, b"not a volume"]))
    client.calls.extend(call for item in clients for call in item.calls)
    assert clean["complete"] and not bad["complete"] and bad["issue"]["code"] == "magic"
    return dict(full=clean, rejected=bad)


FLOWS = ("write", "audit", "window", "convert", "compare", "receipt", "coverage", "encode", "example",
         "slice", "desk")


def assert_points_match(client, source_bytes, carved_bytes, source_report, carved_report, start, stop):
    """逐点核对复测卷与原卷同深度样值，覆盖跨记录边界与截断行。"""
    source_rows = source_report["rows"]
    for row in carved_report["rows"]:
        assert start <= row["start"] and row["stop"] <= stop
        origin = next(item for item in source_rows
                      if item["start"] <= row["start"] and row["stop"] <= item["stop"])
        local_start = row["start"] - origin["start"]
        expected = client.report(
            f"preview?row={origin['number']}&start={local_start}&count={row['points']}",
            source_bytes)["samples"]
        actual = client.report(
            f"preview?row={row['number']}&start=0&count={row['points']}", carved_bytes)["samples"]
        assert actual == expected
    # 原卷中所有与区间相交的记录都必须在复测卷里出现（空档仍由绝对深度保留）
    touched = [row for row in source_rows if row["stop"] > start and row["start"] < stop]
    assert len(touched) == len(carved_report["rows"])


def run_slice(client):
    sealed = client.api("example?name=sealed")
    short = client.api("example?name=short")
    transect = client.api("example?name=transect")
    source_report = client.report("audit", sealed)

    # 整卷：两个区间都可交付；[40,48) 横跨记录 0、1，[104,164) 横跨记录 1、2 并保留空档
    first = client.api("slice?start=40&stop=48", sealed)
    second = client.api("slice?start=104&stop=164", sealed)
    first_audit = client.report("audit", first)
    second_audit = client.report("audit", second)
    assert first_audit["receipt"]["complete"] and second_audit["receipt"]["complete"]
    assert [r["start"] for r in first_audit["rows"]] == [40, 44]
    assert [r["stop"] for r in first_audit["rows"]] == [44, 48]
    assert [r["start"] for r in second_audit["rows"]] == [104, 160]
    assert [r["stop"] for r in second_audit["rows"]] == [108, 164]
    assert second_audit["coverage"]["segments"] == [
        {"kind": "gap", "start": 0, "stop": 104}, {"kind": "observed", "start": 104, "stop": 108},
        {"kind": "gap", "start": 108, "stop": 160}, {"kind": "observed", "start": 160, "stop": 164}]
    assert_points_match(client, sealed, first, source_report, first_audit, 40, 48)
    assert_points_match(client, sealed, second, source_report, second_audit, 104, 164)

    # 逐点值核对：原卷行 0 深度 40..43 的值为 28..31，行 1 深度 44..47 全为 1200
    first_points = [
        client.report(f"preview?row={row['number']}&start=0&count={row['points']}", first)["samples"]
        for row in first_audit["rows"]]
    assert first_points == [[28, 29, 30, 31], [1200, 1200, 1200, 1200]]
    # 复测卷可重新导入后与原卷同深度起点对照：整行保留的记录判 same，
    # 截断行判 changed 且点数收窄，区间外的原卷记录为 left_only
    cross = client.report("compare", compare_body(sealed, first))
    by_depth = {item["depth"]: item for item in cross["rows"]}
    assert by_depth[12]["status"] == "left_only" and by_depth[160]["status"] == "left_only"
    assert by_depth[40]["status"] == "right_only" and by_depth[40]["right"][0] == 4
    assert by_depth[44]["status"] == "changed"
    assert by_depth[44]["left"][0] == 64 and by_depth[44]["right"][0] == 4
    assert cross["complete_inputs"] is True

    # 截断样卷：[40,48) 可交付且与整卷划出结果逐点一致
    short_first = client.api("slice?start=40&stop=48", short)
    short_first_audit = client.report("audit", short_first)
    assert short_first_audit["rows"] == first_audit["rows"]
    assert short_first == first

    # 截断样卷：[104,164) 触及未知深度（已知末界 108），阻断且不生成附件
    blocked = client.report("slice?start=104&stop=164", short, 422)
    assert blocked["error"]["code"] == "unknown_depth"
    assert blocked["error"]["detail"] == {"start": 104, "stop": 164, "known_through": 108}
    assert blocked["error"]["row"] is None

    # 非法区间：反向/零宽、完全落在已知空档（[108,160) 无样点）、坏参数
    bad_window = client.report("slice?start=48&stop=40", sealed, 422)
    empty = client.report("slice?start=108&stop=160", sealed, 422)
    bad_query = client.report("slice?start=x&stop=48", sealed, 422)
    assert bad_window["error"]["code"] == "window"
    assert empty["error"]["code"] == "window"
    assert bad_query["error"]["code"] == "query"

    # 长测线：全覆盖区间 [17,393708)，五次端到端（划出 + 复核）中位数不超过 500ms
    timings = []
    for _ in range(5):
        carved = client.api("slice?start=17&stop=393708", transect)
        check = client.report("audit", carved)["receipt"]
        assert check["complete"] and check["verified_rows"] == 96
        assert check["verified_points"] == 393216
        assert check["readings_id"] == client.report("receipt", transect)["readings_id"]
        timings.append(client.calls[-2]["ms"] + client.calls[-1]["ms"])
    median = sorted(timings)[2]
    assert median <= 500, timings

    # 两个窗口同时处理长测线与截断样卷，各自卷、区间与交付结论互不串扰
    windows = [Client(client.port) for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        long_job = pool.submit(lambda: windows[0].report(
            "audit", windows[0].api("slice?start=17&stop=393708", transect)))
        blocked_job = pool.submit(lambda: windows[1].report(
            "slice?start=104&stop=164", short, 422))
        long_result = long_job.result()
        blocked_result = blocked_job.result()
    assert long_result["receipt"]["complete"] and long_result["receipt"]["verified_rows"] == 96
    assert blocked_result["error"]["code"] == "unknown_depth"
    client.calls.extend(call for item in windows for call in item.calls)
    return dict(first=first_audit["receipt"], second=second_audit["coverage"],
                blocked=blocked_result, timings_ms=timings, median_ms=median)


def main():
    parser = argparse.ArgumentParser(description="从 HTTP 入口演练扫描卷工作流")
    parser.add_argument("workflow", choices=("all", *FLOWS))
    args = parser.parse_args()
    with desk() as port:
        for flow in FLOWS if args.workflow == "all" else (args.workflow,):
            client = Client(port)
            result = run(client, flow)
            print(json.dumps(dict(workflow=flow, calls=client.calls, outcome=result), ensure_ascii=False))


if __name__ == "__main__":
    main()
