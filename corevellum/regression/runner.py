"""归档兼容回归编排：对同一个本机 HTTP 服务顺序执行全部检查。

阶段：

0. 样卷目录与四份完整卷获取，并用独立预言机字节重建做物理身份核对；
1. 两份完整小样卷（``historic`` 旧版 / ``sealed`` 当前版）的**每一个**
   严格字节前缀（k=0..N，共 593 个边界）逐个审计 + 转码门控比对，
   落盘 JSONL 台账；并专项验证“末条齐全、目录缺失”时选读成功但
   附件交付被拒；
2. 两代长整卷（``transect-old`` / ``transect``）已知样点与坐标选读、
   双向对照、读数身份一致、字节身份各自正确，以及换版转码逐字节
   复刻对应样卷、非法编码组合不发附件；
3. 同一服务上 6 轮“截断卷 ↔ 整卷”交替复核，随后对全部合法卷做恢复
   确认与 4 并发接纳验证。

任何断言不符或检查阶段超过预算秒数都以非零退出码结束。
"""

from __future__ import annotations

import base64
import json
import platform
import sys
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from . import oracle
from .client import ApiClient, Response, api_path
from .service import PROJECT_ROOT, managed_service

BUDGET_SECONDS = 10.0
SMALL_KEYS = ("historic", "sealed")
LONG_KEYS = ("transect-old", "transect")
ALL_FULL_KEYS = ("historic", "sealed", "transect-old", "transect")
PREFIX_CONVERT_PATH = api_path("convert", "version=2&encoding=compressed")
COMPARE_PATH = api_path("compare")
CONVERT_UPGRADE = {  # 旧代 -> 当前代（压缩）
    "historic": api_path("convert", "version=2&encoding=compressed"),
    "transect-old": api_path("convert", "version=2&encoding=compressed"),
}
CONVERT_DOWNGRADE = {  # 当前代 -> 旧代（原样）
    "sealed": api_path("convert", "version=1&encoding=plain"),
    "transect": api_path("convert", "version=1&encoding=plain"),
}
SIBLING = {"historic": "sealed", "sealed": "historic",
           "transect-old": "transect", "transect": "transect-old"}


class Report:
    def __init__(self) -> None:
        self.failures: list[dict[str, str]] = []
        self.phase_results: list[dict[str, Any]] = []
        self.assertions = 0

    def add_failure(self, phase: str, message: str, detail: Any = None) -> None:
        self.failures.append({"phase": phase, "message": message,
                              "detail": _safe_detail(detail)})
        print(f"  [FAIL] ({phase}) {message}"
              + (f" — {_short(detail)}" if detail is not None else ""), flush=True)

    def expect(self, condition: bool, phase: str, message: str, detail: Any = None) -> bool:
        self.assertions += 1
        if not condition:
            self.add_failure(phase, message, detail)
        return condition

    def phase(self, phase_id: str, title: str) -> "_Phase":
        return _Phase(self, phase_id, title)


def _short(detail: Any, limit: int = 300) -> str:
    text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False,
                                                             default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _safe_detail(detail: Any) -> Any:
    try:
        json.dumps(detail, ensure_ascii=False, default=str)
        return detail
    except (TypeError, ValueError):
        return repr(detail)


class _Phase:
    def __init__(self, report: Report, phase_id: str, title: str) -> None:
        self.report = report
        self.phase_id = phase_id
        self.title = title
        self.started = 0.0
        self.ms = 0.0
        self.ok = True
        self.failures_before = 0

    def __enter__(self) -> "_Phase":
        self.started = time.perf_counter()
        self.failures_before = len(self.report.failures)
        print(f"\n== 阶段 {self.phase_id}：{self.title} ==", flush=True)
        return self

    def fail(self, message: str, detail: Any = None) -> None:
        self.ok = False
        self.report.add_failure(self.phase_id, message, detail)

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.ms = (time.perf_counter() - self.started) * 1000
        if exc is not None and issubclass(exc_type, Exception):
            # 阶段隔离：记录异常后继续后续阶段，保证报告与台账完整落盘。
            self.ok = False
            self.report.add_failure(
                self.phase_id, f"阶段异常: {exc!r}",
                "".join(traceback.format_exception(exc_type, exc, tb))[-2000:])
            print(f"  [ERROR] 阶段异常 {exc!r}", flush=True)
        elif len(self.report.failures) > self.failures_before:
            self.ok = False
        self.report.phase_results.append(
            {"id": self.phase_id, "title": self.title, "ok": self.ok, "ms": round(self.ms, 1)})
        print(f"   阶段 {self.phase_id} 耗时 {self.ms:.0f} ms -> "
              f"{'PASS' if self.ok else 'FAIL'}", flush=True)
        return True  # 吞掉已记录的普通异常，维持阶段间隔离


# ---------------------------------------------------------------------------
# 审计响应与独立预言机的逐字段比对
# ---------------------------------------------------------------------------

def audit_mismatches(doc: dict[str, Any], exp: oracle.PrefixExpectation,
                     data: bytes) -> list[str]:
    rec = doc.get("receipt") or {}
    problems: list[str] = []

    def compare(actual: Any, expected: Any, label: str) -> None:
        if actual != expected:
            problems.append(f"{label}: 实际={actual!r} 期望={expected!r}")

    compare(rec.get("verified_rows"), exp.verified_rows, "receipt.verified_rows")
    compare(rec.get("verified_points"), exp.verified_points, "receipt.verified_points")
    compare(rec.get("complete"), exp.complete, "receipt.complete")
    compare(rec.get("index_offset"), exp.index_offset, "receipt.index_offset")
    compare(rec.get("byte_count"), exp.k, "receipt.byte_count")
    compare(rec.get("volume_id"), oracle.sha256_hex(data), "receipt.volume_id")
    compare(rec.get("version"), exp.version, "receipt.version")
    compare(rec.get("core"), exp.core, "receipt.core")
    compare(rec.get("declared_rows"), exp.declared_rows, "receipt.declared_rows")
    if rec.get("issue") is None:
        actual_issue: tuple[str, int | None, int | None] | None = None
    else:
        issue = rec["issue"]
        actual_issue = (issue.get("code"), issue.get("offset"), issue.get("row"))
    compare(actual_issue, exp.audit_issue_tuple(), "receipt.issue")

    actual_rows = doc.get("rows") or []
    if len(actual_rows) != len(exp.frames):
        problems.append(f"rows 数量 {len(actual_rows)} != 期望 {len(exp.frames)}")
    for actual_row, frame in zip(actual_rows, exp.frames):
        wanted = {
            "number": frame.number,
            "start": frame.depth,
            "stop": frame.depth + frame.count,
            "points": frame.count,
            "offset": frame.begin,
            "end": frame.end,
            "encoding": "plain" if frame.kind == oracle.PLAIN else "compressed",
            "sample_id": frame.sample_id,
        }
        for key, wanted_value in wanted.items():
            if actual_row.get(key) != wanted_value:
                problems.append(
                    f"rows[{frame.number}].{key}: 实际={actual_row.get(key)!r} "
                    f"期望={wanted_value!r}")

    wanted_coverage = oracle.prefix_coverage(exp)
    if doc.get("coverage") != wanted_coverage:
        problems.append(f"coverage 不一致: 实际={_short(doc.get('coverage'), 400)} "
                        f"期望={_short(wanted_coverage, 400)}")
    return problems


def audit_through_http(client: ApiClient, data: bytes) -> tuple[Response, dict[str, Any]]:
    response = client.post_volume(api_path("audit"), data)
    if response.status != 200:
        raise RuntimeError(f"audit 返回 {response.status}: {response.body[:200]!r}")
    return response, response.json()  # type: ignore[return-value]


def preview_through_http(client: ApiClient, data: bytes, row: int, start: int,
                         count: int) -> Response:
    path = api_path("preview", f"row={row}&start={start}&count={count}")
    return client.post_volume(path, data)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(*, mode: str = "inprocess", base_url: str | None = None,
        port: int | None = None, report_dir: str | Path | None = None,
        budget_seconds: float = BUDGET_SECONDS) -> int:
    report_dir = Path(report_dir) if report_dir else PROJECT_ROOT / "regression-out"
    report_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = report_dir / "prefix-ledger.jsonl"
    report_path = report_dir / "compat-regression-report.json"

    report = Report()
    wall_started = time.perf_counter()
    print("岩页 Corevellum · 两代扫描卷归档兼容回归", flush=True)
    print(f"Python {sys.version.split()[0]} | zlib {zlib.ZLIB_VERSION} | "
          f"{platform.platform()}", flush=True)

    expected = oracle.build_all_expected()
    layouts = {name: oracle.parse_layout(data) for name, data in expected.items()}
    expectation_manifest = oracle.manifest()

    exit_code = 0
    with managed_service(mode=mode, base_url=base_url, port=port,
                         log_path=report_dir / "server.log") as (url, info):
        client = ApiClient(url)
        startup_ms = info.get("startup_ms")
        print(f"同一本机服务: {url}（模式 {info['mode']}，就绪 "
              f"{startup_ms:.0f} ms）" if startup_ms else f"同一本机服务: {url}",
              flush=True)

        checks_started = time.perf_counter()
        fetched: dict[str, bytes] = {}
        ledger_handle = open(ledger_path, "w", encoding="utf-8")
        prefix_total = 0
        prefix_matched = 0
        try:
            # ---- 阶段 0：目录、样卷获取与独立字节重建 --------------------
            with report.phase("0", "样卷目录与物理字节身份") as phase:
                menu = client.get(api_path("examples"))
                if report.expect(menu.status == 200, phase.phase_id,
                                 "GET examples 返回 200", menu.status):
                    menu_names = set(menu.json())  # type: ignore[arg-type]
                    report.expect(
                        menu_names == set(oracle.known_volume_specs()) | {"short"},
                        phase.phase_id, "示例目录恰好包含五个公布样卷", sorted(menu_names))
                unknown = client.get(api_path("example", "name=definitely-not-a-volume"))
                report.expect(unknown.status == 422, phase.phase_id,
                              "未知样卷名返回 422", unknown.status)
                try:
                    unknown_code = unknown.json()["error"]["code"]  # type: ignore[index]
                    report.expect(unknown_code == "sample_name", phase.phase_id,
                                  "未知样卷诊断为 sample_name", unknown_code)
                except Exception as exc:  # noqa: BLE001
                    phase.fail("未知样卷响应缺少 error.code", repr(exc))

                for name in ALL_FULL_KEYS + ("short",):
                    response = client.get(api_path("example", f"name={name}"))
                    if not report.expect(response.status == 200, phase.phase_id,
                                         f"GET example?name={name} 返回 200",
                                         response.status):
                        continue
                    fetched[name] = response.body
                    if name in expected:
                        want = expected[name]
                        same = response.body == want
                        report.expect(
                            same, phase.phase_id,
                            f"{name} HTTP 字节与按公开格式/已知内容独立重建的卷逐字节一致",
                            {"http_sha256": oracle.sha256_hex(response.body),
                             "oracle_sha256": oracle.sha256_hex(want),
                             "http_bytes": len(response.body),
                             "oracle_bytes": len(want)})
                        print(f"   · {name:12s} {len(response.body):7d} B "
                              f"sha256={oracle.sha256_hex(response.body)[:24]} "
                              f"独立重建={'一致' if same else '不一致'}", flush=True)
                # short 的截断定义必须就是 sealed 末记录 CRC 前 2 字节
                if "short" in fetched and "sealed" in fetched:
                    sealed_layout = layouts["sealed"]
                    cut_len = sealed_layout.frames[-1].end - 2
                    report.expect(
                        fetched["short"] == fetched["sealed"][:cut_len]
                        and len(fetched["short"]) == cut_len,
                        phase.phase_id,
                        "short 样卷=sealed 末条记录尾 CRC 缺 2 字节（151 B）",
                        {"short_len": len(fetched["short"]), "cut_len": cut_len})

            # ---- 阶段 1：两份小样卷 100% 严格字节前缀扫描 --------------
            with report.phase("1", "两份小样卷全部严格字节前缀（范围 + 转码门控）") as phase:
                for key in SMALL_KEYS:
                    data = fetched.get(key)
                    if data is None:
                        phase.fail(f"缺少 {key} 字节，跳过前缀扫描")
                        continue
                    volume_prefix_total = len(data) + 1
                    mismatches = 0
                    for k in range(len(data) + 1):
                        prefix = data[:k]
                        prefix_total += 1
                        record: dict[str, Any] = {"volume": key, "k": k,
                                                  "prefix_bytes": k,
                                                  "prefix_sha256": oracle.sha256_hex(prefix)}
                        try:
                            audit_resp, doc = audit_through_http(client, prefix)
                            exp = oracle.simulate_prefix(prefix)
                            problems = audit_mismatches(doc, exp, prefix)
                            convert_resp = client.post_volume(PREFIX_CONVERT_PATH, prefix)
                            if exp.complete:
                                convert_ok = (
                                    convert_resp.status == 200
                                    and convert_resp.header("content-type") == "application/octet-stream"
                                    and convert_resp.body[:4] == oracle.MAGIC
                                    and "attachment" in (convert_resp.header("content-disposition") or "")
                                    and convert_resp.body == expected["sealed"])
                                convert_actual: Any = {
                                    "status": convert_resp.status,
                                    "attachment": convert_resp.header("content-disposition")}
                            else:
                                error_code = None
                                try:
                                    error_code = convert_resp.json()["error"]["code"]  # type: ignore[index]
                                except Exception:  # noqa: BLE001
                                    pass
                                convert_ok = (convert_resp.status == 422
                                              and error_code == "incomplete_volume"
                                              and convert_resp.header("content-disposition") is None)
                                convert_actual = {"status": convert_resp.status,
                                                  "error": error_code}
                            audit_ok = not problems
                            match = audit_ok and convert_ok
                            if match:
                                prefix_matched += 1
                            else:
                                mismatches += 1
                                if len(report.failures) < 40:
                                    report.add_failure(
                                        phase.phase_id,
                                        f"{key} 前缀 k={k} 与独立预言不符",
                                        {"audit_problems": problems[:6],
                                         "convert": convert_actual})
                            actual_issue = None
                            rec = doc.get("receipt") or {}
                            if rec.get("issue") is not None:
                                issue = rec["issue"]
                                actual_issue = [issue.get("code"), issue.get("offset"),
                                                issue.get("row")]
                            record.update({
                                "expected": {
                                    "verified_rows": exp.verified_rows,
                                    "complete": exp.complete,
                                    "index_offset": exp.index_offset,
                                    "issue": list(exp.audit_issue_tuple())
                                    if exp.audit_issue_tuple() else None,
                                    "convert": "accept->v2/compressed" if exp.complete
                                    else "reject:incomplete_volume"},
                                "actual": {
                                    "audit_status": audit_resp.status,
                                    "verified_rows": rec.get("verified_rows"),
                                    "complete": rec.get("complete"),
                                    "index_offset": rec.get("index_offset"),
                                    "issue": actual_issue,
                                    "convert": convert_actual},
                                "audit_match": audit_ok,
                                "convert_match": convert_ok,
                                "match": match})
                        except Exception as exc:  # noqa: BLE001
                            mismatches += 1
                            record.update({"match": False, "exception": repr(exc)})
                            report.add_failure(phase.phase_id,
                                               f"{key} 前缀 k={k} 检查异常", repr(exc))
                        ledger_handle.write(json.dumps(record, ensure_ascii=False,
                                                       separators=(",", ":")) + "\n")
                    ledger_handle.flush()
                    report.expect(mismatches == 0, phase.phase_id,
                                  f"{key} 的 {volume_prefix_total} 个字节边界全部符合预言",
                                  {"boundaries": volume_prefix_total, "mismatches": mismatches})
                    hist = oracle.prefix_outcome_histogram(expected[key])
                    print(f"   · {key}: {volume_prefix_total} 个前缀，不符 {mismatches}；"
                          f"裁决类别 {len(hist)} 种", flush=True)

                coverage_pct = 100.0 * prefix_matched / prefix_total if prefix_total else 0.0
                report.expect(prefix_total == 593, phase.phase_id,
                              "两份小样卷字节边界总数 = 401 + 192 = 593（100% 覆盖）",
                              {"prefix_total": prefix_total})
                report.expect(prefix_matched == prefix_total, phase.phase_id,
                              f"全部 {prefix_total} 个前缀的范围/诊断/转码判断逐项一致",
                              {"matched": prefix_matched, "coverage_percent": coverage_pct})
                print(f"   · 严格字节前缀覆盖 {prefix_matched}/{prefix_total} = "
                      f"{coverage_pct:.2f}%", flush=True)

                # ---- 专项：末条记录齐全但目录缺失 -------------------------
                for key in SMALL_KEYS:
                    layout = layouts[key]
                    cat_start = layout.index_offset
                    cut = fetched[key][:cat_start]  # 恰好三条记录完整、目录 0 字节
                    _, doc = audit_through_http(client, cut)
                    exp = oracle.simulate_prefix(cut)
                    problems = audit_mismatches(doc, exp, cut)
                    report.expect(not problems and doc["receipt"]["verified_rows"] == 3
                                  and doc["receipt"]["complete"] is False,
                                  phase.phase_id,
                                  f"{key} 在 k={cat_start}（末条齐全/目录缺失）"
                                  "审计发布全部 3 条但 complete=false",
                                  problems or doc["receipt"].get("issue"))
                    tail = preview_through_http(client, cut, 2, 47, 3)
                    tail_doc = tail.json()
                    report.expect(
                        tail.status == 200
                        and tail_doc.get("samples") == [18, 1200, 65535]
                        and tail_doc.get("start") == 207 and tail_doc.get("stop") == 210
                        and tail_doc.get("byte_span") == [layout.frames[2].begin,
                                                          layout.frames[2].end]
                        and tail_doc.get("volume_id") == oracle.sha256_hex(cut),
                        phase.phase_id,
                        f"{key} 目录缺失时末条记录尾部选读仍成功且坐标/字节跨度正确",
                        tail_doc if tail.status != 200 else
                        {k: tail_doc.get(k) for k in ("samples", "start", "stop", "byte_span")})
                    head = preview_through_http(client, cut, 2, 0, 3)
                    head_doc = head.json()
                    report.expect(head.status == 200
                                  and head_doc.get("samples") == [0, 0, 18]
                                  and head_doc.get("start") == 160
                                  and head_doc.get("stop") == 163,
                                  phase.phase_id,
                                  f"{key} 目录缺失时末条记录头部选读 [0,0,18]@160..163",
                                  head_doc)
                    beyond = preview_through_http(client, cut, 3, 0, 1)
                    beyond_doc = beyond.json()
                    report.expect(beyond.status == 422
                                  and beyond_doc["error"]["code"] == "unverified_row"
                                  and beyond_doc["error"]["row"] == 3,
                                  phase.phase_id,
                                  f"{key} 选读不存在的第 4 行返回 422 unverified_row",
                                  beyond_doc)
                    denied = client.post_volume(PREFIX_CONVERT_PATH, cut)
                    denied_doc = denied.json()
                    report.expect(denied.status == 422
                                  and denied_doc["error"]["code"] == "incomplete_volume"
                                  and denied.header("content-disposition") is None,
                                  phase.phase_id,
                                  f"{key} 目录缺失时转码附件必须被拒（422 incomplete_volume，"
                                  "无 Content-Disposition）",
                                  {"status": denied.status, "body": denied.body[:160].decode(
                                      "utf-8", "replace")})
                    receipt_resp = client.post_volume(api_path("receipt"), cut)
                    receipt_doc = receipt_resp.json()
                    report.expect(receipt_resp.status == 200
                                  and receipt_doc["complete"] is False
                                  and receipt_doc["verified_rows"] == 3,
                                  phase.phase_id,
                                  f"{key} 目录缺失凭单仍可出具但许可状态为不完整",
                                  receipt_doc)
                    print(f"   · 专项 {key}@k={cat_start}: 选读 OK（末行样点可达），"
                          "转码 422 无附件", flush=True)

                # ---- 各记录帧末边界的选读锚点（记录刚完整即可读） -------
                for key in SMALL_KEYS:
                    layout = layouts[key]
                    rows = oracle.known_volume_specs()[key]["rows"]
                    for frame in layout.frames:
                        cut = fetched[key][:frame.end]
                        count = min(4, frame.count)
                        resp = preview_through_http(client, cut, frame.number, 0, count)
                        doc = resp.json()
                        want_values = list(rows[frame.number][1][:count])
                        report.expect(
                            resp.status == 200 and doc.get("samples") == want_values
                            and doc.get("start") == frame.depth
                            and doc.get("stop") == frame.depth + count
                            and doc.get("byte_span") == [frame.begin, frame.end],
                            phase.phase_id,
                            f"{key} 帧 {frame.number} 末字节边界 k={frame.end} 选读锚点正确",
                            {"status": resp.status, "doc": _short(doc, 200)})

            # ---- 阶段 2：两代整卷已知样点/坐标、对照、身份、转码复刻 ----
            with report.phase("2", "旧版/当前整卷选读锚点、换版一致与字节身份") as phase:
                for name in LONG_KEYS:
                    resp, doc = audit_through_http(client, fetched[name])
                    rec = doc["receipt"]
                    want_manifest = expectation_manifest["volumes"][name]
                    report.expect(
                        rec["volume_id"] == want_manifest["sha256"]
                        == oracle.sha256_hex(fetched[name]),
                        phase.phase_id, f"{name} 物理字节身份 volume_id=SHA-256(整卷) 正确",
                        {"actual": rec["volume_id"], "expected": want_manifest["sha256"]})
                    report.expect(
                        rec["complete"] is True and rec["verified_rows"] == 96
                        and rec["verified_points"] == 393216
                        and rec["index_offset"] == want_manifest["index_offset"]
                        and rec["readings_id"] == want_manifest["readings_id"],
                        phase.phase_id,
                        f"{name} 整卷核验完整（96 行/393216 点）且 readings_id 独立复算一致",
                        {k: rec.get(k) for k in ("complete", "verified_rows",
                                                "verified_points", "index_offset",
                                                "readings_id")})
                    receipt_resp = client.post_volume(api_path("receipt"), fetched[name])
                    report.expect(receipt_resp.status == 200
                                  and "corevellum-receipt.json"
                                  in (receipt_resp.header("content-disposition") or ""),
                                  phase.phase_id, f"{name} 凭单可下载且绑定本卷",
                                  receipt_resp.header("content-disposition"))

                old_rid = expectation_manifest["volumes"]["transect-old"]["readings_id"]
                new_rid = expectation_manifest["volumes"]["transect"]["readings_id"]
                report.expect(old_rid == new_rid, phase.phase_id,
                              "旧版/当前长整卷的规范读数身份 readings_id 相同（换版内容一致）",
                              {"transect-old": old_rid, "transect": new_rid})

                # 已知样点与坐标：14 个锚点在各自完整卷上逐点核对
                for anchor in expectation_manifest["anchors"]:
                    volume = anchor["volume"]
                    if volume not in fetched:
                        continue
                    resp = preview_through_http(client, fetched[volume], anchor["row"],
                                                anchor["start"], anchor["count"])
                    doc = resp.json()
                    report.expect(
                        resp.status == 200
                        and doc.get("samples") == anchor["samples"]
                        and doc.get("start") == anchor["depth_start"]
                        and doc.get("stop") == anchor["depth_stop"]
                        and doc.get("byte_span") == anchor["byte_span"]
                        and doc.get("volume_id") == anchor["volume_sha256"],
                        phase.phase_id,
                        f"锚点 {volume} 行{anchor['row']}@{anchor['start']} "
                        f"({anchor['note']}) 样值/绝对坐标/字节跨度/身份全部正确",
                        {"status": resp.status,
                         "got": {k: doc.get(k) for k in ("samples", "start", "stop",
                                                         "byte_span")},
                         "want": {k: anchor[k] for k in ("samples", "depth_start",
                                                         "depth_stop", "byte_span")}})

                # 双向同深度对照：96 行全部 same，行摘要与独立解析一致
                for left_name, right_name in (("transect-old", "transect"),
                                              ("transect", "transect-old")):
                    body = json.dumps({
                        "left": base64.b64encode(fetched[left_name]).decode("ascii"),
                        "right": base64.b64encode(fetched[right_name]).decode("ascii"),
                    }).encode("utf-8")
                    resp = client.post_json(COMPARE_PATH, json.loads(body))
                    if not report.expect(resp.status == 200, phase.phase_id,
                                         f"compare {left_name} vs {right_name} 返回 200",
                                         resp.body[:200].decode("utf-8", "replace")):
                        continue
                    cmp_doc = resp.json()
                    old_layout = layouts["transect-old"]
                    new_layout = layouts["transect"]
                    by_depth_old = {f.depth: f for f in old_layout.frames}
                    by_depth_new = {f.depth: f for f in new_layout.frames}
                    all_same = (cmp_doc.get("complete_inputs") is True
                                and cmp_doc.get("core") == "QV-17"
                                and len(cmp_doc.get("rows", [])) == 96
                                and all(row["status"] == "same" for row in cmp_doc["rows"]))
                    identity_ok = True
                    for row in cmp_doc.get("rows", []):
                        depth = row["depth"]
                        lf, rf = by_depth_old[depth], by_depth_new[depth]
                        if (row["left"] != [lf.count, lf.sample_id]
                                or row["right"] != [rf.count, rf.sample_id]
                                or lf.samples != rf.samples):
                            identity_ok = False
                            break
                    ids_ok = (cmp_doc.get("left_id") == oracle.sha256_hex(fetched[left_name])
                              and cmp_doc.get("right_id")
                              == oracle.sha256_hex(fetched[right_name]))
                    report.expect(all_same and identity_ok and ids_ok, phase.phase_id,
                                  f"对照 {left_name}↔{right_name}：96 行同深度全部 same、"
                                  "规范样点与行摘要一致、双卷字节身份各自正确",
                                  {"rows": len(cmp_doc.get("rows", [])),
                                   "complete_inputs": cmp_doc.get("complete_inputs"),
                                   "statuses": {s: sum(1 for r in cmp_doc.get("rows", [])
                                                        if r["status"] == s)
                                                for s in ("same", "changed", "left_only",
                                                          "right_only", "left_unconfirmed",
                                                          "right_unconfirmed")},
                                   "identity_ok": identity_ok, "ids_ok": ids_ok})

                # 换版转码必须逐字节复刻对应的另一代样卷（确定性制卷+重算目录）。
                # 两个方向都验：旧版原样 -> 当前压缩，当前压缩 -> 旧版原样。
                reproductions = [
                    ("historic", CONVERT_UPGRADE["historic"], "sealed"),
                    ("sealed", CONVERT_DOWNGRADE["sealed"], "historic"),
                    ("transect-old", CONVERT_UPGRADE["transect-old"], "transect"),
                    ("transect", CONVERT_DOWNGRADE["transect"], "transect-old"),
                ]
                for source, path, target in reproductions:
                    resp = client.post_volume(path, fetched[source])
                    report.expect(
                        resp.status == 200
                        and resp.header("content-type") == "application/octet-stream"
                        and resp.body == fetched[target],
                        phase.phase_id,
                        f"转码 {source} -> {target}（{path.split('?')[1]}）"
                        "附件与对应代整卷逐字节一致",
                        {"status": resp.status,
                         "got_sha": oracle.sha256_hex(resp.body) if resp.body else None,
                         "want_sha": oracle.sha256_hex(fetched[target]),
                         "got_bytes": len(resp.body), "want_bytes": len(fetched[target])})
                    if resp.status == 200:
                        _, audit_doc = audit_through_http(client, resp.body)
                        report.expect(
                            audit_doc["receipt"]["complete"] is True
                            and audit_doc["receipt"]["readings_id"]
                            == expectation_manifest["volumes"][source]["readings_id"],
                            phase.phase_id,
                            f"转码附件 {source}->{target} 可独立核验且读数身份不变",
                            audit_doc["receipt"].get("readings_id"))

                # 旧代目标不接受压缩：完整卷也必须 422 且无附件
                bad = client.post_volume(CONVERT_DOWNGRADE["sealed"]
                                         .replace("version=1&encoding=plain",
                                                  "version=1&encoding=compressed"),
                                         fetched["sealed"])
                bad_doc = bad.json()
                report.expect(bad.status == 422
                              and bad_doc["error"]["code"] == "encoding"
                              and bad.header("content-disposition") is None,
                              phase.phase_id,
                              "当前卷请求旧版+压缩目标返回 422 encoding 且不发附件",
                              {"status": bad.status, "body": bad.body[:160].decode(
                                  "utf-8", "replace")})

            # ---- 阶段 3：同一服务交替复核截断卷/整卷 + 恢复 + 并发 ------
            with report.phase("3", "同服务交替截断/整卷与后续合法卷恢复") as phase:
                short_data = fetched["short"]
                no_catalog_cut = fetched["sealed"][:layouts["sealed"].index_offset]
                rounds = 6
                for round_index in range(rounds):
                    use_short = round_index % 2 == 0
                    truncated = short_data if use_short else no_catalog_cut
                    truncated_label = "short(末CRC缺2B, 2行)" if use_short \
                        else "sealed@目录前(3行无目录)"
                    # 截断卷：审计/选读/转码三件套
                    _, tdoc = audit_through_http(client, truncated)
                    texp = oracle.simulate_prefix(truncated)
                    tproblems = audit_mismatches(tdoc, texp, truncated)
                    report.expect(not tproblems, phase.phase_id,
                                  f"第{round_index + 1}轮 截断卷 {truncated_label} 审计符合预言",
                                  tproblems[:4])
                    last_row = texp.verified_rows - 1
                    if use_short:
                        win = preview_through_http(client, truncated, 1, 60, 4)
                        wdoc = win.json()
                        report.expect(win.status == 200
                                      and wdoc.get("samples") == [1200, 1200, 1200, 1200]
                                      and wdoc.get("start") == 104 and wdoc.get("stop") == 108,
                                      phase.phase_id,
                                      f"第{round_index + 1}轮 short 已核实末行选读正常", wdoc)
                    else:
                        win = preview_through_http(client, truncated, 2, 0, 3)
                        wdoc = win.json()
                        report.expect(win.status == 200
                                      and wdoc.get("samples") == [0, 0, 18],
                                      phase.phase_id,
                                      f"第{round_index + 1}轮 无目录截断卷末行选读正常", wdoc)
                    denied = client.post_volume(PREFIX_CONVERT_PATH, truncated)
                    denied_code = None
                    try:
                        denied_code = denied.json()["error"]["code"]  # type: ignore[index]
                    except Exception:  # noqa: BLE001
                        pass
                    report.expect(denied.status == 422
                                  and denied_code == "incomplete_volume",
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 截断卷 {truncated_label} 转码仍被拒",
                                  {"status": denied.status, "code": denied_code})

                    # 紧接其后的合法整卷：重新经 GET 取字节，选读 + 转码 + 复验
                    full_key = SMALL_KEYS[round_index % 2]
                    fresh = client.get(api_path("example", f"name={full_key}"))
                    fresh_bytes = fresh.body
                    report.expect(fresh.status == 200
                                  and oracle.sha256_hex(fresh_bytes)
                                  == oracle.sha256_hex(fetched[full_key]),
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 交替后重新加载合法整卷 {full_key} "
                                  "字节身份不变", fresh.status)
                    _, fdoc = audit_through_http(client, fresh_bytes)
                    fexp = oracle.simulate_prefix(fresh_bytes)
                    fproblems = audit_mismatches(fdoc, fexp, fresh_bytes)
                    report.expect(not fproblems and fdoc["receipt"]["complete"] is True,
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 后续合法卷 {full_key} 审计完整",
                                  fproblems[:4])
                    anchor_resp = preview_through_http(
                        client, fresh_bytes, 0, 29, 3)
                    anchor_doc = anchor_resp.json()
                    report.expect(anchor_resp.status == 200
                                  and anchor_doc.get("samples") == [29, 30, 31]
                                  and anchor_doc.get("stop") == 44,
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 后续合法卷 {full_key} 选读 [29..31]@止44",
                                  anchor_doc)
                    conv_path = CONVERT_UPGRADE[full_key] if full_key == "historic" \
                        else CONVERT_DOWNGRADE[full_key]
                    conv = client.post_volume(conv_path, fresh_bytes)
                    sibling = SIBLING[full_key]
                    report.expect(conv.status == 200 and conv.body == fetched[sibling],
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 后续合法卷 {full_key} 转码附件成功且"
                                  f"复刻 {sibling}",
                                  {"status": conv.status,
                                   "got": oracle.sha256_hex(conv.body)[:16] if conv.body else None})
                    re_audit, re_doc = audit_through_http(client, conv.body)
                    report.expect(re_doc["receipt"]["complete"] is True
                                  and re_doc["receipt"]["readings_id"]
                                  == expectation_manifest["volumes"][full_key]["readings_id"],
                                  phase.phase_id,
                                  f"第{round_index + 1}轮 转码附件复验完整且读数身份稳定",
                                  re_doc["receipt"].get("readings_id"))
                    print(f"   · 轮次 {round_index + 1}/{rounds}: 截断({truncated_label}) "
                          f"→ 合法整卷 {full_key} 选读/转码/复验均通过", flush=True)

                # 全部合法卷恢复确认（含两份长整卷）
                for name in ALL_FULL_KEYS:
                    resp, doc = audit_through_http(client, fetched[name])
                    report.expect(doc["receipt"]["complete"] is True, phase.phase_id,
                                  f"交替结束后合法卷 {name} 仍可正常审计",
                                  doc["receipt"].get("issue"))
                    anchor = next(a for a in expectation_manifest["anchors"]
                                  if a["volume"] == name)
                    prev = preview_through_http(client, fetched[name], anchor["row"],
                                                anchor["start"], anchor["count"])
                    pdoc = prev.json()
                    report.expect(prev.status == 200
                                  and pdoc.get("samples") == anchor["samples"],
                                  phase.phase_id,
                                  f"交替结束后合法卷 {name} 选读锚点仍正确",
                                  {"status": prev.status})
                    conv_path = (CONVERT_UPGRADE[name] if name in CONVERT_UPGRADE
                                  else CONVERT_DOWNGRADE[name])
                    conv = client.post_volume(conv_path, fetched[name])
                    report.expect(conv.status == 200 and conv.body[:4] == oracle.MAGIC,
                                  phase.phase_id,
                                  f"交替结束后合法卷 {name} 转码仍返回二进制附件",
                                  {"status": conv.status, "bytes": len(conv.body)})

                # 4 并发（= 服务接纳槽上限）审计四份整卷，验证槽位释放与无串扰
                def concurrent_audit(name: str) -> tuple[str, int, bool, str]:
                    response = client.post_volume(api_path("audit"), fetched[name])
                    doc = response.json()
                    return (name, response.status,
                            bool(doc["receipt"]["complete"]),
                            doc["receipt"]["volume_id"])

                with ThreadPoolExecutor(max_workers=4) as pool:
                    burst = list(pool.map(concurrent_audit, ALL_FULL_KEYS))
                for name, status, complete, volume_id in burst:
                    report.expect(status == 200 and complete
                                  and volume_id == oracle.sha256_hex(fetched[name]),
                                  phase.phase_id,
                                  f"4 并发审计 {name} 全部 200/完整/身份正确（无 503 滞留）",
                                  {"status": status, "complete": complete})
                # 并发之后再请求截断卷与整卷，确认接纳槽已释放、服务持续可用
                after_short = client.post_volume(api_path("audit"), short_data)
                after_full = client.post_volume(CONVERT_UPGRADE["historic"],
                                                fetched["historic"])
                report.expect(after_short.status == 200
                              and after_short.json()["receipt"]["verified_rows"] == 2,
                              phase.phase_id, "并发后截断卷审计行为不变（2 条可信行）",
                              after_short.status)
                report.expect(after_full.status == 200
                              and after_full.body == fetched["sealed"],
                              phase.phase_id, "并发后合法整卷转码仍成功", after_full.status)
                print("   · 4 并发整卷审计无 503；并发后截断/整卷请求均正常", flush=True)
        finally:
            ledger_handle.close()

        checks_seconds = time.perf_counter() - checks_started
        wall_seconds = time.perf_counter() - wall_started
        timing_gate = checks_seconds <= budget_seconds

        prefix_coverage_percent = (100.0 * prefix_matched / prefix_total
                                   if prefix_total else 0.0)
        result = "PASS" if not report.failures and timing_gate and prefix_matched == prefix_total \
            else "FAIL"
        report_doc = {
            "suite": "corevellum-compat-regression",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "command": "python3 -m corevellum.regression",
            "environment": {"python": sys.version.split()[0],
                            "platform": platform.platform(),
                            "zlib": zlib.ZLIB_VERSION,
                            "cwd": str(PROJECT_ROOT)},
            "service": {"mode": info["mode"], "base_url": url,
                        "startup_ms": round(startup_ms, 1) if startup_ms else None,
                        "log": info.get("log")},
            "budget_seconds": budget_seconds,
            "timing": {"checks_seconds": round(checks_seconds, 3),
                       "wall_seconds": round(wall_seconds, 3),
                       "gate_within_budget": timing_gate},
            "counts": {"http_calls": client.calls,
                       "assertions": report.assertions,
                       "prefix_boundaries": prefix_total,
                       "prefix_matched": prefix_matched,
                       "prefix_coverage_percent": round(prefix_coverage_percent, 4),
                       "failures": len(report.failures)},
            "coverage": {
                "historic": {"bytes": len(expected["historic"]),
                             "byte_boundaries": len(expected["historic"]) + 1},
                "sealed": {"bytes": len(expected["sealed"]),
                           "byte_boundaries": len(expected["sealed"]) + 1},
                "note": "k=0..N 每个字节边界均发起 audit+convert 两次真实 HTTP 请求"},
            "phases": report.phase_results,
            "expected_manifest": expectation_manifest,
            "failures": report.failures[:50],
            "result": result,
        }
        report_path.write_text(json.dumps(report_doc, ensure_ascii=False, indent=2),
                               encoding="utf-8")

        print("\n" + "=" * 72, flush=True)
        print(f"前缀覆盖: {prefix_matched}/{prefix_total} 字节边界 "
              f"({prefix_coverage_percent:.2f}%)；HTTP 调用 {client.calls} 次；"
              f"断言 {report.assertions} 项", flush=True)
        print(f"检查阶段耗时 {checks_seconds:.3f} s（服务就绪后预算 {budget_seconds:g} s）"
              f" -> {'达成' if timing_gate else '超时'}；命令总耗时 {wall_seconds:.3f} s",
              flush=True)
        if report.failures:
            print(f"不符项 {len(report.failures)} 条（前若干条已打印）：", flush=True)
            for failure in report.failures[:10]:
                print(f"  - [{failure['phase']}] {failure['message']}", flush=True)
        print(f"结果: {result}", flush=True)
        print(f"报告: {report_path}", flush=True)
        print(f"前缀台账: {ledger_path}", flush=True)
        exit_code = 0 if result == "PASS" else 1
    return exit_code
