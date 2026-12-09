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
    if flow == "relay":
        return run_relay(client)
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


def run_relay(client):
    volume = client.api("example?name=transect-old")
    full = client.report("receipt", volume)
    total = len(volume)
    cuts = [index * total // 32 for index in range(33)]
    assert cuts[-1] == total

    session = "well-transect-32"
    started = perf_counter()
    last = None
    verified = []
    for index in range(32):
        begin, end = cuts[index], cuts[index + 1]
        last = client.report(f"relay/upload?session={session}&offset={begin}", volume[begin:end])
        assert last["offset"] == end and not last["duplicate"]
        verified.append(last["verified_rows"])
    assert last["complete"] and last["verified_rows"] == 96 and last["volume_id"] == full["volume_id"]
    # Only continuously verified records are ever published.
    assert verified == sorted(verified) and verified[-1] == 96

    # Five byte-identical retransmissions never advance the review twice.
    resends = [3, 11, 17, 24, 30]
    for index in resends:
        begin, end = cuts[index], cuts[index + 1]
        again = client.report(f"relay/upload?session={session}&offset={begin}", volume[begin:end])
        assert again["duplicate"] and again["offset"] == total and again["verified_rows"] == 96

    relay_receipt = client.report(f"relay/receipt?session={session}")
    assert relay_receipt == full
    converted = client.api(f"relay/convert?session={session}&version=2&encoding=compressed")
    one_shot = client.api("convert?version=2&encoding=compressed", volume)
    assert converted == one_shot
    duration = perf_counter() - started
    assert duration < 2.0, duration

    # A conflicting retransmit is rejected while the readable prefix and identity survive.
    clash_at = cuts[7]
    protected = client.report(f"relay/progress?session={session}")
    conflict = client.report(f"relay/upload?session={session}&offset={clash_at}",
                             bytes([volume[clash_at] ^ 0x01]) * 8, 422)
    assert conflict["error"]["code"] == "byte_conflict"
    assert client.report(f"relay/progress?session={session}") == protected

    # Gap offsets and sealed trailing appends are refused without mutating the session.
    gap = client.report(f"relay/upload?session={session}&offset={total + 9}", b"x", 422)
    assert gap["error"]["code"] == "relay_offset"
    trailing = client.report(f"relay/upload?session={session}&offset={total}", b"x", 422)
    assert trailing["error"]["code"] == "byte_conflict"
    missing = client.report("relay/progress?session=missing", expected=422)
    assert missing["error"]["code"] == "relay_session"
    assert client.report(f"relay/close?session={session}")["closed"]

    # Two volumes resume concurrently; a conflict in one never blocks the other.
    neighbor = "parallel-transect"
    other = bytearray(volume)
    first = client.report(f"relay/upload?session={neighbor}&offset=0", bytes(other[:cuts[1]]))
    assert first["offset"] == cuts[1]
    # Two volumes are in flight at the same time. The clashing volume keeps
    # failing on a conflicting retransmit while the healthy volume streams to
    # completion; per-session locks guarantee neither outcome touches the other.
    clash_session = "clash-transect"
    client.report(f"relay/upload?session={clash_session}&offset=0", bytes(volume[:4096]))
    clash = client.report(f"relay/upload?session={clash_session}&offset=4090",
                          bytes([volume[4090] ^ 0xFF]) * 6, 422)
    assert clash["error"]["code"] == "byte_conflict"

    def healthy(index):
        return client.report(f"relay/upload?session={neighbor}&offset={cuts[index]}",
                             bytes(other[cuts[index]:cuts[index + 1]]))

    def clashing(index):
        # Every conflicting retransmit is rejected; the held prefix never moves.
        problem = client.report(f"relay/upload?session={clash_session}&offset=4090",
                                bytes([volume[4090] ^ (index + 1)]) * 6, 422)
        return problem["error"]["code"]

    # A single-thread executor keeps the healthy volume's offsets globally
    # contiguous, while a second executor drives the clashing volume at the same
    # time. Different sessions, different locks, so one conflict cannot stall
    # the other review.
    ordered = ThreadPoolExecutor(1)
    noisy = ThreadPoolExecutor(1)
    healthy_future = ordered.submit(lambda: [healthy(index) for index in range(1, 32)])
    clash_future = noisy.submit(lambda: [clashing(index) for index in range(6)])
    healthy_results = healthy_future.result()
    clash_codes = clash_future.result()
    ordered.shutdown()
    noisy.shutdown()
    assert all(code == "byte_conflict" for code in clash_codes)
    assert healthy_results[-1]["complete"]
    assert healthy_results[-1]["volume_id"] == sha256(bytes(other)).hexdigest()
    clash_progress = client.report(f"relay/progress?session={clash_session}")
    assert clash_progress["offset"] == 4096 and not clash_progress["complete"]
    neighbor_receipt = client.report(f"relay/receipt?session={neighbor}")
    assert neighbor_receipt["volume_id"] == sha256(bytes(other)).hexdigest()
    assert client.report(f"relay/close?session={neighbor}")["closed"]
    assert client.report(f"relay/close?session={clash_session}")["closed"]
    return dict(segments=32, resends=len(resends), elapsed_seconds=round(duration, 3),
                receipt=relay_receipt, conflict=conflict["error"])


FLOWS = ("write", "audit", "window", "convert", "compare", "receipt", "coverage", "encode",
         "example", "desk", "relay")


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
