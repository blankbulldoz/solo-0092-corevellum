"""Run a bounded production workflow against an isolated HTTP server."""
import argparse
import base64
import statistics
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
    if flow == "merge":
        # 题述两班次同芯卷：左深度 10 的 [1,2,3]、深度 15 的 [7,8]；
        # 右深度 11 的 [2,3,4]、深度 18 的 [9]。
        left_rows = [dict(depth=10, samples=[1, 2, 3]), dict(depth=15, samples=[7, 8])]
        right_rows = [dict(depth=11, samples=[2, 3, 4]), dict(depth=18, samples=[9])]
        left_bytes = client.api("write", incoming(left_rows))
        right_bytes = client.api("write", incoming(right_rows))
        body = compare_body(left_bytes, right_bytes)

        plan = client.report("merge-plan", body)
        assert plan["mergeable"] and plan["core"] == "QV-17"
        assert plan["points"] == 7 and plan["dedup_points"] == 2
        assert plan["overlaps"] == [{"start": 11, "stop": 13, "points": 2}]
        coverage_kinds = [(s["kind"], s["start"], s["stop"]) for s in plan["coverage"]["segments"]]
        assert ("gap", 14, 15) in coverage_kinds and ("gap", 17, 18) in coverage_kinds
        assert [r["depth"] for r in plan["rows"]] == [10, 15, 18]

        merged = client.api("merge", body)
        merged_audit = client.report("audit", merged)
        assert merged_audit["receipt"]["complete"] and merged_audit["receipt"]["verified_points"] == 7
        assert [r["start"] for r in merged_audit["rows"]] == [10, 15, 18]
        windows = [client.report(f"preview?row={i}&start=0&count={r['points']}", merged)
                   for i, r in enumerate(merged_audit["rows"])]
        assert [w["samples"] for w in windows] == [[1, 2, 3, 4], [7, 8], [9]]
        assert [w["start"] for w in windows] == [10, 15, 18]

        # 右卷第二个样点 3 -> 33：交叠深度 12 冲突，必须交待深度且无合卷附件。
        conflict_right = client.api("write", incoming(
            [dict(depth=11, samples=[2, 33, 4]), dict(depth=18, samples=[9])]))
        conflict_body = compare_body(left_bytes, conflict_right)
        conflict = client.report("merge", conflict_body, expected=422)
        assert conflict["error"]["code"] == "merge_conflict"
        details = conflict["error"]["details"]
        assert details["conflict_depths"] == [12]
        assert details["conflicts"] == [{"depth": 12, "left": 3, "right": 33}]
        conflict_plan = client.report("merge-plan", conflict_body)
        assert not conflict_plan["mergeable"]
        assert [c["depth"] for c in conflict_plan["conflicts"]] == [12]

        # 换成未封卷的一侧（末条截断的 short 样卷）也必须停止交付。
        short = client.api("example?name=short")
        unsealed = client.report("merge", compare_body(left_bytes, short), expected=422)
        assert unsealed["error"]["code"] == "incomplete_volume"
        assert unsealed["error"]["details"]["side"] == "right"

        # 冲突请求与可合卷请求同时到达：正常一份仍拿到正确附件，且互不串扰。
        concurrent = []
        for _round in range(2):
            good_client = Client(client.port)
            bad_client = Client(client.port)
            with ThreadPoolExecutor(2) as pool:
                bad_future = pool.submit(bad_client.report, "merge", conflict_body, 422)
                good_future = pool.submit(good_client.api, "merge", body)
                bad_result = bad_future.result()
                good_bytes = good_future.result()
            concurrent.extend(good_client.calls + bad_client.calls)
            assert bad_result["error"]["details"]["conflict_depths"] == [12]
            assert good_bytes == merged
            good_check = client.report("audit", good_bytes)
            assert good_check["receipt"]["complete"] and good_check["receipt"]["verified_points"] == 7
        client.calls.extend(concurrent)

        # 同一台机器合并两代长测线（transect 当前压缩版 + transect-old 旧版原样），
        # 并复核成品；连续 5 次端到端（合卷 + 复核）耗时中位数不得超过 800 毫秒。
        transect = client.api("example?name=transect")
        transect_old = client.api("example?name=transect-old")
        line_body = compare_body(transect, transect_old)
        old_receipt = client.report("receipt", transect_old)
        new_receipt = client.report("receipt", transect)
        assert old_receipt["readings_id"] == new_receipt["readings_id"]
        timings = []
        merged_ids = []
        reproduced = True
        for _ in range(5):
            started = perf_counter()
            product = client.api("merge?version=2&encoding=compressed", line_body)
            merge_ms = (perf_counter() - started) * 1000
            product_receipt = client.report("receipt", product)
            total_ms = (perf_counter() - started) * 1000
            timings.append({"merge_ms": round(merge_ms, 3), "total_ms": round(total_ms, 3)})
            merged_ids.append(product_receipt["readings_id"])
            reproduced = reproduced and product == transect
        median_total = statistics.median(item["total_ms"] for item in timings)
        median_merge = statistics.median(item["merge_ms"] for item in timings)
        assert all(rid == old_receipt["readings_id"] for rid in merged_ids)
        assert reproduced, "两代长测线合卷成品应复算为同一规范测线"
        assert median_total <= 800, f"median total {median_total}ms > 800ms"
        return dict(plan=plan, merged_points=7, conflict=conflict["error"],
                    unsealed=unsealed["error"], concurrent_rounds=2,
                    transect_readings_id=old_receipt["readings_id"],
                    timings=timings, median_merge_ms=round(median_merge, 3),
                    median_total_ms=round(median_total, 3),
                    median_limit_ms=800, reproduced_transect_bytes=reproduced)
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


FLOWS = ("write", "audit", "window", "convert", "compare", "merge", "receipt",
         "coverage", "encode", "example", "desk")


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
