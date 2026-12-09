"""共享逐条读取契约的端到端核对（任务 r008 验收脚本）。

一条命令完成四组核对，全部通过时退出码为 0::

    python3 -m corevellum.contract_check

1. 三种样卷 —— 整卷 ``sealed``、末条记录未收齐的 ``short``
   （末条 CRC 被截去 2 字节）、以及只到最后一条完整记录为止的字节前缀
   （``short`` 已核实前缀尾部，即第二条记录结束处）——分别经：
   * 现有网页接口 /corevellum/api/audit|receipt|preview|convert；
   * 离线归档工具 ``python3 -m corevellum.archive verify|records|first``
     （真实子进程，PullCursor 按需读文件）；
   * 共享契约 :class:`corevellum.reader.RecordReader` 及其后的现有
     ``preview`` / ``exchange.convert``。
   核对已核实记录清单（编号/深度/点数/编码/字节坐标/样点摘要）、
   首处问题（code/offset/row）与最终可交付判断逐项对应。
2. 增量源场景：管道生产者只写入卷首加第一条帧的字节并扣住后续字节，
   归档契约的 ``first_record`` 仍能拿到第一条并结束，且不预取后续。
3. 同一服务在一次短读结束后紧接着处理完整卷（含长测线），选读与转码正常。
4. 服务启动后连续 7 次用现有网页接口复核长测线 transect，
   端到端中位数阈值 150 ms（本机基线约 3 ms）。
"""

import hashlib
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.client import HTTPConnection
from pathlib import Path

from .audit import Verdict, audit
from .errors import ArchiveError
from .examples import example
from .exchange import convert
from .preview import preview
from .reader import RecordReader
from .rehearse import Client, desk

REPO_ROOT = Path(__file__).resolve().parents[1]
MEDIAN_LIMIT_MS = 150.0
TRANSECT_RUNS = 7


class CheckBoard:
    def __init__(self):
        self.results = []

    def check(self, name, condition, detail=""):
        self.results.append({"name": name, "ok": bool(condition), "detail": str(detail)})
        mark = "PASS" if condition else "FAIL"
        print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        return bool(condition)

    def all_ok(self):
        return all(item["ok"] for item in self.results)


def prepare_artifacts(board):
    """生成三种核对样卷并落盘，返回 (目录, {名称: 字节})。"""
    sealed = example("sealed")
    short = example("short")
    short_verdict = audit(short)
    # 只到最后一条完整记录（short 中已核实的最后一条，即编号 1）的结尾。
    prefix_end = short_verdict.frames[-1].end
    prefix = short[:prefix_end]
    artifacts = {
        "full": sealed,
        "last_short": short,
        "complete_prefix": prefix,
    }
    directory = Path(tempfile.mkdtemp(prefix="corevellum-contract-"))
    names = {"full": "01-full.crvl", "last_short": "02-last-record-incomplete.crvl",
             "complete_prefix": "03-prefix-to-last-complete-record.crvl"}
    for key, data in artifacts.items():
        (directory / names[key]).write_bytes(data)
    board.check("artifacts-built", True,
                f"full={len(sealed)}B short={len(short)}B prefix={len(prefix)}B "
                f"prefix_end={prefix_end}")
    return directory, names, artifacts


def run_cli(*args):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + env.get("PYTHONPATH", "") if env.get("PYTHONPATH") else "")
    return subprocess.run(
        [sys.executable, "-m", "corevellum.archive", *args],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=60)


def parse_jsonl(text):
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def check_artifact_correspondence(board, client, directory, names, artifacts):
    """三种样卷 × 网页接口 × 离线 CLI × 共享契约/投影/转码。"""
    for key in ("full", "last_short", "complete_prefix"):
        data = artifacts[key]
        path = directory / names[key]
        label = key

        # ---- 现有网页接口参考面 ----
        http_audit = client.report("audit", data)
        http_receipt = http_audit["receipt"]
        http_rows = http_audit["rows"]
        http_receipt_only = client.report("receipt", data)
        board.check(f"{label}: http receipt 与 audit 内凭单一致",
                    http_receipt == http_receipt_only)

        http_previews = {}
        for row in http_rows:
            n, points = row["number"], row["points"]
            count = min(16, points)
            pv = client.report(f"preview?row={n}&start=0&count={count}", data)
            tail_start = points - 3
            pv_tail = client.report(f"preview?row={n}&start={tail_start}&count=3", data)
            http_previews[n] = (count, pv["samples"], tail_start, pv_tail["samples"])
        bad_row = len(http_rows)  # 第三条（编号 2）在截断样卷中未核实
        if key != "full":
            rejected = client.report(f"preview?row={bad_row}&start=0&count=1", data, expected=422)
            board.check(f"{label}: 未核实记录选读被网页拒绝",
                        rejected["error"]["code"] == "unverified_row", rejected["error"])

        http_convert_status = None
        http_convert_bytes = b""
        if http_receipt["complete"]:
            http_convert_bytes = client.api("convert?version=2&encoding=compressed", data)
            http_convert_status = 200
            conv_receipt = client.report("receipt", http_convert_bytes)
            board.check(f"{label}: 网页转码成功且读数身份不变",
                        conv_receipt["complete"]
                        and conv_receipt["readings_id"] == http_receipt["readings_id"],
                        f"{len(http_convert_bytes)} bytes")
        else:
            error = json.loads(client.api(
                "convert?version=2&encoding=compressed", data, expected=422))
            board.check(f"{label}: 未封卷网页转码返回 incomplete_volume",
                        error["error"]["code"] == "incomplete_volume", error["error"])

        # ---- 离线归档 CLI（真实子进程 + PullCursor 读文件）----
        proc = run_cli("verify", str(path))
        board.check(f"{label}: archive verify 退出 0", proc.returncode == 0,
                    proc.stderr.strip()[:200])
        cli_report = json.loads(proc.stdout)

        board.check(f"{label}: 离线/网页 complete 与交付判断对应",
                    cli_report["complete"] == http_receipt["complete"]
                    and cli_report["deliverable"] == http_receipt["complete"],
                    f"offline={cli_report['complete']} http={http_receipt['complete']}")
        board.check(f"{label}: 离线/网页 已核实记录数与样点数对应",
                    (cli_report["verified_rows"], cli_report["verified_points"])
                    == (http_receipt["verified_rows"], http_receipt["verified_points"]),
                    f"cli=({cli_report['verified_rows']},{cli_report['verified_points']}) "
                    f"http=({http_receipt['verified_rows']},{http_receipt['verified_points']})")
        board.check(f"{label}: 离线/网页 首处问题对应",
                    cli_report["issue"] == http_receipt["issue"],
                    f"cli={cli_report['issue']} http={http_receipt['issue']}")
        board.check(f"{label}: 离线/网页 卷首版本/岩芯/声明条数对应",
                    cli_report["header"] == {
                        "version": http_receipt["version"],
                        "core": http_receipt["core"],
                        "declared_rows": http_receipt["declared_rows"]})
        board.check(f"{label}: 离线流式 SHA-256 与网页 volume_id 对应",
                    cli_report["volume_id"] == http_receipt["volume_id"]
                    == hashlib.sha256(data).hexdigest())
        board.check(f"{label}: 离线/网页 readings_id 对应",
                    cli_report["readings_id"] == http_receipt["readings_id"])

        same_rows = len(cli_report["records"]) == len(http_rows)
        for cli_row, http_row in zip(cli_report["records"], http_rows):
            same_rows = same_rows and (
                cli_row["number"] == http_row["number"]
                and cli_row["depth"] == http_row["start"]
                and cli_row["stop"] == http_row["stop"]
                and cli_row["points"] == http_row["points"]
                and cli_row["encoding"] == http_row["encoding"]
                and cli_row["begin"] == http_row["offset"]
                and cli_row["end"] == http_row["end"]
                and cli_row["sample_id"] == http_row["sample_id"])
        board.check(f"{label}: 逐条记录坐标/编码/样点摘要完全对应", same_rows,
                    f"{len(cli_report['records'])} records")

        # JSONL 事件流（不带样点）：记录事件 + 封卷/问题尾事件
        proc_jsonl = run_cli("records", str(path), "--no-samples")
        board.check(f"{label}: archive records 退出 0", proc_jsonl.returncode == 0,
                    proc_jsonl.stderr.strip()[:200])
        events = parse_jsonl(proc_jsonl.stdout)
        record_events = [e for e in events if e["event"] == "record"]
        tail = events[-1] if events else {}
        jsonl_rows_match = all(
            all(e[k] == r[k] for k in ("number", "depth", "stop", "points",
                                       "encoding", "begin", "end", "sample_id"))
            for e, r in zip(record_events, cli_report["records"]))
        board.check(f"{label}: JSONL 记录事件与 verify 报告一致",
                    len(record_events) == len(cli_report["records"]) and jsonl_rows_match)
        if key == "full":
            board.check(f"{label}: JSONL 以 seal 事件封卷",
                        tail.get("event") == "seal" and tail.get("complete") is True
                        and tail.get("index_offset") == http_receipt["index_offset"], tail)
        else:
            board.check(f"{label}: JSONL 以 issue 事件报告首处问题",
                        tail.get("event") == "issue" and tail.get("issue") == http_receipt["issue"],
                        tail)

        # JSONL 携带规范样点时，与网页选读窗口逐值对应
        proc_samples = run_cli("records", str(path))
        sample_events = [e for e in parse_jsonl(proc_samples.stdout) if e["event"] == "record"]
        samples_match = True
        for event in sample_events:
            n = event["number"]
            count, first_samples, tail_start, tail_samples = http_previews[n]
            if event["samples"][:count] != first_samples:
                samples_match = False
            if event["samples"][tail_start:tail_start + 3] != tail_samples:
                samples_match = False
        board.check(f"{label}: 离线 JSONL 规范样点与网页选读逐值对应", samples_match)

        # ---- 共享契约对象直接接入现有复核/选读/转码函数 ----
        reader = RecordReader.for_bytes(data).run_all()
        offline_verdict = Verdict(
            reader.header, tuple(reader.frames), reader.issue, reader.index_offset,
            len(data), hashlib.sha256(data).hexdigest())
        fresh = audit(data)
        board.check(f"{label}: 共享契约结论与 audit() 一致",
                    offline_verdict.complete == fresh.complete
                    and (offline_verdict.issue.report() if offline_verdict.issue else None)
                    == (fresh.issue.report() if fresh.issue else None))
        preview_ok = True
        preview_detail = ""
        for frame in offline_verdict.frames:
            n = frame.number
            count, first_samples, tail_start, tail_samples = http_previews[n]
            # preview() 原生返回 tuple，HTTP/JSON 面为 list；按值比较。
            shared_first = list(preview(offline_verdict, n, 0, count)["samples"])
            shared_tail = list(preview(offline_verdict, n, tail_start, 3)["samples"])
            if shared_first != first_samples or shared_tail != tail_samples:
                preview_ok = False
                preview_detail = f"row{n} shared={shared_first[:8]} http={first_samples[:8]}"
                break
        board.check(f"{label}: 共享契约接入现有 preview 全部窗口一致", preview_ok,
                    preview_detail or f"{len(offline_verdict.frames)} rows")
        if key != "full":
            try:
                preview(offline_verdict, bad_row, 0, 1)
                board.check(f"{label}: 共享契约同样拒绝未核实记录选读", False)
            except ArchiveError as error:
                board.check(f"{label}: 共享契约同样拒绝未核实记录选读",
                            error.code == "unverified_row", error.report())
        if offline_verdict.complete:
            shared_converted = convert(offline_verdict, 2, "compressed")
            board.check(f"{label}: 共享契约接入现有 convert 与网页转码字节相同",
                        shared_converted == http_convert_bytes,
                        f"{len(shared_converted)} vs {len(http_convert_bytes)}")
        else:
            try:
                convert(offline_verdict, 2, "compressed")
                board.check(f"{label}: 共享契约转码同样被封卷判断拒绝", False)
            except ArchiveError as error:
                board.check(f"{label}: 共享契约转码同样被封卷判断拒绝",
                            error.code == "incomplete_volume", error.report())


def check_first_record_tool(board, directory, names):
    """CLI first 与 records --limit 1：只要第一条即结束。"""
    full_path = directory / names["full"]
    proc = run_cli("first", str(full_path))
    board.check("cli first 退出 0", proc.returncode == 0, proc.stderr.strip()[:200])
    first = json.loads(proc.stdout)
    board.check("cli first 返回第一条完整记录",
                first["number"] == 0 and first["depth"] == 12 and first["points"] == 32
                and first["begin"] == 13 and first["end"] == 81
                and first["samples"] == list(range(32)),
                f"depth={first.get('depth')} points={first.get('points')}")

    proc = run_cli("records", str(full_path), "--limit", "1")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    board.check("cli records --limit 1 仅输出一行且无封卷事件",
                proc.returncode == 0 and len(lines) == 1
                and json.loads(lines[0])["event"] == "record"
                and json.loads(lines[0])["number"] == 0)

    proc = run_cli("verify", str(directory / names["last_short"]), "--strict")
    board.check("cli verify --strict 对短读样卷退出码 2", proc.returncode == 2,
                f"rc={proc.returncode}")
    proc = run_cli("verify", str(full_path), "--strict")
    board.check("cli verify --strict 对整卷退出码 0", proc.returncode == 0,
                f"rc={proc.returncode}")


def check_incremental_source(board):
    """管道源只提供卷首+第一条帧，契约 first_record 必须立即成功且不等待后续。"""
    full = example("sealed")
    first_end = audit(full).frames[0].end
    prefix0 = full[:first_end]
    read_fd, write_fd = os.pipe()
    gate = threading.Event()
    producer_error = []

    def producer():
        try:
            with os.fdopen(write_fd, "wb") as stream:
                stream.write(prefix0)
                stream.flush()
                if not gate.wait(10):
                    producer_error.append("gate timeout")
        except OSError:
            pass

    thread = threading.Thread(target=producer, daemon=True)
    thread.start()
    detail = ""
    ok = False
    try:
        with os.fdopen(read_fd, "rb") as source:
            reader = RecordReader.for_source(source)
            started = time.perf_counter()
            frame = reader.first_record()
            elapsed_ms = (time.perf_counter() - started) * 1000
            ok = (frame.number == 0 and frame.row.depth == 12 and frame.row.count == 32
                  and list(frame.row.values(0, 32)) == list(range(32))
                  and frame.begin == 13 and frame.end == first_end
                  and not gate.is_set())
            detail = (f"first record delivered in {elapsed_ms:.2f} ms from "
                      f"{first_end}-byte prefix; later bytes withheld={not gate.is_set()}")
            reader.close()
    except Exception as error:  # noqa: BLE001 - 核对脚本需要记录任何偏差
        detail = f"{type(error).__name__}: {error}"
    finally:
        gate.set()
        thread.join(timeout=5)
    board.check("增量源未给齐后续字节时第一条可独立读取并结束", ok and not producer_error,
                detail + (f" producer={producer_error}" if producer_error else ""))

    # 确定性分块源：块序列只有第一条帧前缀，同样验证契约不要求整卷。
    class OnlyFirst:
        def __init__(self):
            self.served = 0

        def read(self, size):
            chunk = prefix0[self.served:self.served + size]
            self.served += len(chunk)
            return chunk

    source = OnlyFirst()
    frame = RecordReader.for_source(source).first_record()
    board.check("分块短读源上第一条读取成立且未越界取数",
                frame.number == 0 and source.served == first_end,
                f"served={source.served} expected={first_end}")


def check_short_then_full_service(board, client, artifacts):
    """同一服务：短读结束一次读取后，紧接着完整卷仍可选读和转码。"""
    short = artifacts["last_short"]
    full = artifacts["full"]
    transect = example("transect")

    short_audit = client.report("audit", short)
    board.check("隔离序列: 短读样卷先以 complete=false 结束",
                not short_audit["receipt"]["complete"]
                and short_audit["receipt"]["issue"]["code"] == "truncated")

    full_audit = client.report("audit", full)
    board.check("隔离序列: 同一服务随即处理整卷并通过",
                full_audit["receipt"]["complete"] and full_audit["receipt"]["verified_rows"] == 3)

    selected = client.report("preview?row=2&start=0&count=5", full)
    board.check("隔离序列: 整卷选读恢复", selected["samples"] == [0, 0, 18, 1200, 65535],
                selected["samples"])

    converted = client.api("convert?version=2&encoding=compressed", full)
    receipt = client.report("receipt", converted)
    board.check("隔离序列: 整卷转码恢复且读数身份一致",
                receipt["complete"]
                and receipt["readings_id"] == full_audit["receipt"]["readings_id"],
                f"{len(converted)} bytes")

    transect_audit = client.report("audit", transect)
    board.check("隔离序列: 同一服务接着处理长测线完整卷",
                transect_audit["receipt"]["complete"]
                and transect_audit["receipt"]["verified_rows"] == 96
                and transect_audit["receipt"]["verified_points"] == 393216)
    tail = client.report("preview?row=95&start=4093&count=3", transect)
    board.check("隔离序列: 长测线末条选读正确", tail["samples"] == [95, 95, 95],
                tail["samples"])
    old_plain = client.api("convert?version=1&encoding=plain", transect)
    old_receipt = client.report("receipt", old_plain)
    board.check("隔离序列: 长测线转码恢复且身份一致",
                old_receipt["complete"]
                and old_receipt["readings_id"] == transect_audit["receipt"]["readings_id"],
                f"{len(old_plain)} bytes")


def check_transect_latency(board, client):
    """连续 7 次现有网页接口复核长测线，端到端中位数 <= 150 ms。"""
    transect = client.api("example?name=transect")  # 与网页“加载长测线”同一入口
    board.check("性能: 长测线样卷经现有接口取得", len(transect) == 267411, f"{len(transect)} bytes")
    runs_ms = []
    for index in range(TRANSECT_RUNS):
        connection = HTTPConnection("127.0.0.1", client.port, timeout=15)
        started = time.perf_counter()
        try:
            connection.request("POST", "/corevellum/api/audit", body=transect,
                               headers={"Content-Type": "application/octet-stream"})
            response = connection.getresponse()
            body = response.read()
            elapsed_ms = (time.perf_counter() - started) * 1000
            status = response.status
        finally:
            connection.close()
        if status != 200:
            board.check(f"性能: 第 {index + 1} 次长测线复核", False, f"HTTP {status}")
            return
        report = json.loads(body)
        if not (report["receipt"]["complete"] and report["receipt"]["verified_rows"] == 96):
            board.check(f"性能: 第 {index + 1} 次长测线复核结论", False, report["receipt"])
            return
        runs_ms.append(elapsed_ms)
    median_ms = statistics.median(runs_ms)
    board.check(f"性能: 连续 {TRANSECT_RUNS} 次长测线复核端到端中位数 <= {MEDIAN_LIMIT_MS:g}ms",
                median_ms <= MEDIAN_LIMIT_MS,
                f"runs_ms={[round(value, 3) for value in runs_ms]} median={median_ms:.3f}")
    return {"runs_ms": runs_ms, "median_ms": median_ms}


def main():
    board = CheckBoard()
    directory, names, artifacts = prepare_artifacts(board)
    perf = None
    try:
        with desk() as port:
            client = Client(port)
            check_artifact_correspondence(board, client, directory, names, artifacts)
            check_first_record_tool(board, directory, names)
            check_incremental_source(board)
            check_short_then_full_service(board, client, artifacts)
            perf = check_transect_latency(board, client)
    finally:
        import shutil
        shutil.rmtree(directory, ignore_errors=True)

    summary = {
        "contract": "record-stream/1",
        "checks_total": len(board.results),
        "checks_passed": sum(1 for item in board.results if item["ok"]),
        "perf": perf,
        "all_ok": board.all_ok(),
        "failures": [item for item in board.results if not item["ok"]],
    }
    print("CONTRACT_CHECK_SUMMARY " + json.dumps(summary, ensure_ascii=False, sort_keys=True),
          flush=True)
    return 0 if board.all_ok() else 1


if __name__ == "__main__":
    raise SystemExit(main())
