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


def reconcile_body(volume, receipt_document):
    return json.dumps({"volume": base64.b64encode(volume).decode("ascii"),
                       "receipt": receipt_document}).encode()


def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2, 3)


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
        assert set(menu) == {"historic", "sealed", "altered", "short", "transect", "transect-old"}
        return dict(compressed=a, plain=b, rejected=missing)
    if flow == "reconcile":
        old = client.api("example?name=historic")
        sealed = client.api("example?name=sealed")
        altered = client.api("example?name=altered")
        short = client.api("example?name=short")
        sealed_receipt = client.report("receipt", sealed)
        short_receipt = client.report("receipt", short)
        exact = client.report("reconcile", reconcile_body(sealed, sealed_receipt))
        equivalent = client.report("reconcile", reconcile_body(old, sealed_receipt))
        mismatch = client.report("reconcile", reconcile_body(altered, sealed_receipt))
        short_volume = client.report("reconcile", reconcile_body(short, sealed_receipt))
        short_receipt_result = client.report("reconcile", reconcile_body(sealed, short_receipt))
        missing = client.report("reconcile", reconcile_body(
            sealed, {key: value for key, value in sealed_receipt.items() if key != "readings_id"}))
        assert exact["status"] == "exact" and exact["delivery_confirmed"]
        assert equivalent["status"] == "equivalent" and equivalent["delivery_confirmed"]
        assert mismatch["status"] == "mismatch" and not mismatch["delivery_confirmed"]
        for item in (short_volume, short_receipt_result, missing):
            assert item["conclusive"] is False and item["delivery_confirmed"] is False
        assert short_volume["status"] == "volume_unverified"
        assert short_receipt_result["status"] == "receipt_unverified"
        assert missing["status"] == "receipt_identity_missing" and missing["missing"] == ["readings_id"]
        assert exact["volume"]["readings_id"] == equivalent["volume"]["readings_id"]
        assert exact["volume"]["volume_id"] != equivalent["volume"]["volume_id"]
        # Two generations of a long volume, five timing runs each, measured
        # from the start of the cross-check request to its conclusion.
        timings = {}
        for name in ("transect", "transect-old"):
            volume = client.api(f"example?name={name}")
            sender = client.report("receipt", volume)
            samples = []
            for _ in range(5):
                started = perf_counter()
                result = client.report("reconcile", reconcile_body(volume, sender))
                samples.append(round((perf_counter() - started) * 1000, 3))
                assert result["status"] == "exact" and result["delivery_confirmed"]
            timings[name] = {"runs": samples, "median_ms": median(samples)}
        assert all(item["median_ms"] <= 400 for item in timings.values())
        # Two receiving windows cross-checking concurrently, one normal and one
        # unconfirmable; each conclusion must bind its own uploaded pair.
        windows = [Client(client.port) for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:
            clean, bad = pool.map(
                lambda args: args[0].report("reconcile", args[1]),
                zip(windows, [reconcile_body(sealed, sealed_receipt),
                              reconcile_body(short, sealed_receipt)]))
        client.calls.extend(call for window in windows for call in window.calls)
        assert clean["status"] == "exact" and clean["volume"]["volume_id"] == sealed_receipt["volume_id"]
        assert bad["status"] == "volume_unverified" and bad["volume"]["volume_id"] != sealed_receipt["volume_id"]
        assert bad["facts"][0]["match"] is False
        return dict(exact=exact, equivalent=equivalent, mismatch=mismatch, short_volume=short_volume,
                    short_receipt=short_receipt_result, missing=missing, timings=timings,
                    concurrent=[clean, bad])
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


FLOWS = ("write", "audit", "window", "convert", "compare", "receipt", "reconcile", "coverage", "encode", "example", "desk")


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
