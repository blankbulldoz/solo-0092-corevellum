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


def compare_body(left, right, mode=None):
    payload = {"left": base64.b64encode(left).decode("ascii"),
               "right": base64.b64encode(right).decode("ascii")}
    if mode is not None:
        payload["mode"] = mode
    return json.dumps(payload).encode()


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
        legacy = client.report("compare", compare_body(old, normal, "row"))
        partial = client.report("compare", compare_body(normal, short, "row"))
        different_core = client.api("write", incoming([dict(depth=12, samples=[0])], core="QV-18"))
        error = client.report("compare", compare_body(old, different_core), 422)
        assert all(item["status"] == "same" for item in legacy["rows"])
        assert partial["rows"][-1]["status"] == "right_unconfirmed"
        assert error["error"]["code"] == "different_core"

        reframe = client.api("write", incoming([
            dict(depth=10, samples=[1, 2, 3, 4]), dict(depth=30, samples=[9])]))
        reframe_alt = client.api("write", incoming([
            dict(depth=10, samples=[1, 2]), dict(depth=12, samples=[3, 4]),
            dict(depth=30, samples=[9])]))
        reframed = client.report("compare", compare_body(reframe, reframe_alt, "depth"))
        assert reframed["mode"] == "depth" and reframed["complete_inputs"]
        assert [item["status"] for item in reframed["segments"]] == ["same", "same"]
        assert reframed["segments"][0] == {"start": 10, "stop": 14, "status": "same",
                                           "left_points": 4, "right_points": 4}

        altered = client.api("write", incoming([
            dict(depth=10, samples=[1, 2]), dict(depth=12, samples=[3, 5]),
            dict(depth=30, samples=[9])]))
        changed = client.report("compare", compare_body(reframe, altered, "depth"))
        assert [item["status"] for item in changed["segments"]] == ["same", "changed", "same"]
        assert changed["segments"][1] == {"start": 13, "stop": 14, "status": "changed",
                                         "left_points": 1, "right_points": 1,
                                         "first_change": 13, "last_change": 13,
                                         "changed_points": 1}
        boundaries = client.api("write", incoming([
            dict(depth=10, samples=[1, 2]), dict(depth=12, samples=[3]),
            dict(depth=13, samples=[9, 4]), dict(depth=30, samples=[9])]))
        bounds = client.report("compare", compare_body(reframe, boundaries, "depth"))
        assert [(item["start"], item["stop"], item["status"]) for item in bounds["segments"]] == \
            [(10, 13, "same"), (13, 14, "changed"), (14, 15, "right_only"), (30, 31, "same")]
        assert bounds["segments"][1]["first_change"] == bounds["segments"][1]["last_change"] == 13
        assert bounds["segments"][1]["changed_points"] == 1

        absent = client.report("compare", compare_body(normal, short, "depth"))
        assert not absent["complete_inputs"]
        assert [(item["start"], item["status"]) for item in absent["segments"]] == \
            [(12, "same"), (160, "right_unconfirmed")]
        assert absent["segments"][-1]["right_points"] == 0

        left_extra = client.api("write", incoming([dict(depth=10, samples=[1, 2]),
                                                   dict(depth=12, samples=[3, 4])]))
        right_shorter = client.api("write", incoming([dict(depth=10, samples=[1, 2])]))
        only = client.report("compare", compare_body(left_extra, right_shorter, "depth"))
        assert only["complete_inputs"]
        assert only["segments"][-1] == {"start": 12, "stop": 14, "status": "left_only",
                                        "left_points": 2, "right_points": 0}
        reverse = client.report("compare", compare_body(right_shorter, left_extra, "depth"))
        assert reverse["segments"][-1] == {"start": 12, "stop": 14, "status": "right_only",
                                          "left_points": 0, "right_points": 2}

        defaulted = client.report("compare", compare_body(reframe, altered))
        assert defaulted["mode"] == "depth"
        assert [item["status"] for item in defaulted["segments"]] == ["same", "changed", "same"]

        long_left = client.api("example?name=transect")
        long_right = client.api("example?name=transect-old")
        timings = [client.report("compare", compare_body(long_left, long_right, "depth"))["mode"]
                   for _ in range(5)]
        median = sorted(call["ms"] for call in client.calls[-5:])[2]
        assert median <= 500 and timings == ["depth"] * 5

        pair_clients = [Client(client.port) for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:
            long_report, short_report = pool.map(
                lambda args: args[0].report("compare", args[1]),
                zip(pair_clients, [compare_body(long_left, long_right, "depth"),
                                   compare_body(normal, short, "depth")]))
        client.calls.extend(call for item in pair_clients for call in item.calls)
        assert long_report["complete_inputs"] and len(long_report["segments"]) == 96
        assert all(item["status"] == "same" for item in long_report["segments"])
        assert long_report["left_id"] != long_report["right_id"]
        assert not short_report["complete_inputs"]
        assert short_report["segments"][-1]["status"] == "right_unconfirmed"
        return dict(same=reframed, changed=changed, partial=absent, only=only,
                    legacy=legacy, median_ms=median, rejected=error)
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


FLOWS = ("write", "audit", "window", "convert", "compare", "receipt", "coverage", "encode", "example", "desk")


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
