"""Run a bounded production workflow against an isolated HTTP server."""
import argparse
import base64
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from hashlib import sha256
from statistics import median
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
    if flow == "bins":
        # Canonical handoff scenario: [100, 176) with width 10 on the
        # current complete volume (sealed) versus the last-record truncation
        # (short). Tuples: start, stop, actual width, samples, gaps, unknown,
        # min, max, coverage label, coverage kinds.
        path10 = "bins?start=100&end=176&width=10"
        expected_full = [
            (100, 110, 10, 8, 2, 0, 1200, 1200, "mixed", ["observed", "gap"]),
            (110, 120, 10, 0, 10, 0, None, None, "gap", ["gap"]),
            (120, 130, 10, 0, 10, 0, None, None, "gap", ["gap"]),
            (130, 140, 10, 0, 10, 0, None, None, "gap", ["gap"]),
            (140, 150, 10, 0, 10, 0, None, None, "gap", ["gap"]),
            (150, 160, 10, 0, 10, 0, None, None, "gap", ["gap"]),
            (160, 170, 10, 10, 0, 0, 0, 65535, "observed", ["observed"]),
            (170, 176, 6, 6, 0, 0, 0, 65535, "observed", ["observed"]),
        ]
        expected_short = [
            (100, 110, 10, 8, 0, 2, 1200, 1200, "mixed", ["observed", "unknown"]),
            (110, 120, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (120, 130, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (130, 140, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (140, 150, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (150, 160, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (160, 170, 10, 0, 0, 10, None, None, "unknown", ["unknown"]),
            (170, 176, 6, 0, 0, 6, None, None, "unknown", ["unknown"]),
        ]

        def assert_table(report, expected, volume):
            assert report["type"] == "depth_bins" and report["schema"] == 1
            assert report["volume_id"] == sha256(volume).hexdigest()
            assert report["range"] == {"start": 100, "end": 176}
            assert report["width"] == 10 and report["alignment"] == "range_start"
            assert report["bin_count"] == len(expected) and report["partial_last"]
            boundaries = [(b["start"], b["stop"]) for b in report["bins"]]
            assert boundaries == [(row[0], row[1]) for row in expected]
            for bin_item, row in zip(report["bins"], expected):
                actual = (bin_item["start"], bin_item["stop"], bin_item["width"],
                          bin_item["sample_points"], bin_item["gap_points"],
                          bin_item["unknown_points"], bin_item["min"],
                          bin_item["max"], bin_item["coverage"],
                          bin_item["coverage_kinds"])
                assert actual == row, (actual, row)
                assert (bin_item["sample_points"] + bin_item["gap_points"]
                        + bin_item["unknown_points"]) == bin_item["width"]

        # Simultaneous exports of the two volumes use independent clients.
        peers = [Client(client.port), Client(client.port),
                 Client(client.port), Client(client.port)]
        jobs = [
            (peers[0], path10, normal),
            (peers[1], path10, short),
            (peers[2], path10 + "&format=csv", normal),
            (peers[3], path10 + "&format=csv", short),
        ]
        with ThreadPoolExecutor(4) as pool:
            futures = [pool.submit(peer.request, "/corevellum/api/" + path,
                                   body) for peer, path, body in jobs]
            full_json = json.loads(futures[0].result())
            short_json = json.loads(futures[1].result())
            full_csv_raw = futures[2].result()
            short_csv_raw = futures[3].result()
        client.calls.extend(call for peer in peers for call in peer.calls)

        assert_table(full_json, expected_full, normal)
        assert_table(short_json, expected_short, short)
        assert (full_json["sample_points"], full_json["gap_points"],
                full_json["unknown_points"]) == (24, 52, 0)
        assert (short_json["sample_points"], short_json["gap_points"],
                short_json["unknown_points"]) == (8, 0, 68)
        assert full_json["complete"] and full_json["issue"] is None
        assert not short_json["complete"]
        assert short_json["issue"]["code"] == "truncated"
        assert full_json["volume_id"] != short_json["volume_id"]
        # Actually read zero intensities survive in the full export and the
        # truncated export never publishes the damaged last record's values.
        assert full_json["bins"][6]["min"] == 0
        assert full_json["bins"][7]["min"] == 0 and full_json["bins"][7]["max"] == 65535
        assert all(b["min"] is None for b in short_json["bins"][1:])
        assert all(b["max"] is None for b in short_json["bins"][1:])

        def csv_rows(raw):
            return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))

        full_rows, short_rows = csv_rows(full_csv_raw), csv_rows(short_csv_raw)
        full_id = sha256(normal).hexdigest()
        short_id = sha256(short).hexdigest()
        assert len(full_rows) == len(short_rows) == 8
        assert all(row["volume_id"] == full_id for row in full_rows)
        assert all(row["volume_id"] == short_id for row in short_rows)
        assert sum(int(r["gap_points"]) for r in full_rows) == 52
        assert sum(int(r["unknown_points"]) for r in short_rows) == 68
        assert full_rows[6]["min"] == "0" and full_rows[6]["max"] == "65535"
        assert short_rows[6]["min"] == "" and short_rows[6]["max"] == ""
        assert short_rows[6]["unknown_points"] == "10"
        assert b"65535" in full_csv_raw and b"65535" not in short_csv_raw

        # Long transect: [17, 393708) at 32 depth points per bin, five full
        # HTTP round trips (submission to complete body) with median budget.
        transect = client.api("example?name=transect")
        path32 = "bins?start=17&end=393708&width=32"
        timings = []
        transect_report = None
        for _ in range(5):
            started = perf_counter()
            transect_report = client.report(path32, transect)
            timings.append(round((perf_counter() - started) * 1000, 3))
        median_ms = round(median(timings), 3)
        assert transect_report["bin_count"] == 12303
        assert transect_report["bins"][0]["start"] == 17
        assert transect_report["bins"][0]["stop"] == 49
        assert (transect_report["bins"][-1]["index"],
                transect_report["bins"][-1]["start"],
                transect_report["bins"][-1]["stop"],
                transect_report["bins"][-1]["width"]) == (12302, 393681, 393708, 27)
        assert (transect_report["sample_points"], transect_report["gap_points"],
                transect_report["unknown_points"]) == (393216, 475, 0)
        assert median_ms <= 500, timings
        via_example = client.report(
            "bins?name=transect&start=17&end=393708&width=32")
        assert via_example["bin_count"] == 12303
        assert via_example["volume_id"] == transect_report["volume_id"]

        bad_order = client.report("bins?start=176&end=100&width=10", normal, 422)
        missing_end = client.report("bins?start=100&width=10", normal, 422)
        bad_format = client.report(path10 + "&format=pdf", normal, 422)
        assert bad_order["error"]["code"] == "bin_range"
        assert missing_end["error"]["code"] == "bin_range"
        assert bad_format["error"]["code"] == "query"

        return {
            "scenario": {"path": path10, "full": full_json, "short": short_json},
            "export_isolation": {"full_volume_id": full_id,
                                 "short_volume_id": short_id,
                                 "csv_rows": [len(full_rows), len(short_rows)],
                                 "short_csv_has_extreme_65535": False},
            "transect": {"path": path32, "bin_count": 12303,
                         "sample_points": 393216, "gap_points": 475,
                         "unknown_points": 0,
                         "last_bin": transect_report["bins"][-1]},
            "request_ms": timings, "median_ms": median_ms,
            "rejected": [bad_order["error"], missing_end["error"],
                         bad_format["error"]],
        }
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


FLOWS = ("write", "audit", "window", "convert", "compare", "receipt", "coverage",
         "bins", "encode", "example", "desk")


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
