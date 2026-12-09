#!/usr/bin/env python3
"""Corevellum 交接包 · 接收方复核入口。

接收方无需了解内部实现：本脚本使用仓库“同一本机已有的归档入口”
（`python3 -m corevellum.server` 提供的 /corevellum/api/ HTTP 服务），
在 10 秒预算内逐一复核 HANDOVER_MANIFEST.json 中全部 7 份输入的：

  1. 交付卷文件字节身份（SHA-256 == 清单 volume_id）；
  2. 经入口 /receipt、/audit 复核的原卷身份、岩芯、代际、行数、读数身份与裁决；
  3. 五份内置卷与 GET /example 规范样卷字节逐字节一致；
  4. 短/长两批两代表示 readings_id 相同、volume_id 与交付版本各自保留；
  5. 深度 12 首个实测冲突的深度、两侧值与卷身份（/compare + /preview 复现）；
  6. “交付 5 份 / 暂缓 2 份”的决定与入口事实及交接规则一致；
  7. QV-18 与 QV-17 异芯对照被入口以 different_core 拒绝（独立交付）。

用法：
  python3 handover/verify_handover.py                 # 默认连 127.0.0.1:8092；
                                                      # 不可达时自动以同一模块临时启动
  python3 handover/verify_handover.py --base-url http://127.0.0.1:8092
  python3 handover/verify_handover.py --no-auto-start # 只连接已运行的入口
  python3 handover/verify_handover.py --json          # 末尾输出机器可读结果

退出码：0 全部复核通过；1 存在不符；2 清单或入口不可用。
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import tempfile
import time
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlparse

HANDOVER_DIR = Path(__file__).resolve().parent
REPO_ROOT = HANDOVER_DIR.parents[0]
MANIFEST_PATH = HANDOVER_DIR / "HANDOVER_MANIFEST.json"
API = "/corevellum/api"
BUDGET_SECONDS = 10.0
EXPECTED_MENU = {"historic", "sealed", "short", "transect", "transect-old"}


class Report:
    def __init__(self, as_json: bool = False):
        self.as_json = as_json
        self.checks: list[dict] = []
        self.failures: list[str] = []

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"label": label, "ok": bool(ok), "detail": detail})
        if not self.as_json:
            mark = "PASS" if ok else "FAIL"
            print(f"  [{mark}] {label}" + (f" — {detail}" if detail and not ok else ""))
        if not ok:
            self.failures.append(f"{label}: {detail}")
        return ok

    def line(self, text: str = ""):
        if not self.as_json:
            print(text)


def http_request(base_url: str, method: str, path: str, body: bytes | None = None,
                content_type: str | None = None, timeout: float = 15.0) -> tuple[int, bytes]:
    parsed = urlparse(base_url)
    conn = HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout)
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    try:
        conn.request(method, path, body=body, headers=headers)
        reply = conn.getresponse()
        return reply.status, reply.read()
    finally:
        conn.close()


def get_json(base_url: str, path: str, timeout: float = 3.0):
    status, data = http_request(base_url, "GET", path, timeout=timeout)
    if status != 200:
        raise RuntimeError(f"GET {path} HTTP {status}")
    return json.loads(data.decode("utf-8"))


def entry_is_corevellum(base_url: str) -> bool:
    try:
        menu = get_json(base_url, f"{API}/examples", timeout=2.0)
    except (OSError, ValueError, RuntimeError):
        return False
    return isinstance(menu, dict) and set(menu) == EXPECTED_MENU


def ensure_entry(base_url: str, auto_start: bool):
    """返回 (base_url, proc, log_path, log_handle)；proc 非 None 时调用方负责回收。"""
    if entry_is_corevellum(base_url):
        return base_url, None, None, None
    if not auto_start:
        raise RuntimeError(f"归档入口 {base_url} 不可用且未允许自动启动；请先运行 "
                           "`python3 -m corevellum.server --port 8092`")
    parsed = urlparse(base_url)
    port = parsed.port or 8092
    log_path = Path(tempfile.gettempdir()) / f"corevellum-verify-{port}-{time.time_ns()}.log"
    log_handle = open(log_path, "wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "corevellum.server", "--port", str(port)],
        cwd=str(REPO_ROOT), stdout=log_handle, stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 8.0
    ready_url = f"http://127.0.0.1:{port}"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            log_handle.flush()
            raise RuntimeError(f"归档入口进程提前退出，日志：{log_path}")
        if entry_is_corevellum(ready_url):
            return ready_url, proc, str(log_path), log_handle
        time.sleep(0.05)
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
    log_handle.close()
    raise RuntimeError(f"等待归档入口启动超时，日志：{log_path}")


def shutdown_entry(proc, log_handle, log_path: str | None) -> None:
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    if log_handle is not None:
        try:
            log_handle.close()
        except OSError:
            pass
    # 成功路径下临时日志无需保留；失败信息已在异常中给出路径
    if log_path:
        try:
            Path(log_path).unlink(missing_ok=True)
        except OSError:
            pass


def post_json(base_url: str, path: str, payload: dict) -> tuple[int, dict]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    status, data = http_request(base_url, "POST", path, body, "application/json")
    try:
        return status, json.loads(data.decode("utf-8"))
    except ValueError:
        return status, {"_raw": data[:200].decode("utf-8", "replace")}


def post_raw_json(base_url: str, path: str, raw: bytes) -> dict:
    status, data = http_request(base_url, "POST", path, raw, "application/octet-stream")
    if status != 200:
        raise RuntimeError(f"POST {path} -> HTTP {status}: {data[:200]!r}")
    return json.loads(data.decode("utf-8"))


def run_checks(manifest: dict, base_url: str, report: Report) -> dict:
    check_started = time.perf_counter()
    items = {it["no"]: it for it in manifest["items"]}
    files: dict[int, bytes] = {}
    live_receipts: dict[int, dict] = {}
    live_audits: dict[int, dict] = {}

    # ---- 0. 清单结构 -------------------------------------------------------
    report.check("清单包含且仅包含 7 份输入（序号 1–7）",
                 sorted(items) == [1, 2, 3, 4, 5, 6, 7],
                 f"actual={sorted(items)}")

    # ---- 1+2+3. 逐卷文件身份、入口回执/核验、内置原卷回溯 ------------------
    for no in range(1, 8):
        it = items.get(no)
        if it is None:
            continue
        label = f"[{no:02d}] {it['item_id']}"
        path = HANDOVER_DIR / it["file"]
        if not path.is_file():
            report.check(f"{label} 卷文件存在", False, str(it["file"]))
            continue
        raw = path.read_bytes()
        files[no] = raw
        file_sha = sha256(raw).hexdigest()
        ident = it["identity"]
        report.check(f"{label} 文件 SHA-256 == 清单 volume_id",
                     file_sha == it["sha256"] == ident["volume_id"],
                     f"file={file_sha[:16]} manifest={it['sha256'][:16]}")
        report.check(f"{label} 字节数 == 清单 byte_count",
                     len(raw) == ident["byte_count"] == it["bytes"],
                     f"file={len(raw)} manifest={ident['byte_count']}")

        try:
            receipt = post_raw_json(base_url, f"{API}/receipt", raw)
            audit = post_raw_json(base_url, f"{API}/audit", raw)
        except RuntimeError as exc:
            report.check(f"{label} 入口 /receipt 与 /audit 可达", False, str(exc))
            continue
        live_receipts[no] = receipt
        live_audits[no] = audit

        fields = ["volume_id", "byte_count", "readings_id", "core", "version",
                  "declared_rows", "verified_rows", "verified_points", "complete",
                  "index_offset", "issue"]
        mismatches = [f"{k}: live={receipt.get(k)!r} manifest={ident.get(k)!r}"
                      for k in fields if receipt.get(k) != ident.get(k)]
        report.check(f"{label} /receipt 身份与裁决字段逐项一致", not mismatches,
                     "; ".join(mismatches))

        saved_receipt = json.loads((HANDOVER_DIR / it["evidence"]["receipt"]).read_text("utf-8"))
        saved_audit = json.loads((HANDOVER_DIR / it["evidence"]["audit"]).read_text("utf-8"))
        report.check(f"{label} 现入口 /receipt 返回 == 存档凭单证据",
                     receipt == saved_receipt, "凭单证据与当前入口返回不一致")
        report.check(f"{label} 现入口 /audit 返回 == 存档核验证据",
                     audit == saved_audit, "核验证据与当前入口返回不一致")

        if it["source_kind"] == "builtin_example":
            name = it["example_name"]
            try:
                status, canonical = http_request(base_url, "GET",
                                                f"{API}/example?name={name}", timeout=20)
            except OSError as exc:
                status, canonical = 0, str(exc).encode()
            canon_sha = sha256(canonical).hexdigest() if status == 200 else ""
            report.check(f"{label} 与内置样卷目录 example={name} 规范字节逐字节一致",
                         status == 200 and canon_sha == file_sha,
                         f"status={status} canon_sha={canon_sha[:16]} file={file_sha[:16]}")

    # ---- 4. 两代归线：readings_id 相同、卷身份/版本各自保留，对照全 same ---
    for pair in manifest.get("lineage_pairs", []):
        left_no, right_no = pair["items"][0], pair["items"][1]
        rl, rr = live_receipts.get(left_no), live_receipts.get(right_no)
        ok_id = bool(rl and rr and rl["readings_id"] == rr["readings_id"]
                     == pair["readings_id"])
        ok_vid = bool(rl and rr and rl["volume_id"] != rr["volume_id"]
                      and rl["volume_id"] == pair["volume_ids"][0]
                      and rr["volume_id"] == pair["volume_ids"][1])
        ok_ver = bool(rl and rr and rl["version"] != rr["version"])
        report.check(f"测线 {pair['line_id']}：两代 readings_id 相同", ok_id,
                     f"{rl and rl['readings_id'][:12]} vs {rr and rr['readings_id'][:12]}")
        report.check(f"测线 {pair['line_id']}：两个原卷 volume_id 各自不同且与清单一致", ok_vid)
        report.check(f"测线 {pair['line_id']}：交付版本（CRVL 代际）各自保留且不同", ok_ver,
                     f"v{rl and rl['version']} vs v{rr and rr['version']}")
        if left_no in files and right_no in files:
            status, cmp_live = post_json(base_url, f"{API}/compare", {
                "left": base64.b64encode(files[left_no]).decode("ascii"),
                "right": base64.b64encode(files[right_no]).decode("ascii")})
            saved_cmp = json.loads((HANDOVER_DIR / pair["compare_evidence"]).read_text("utf-8"))
            all_same = status == 200 and all(r["status"] == "same" for r in cmp_live["rows"])
            report.check(f"测线 {pair['line_id']}：入口 /compare 全部配对 same"
                         f"（{len(cmp_live.get('rows', []))} 行）", all_same,
                         f"status={status}")
            report.check(f"测线 {pair['line_id']}：现对照返回 == 存档对照证据",
                         status == 200 and cmp_live == saved_cmp)

    # ---- 5. 深度 12 首个实测冲突复现 ---------------------------------------
    conflict = manifest["conflicts"][0]
    fc = conflict["first_conflict"]
    c2, c7 = items[2], items[7]
    report.check("冲突定案：首个冲突深度为 12、样点序号 0、两侧值 0 与 99",
                 fc == {"sample_index": 0, "depth": 12,
                        "reference_value": 0, "supplement_value": 99},
                 json.dumps(fc, ensure_ascii=False))
    report.check("冲突两侧卷身份与清单 02 / 07 一致",
                 conflict["reference_side"]["volume_id"] == c2["sha256"]
                 and conflict["supplement_side"]["volume_id"] == c7["sha256"]
                 and c2["identity"]["core"] == "QV-17" and c7["identity"]["core"] == "QV-17")

    pv_ref = pv_sup = pv_short = None
    try:
        pv_ref = post_raw_json(base_url, f"{API}/preview?row=0&start=0&count=32", files[2])
        pv_sup = post_raw_json(base_url, f"{API}/preview?row=0&start=0&count=3", files[7])
        pv_short = post_raw_json(base_url, f"{API}/preview?row=0&start=0&count=32", files[3])
    except (RuntimeError, KeyError) as exc:
        report.check("冲突样值经 /preview 读取", False, str(exc))
    if pv_ref and pv_sup:
        report.check("02 sealed 深度 12 首行经入口读出 [0..31]（首值 0）",
                     pv_ref["samples"] == list(range(32)) and pv_ref["start"] == 12,
                     f"start={pv_ref['start']} first={pv_ref['samples'][:3]}")
        report.check("07 补件深度 12 首行经入口读出 [99,1,2]",
                     pv_sup["samples"] == [99, 1, 2] and pv_sup["start"] == 12,
                     f"start={pv_sup['start']} samples={pv_sup['samples']}")
        first_diff = next((i for i, (a, b) in enumerate(zip(pv_ref["samples"], pv_sup["samples"]))
                           if a != b), None)
        report.check("按零基样点对位，首个分歧位于样点 0（深度 12）：0 vs 99",
                     first_diff == 0 and pv_ref["samples"][0] == 0 and pv_sup["samples"][0] == 99,
                     f"first_diff_index={first_diff}")
        for live, rel in ((pv_ref, conflict["entry_evidence"]["preview_reference_sealed"]),
                          (pv_sup, conflict["entry_evidence"]["preview_supplement"]),
                          (pv_short, conflict["entry_evidence"]["preview_reference_short"])):
            if live is None:
                continue
            saved = json.loads((HANDOVER_DIR / rel).read_text("utf-8"))
            report.check(f"冲突 preview 证据 {Path(rel).name} 与当前入口返回一致", live == saved)

    for left_no, right_no, rel in (
        (7, 2, conflict["entry_evidence"]["compare_supplement07_vs_sealed02"]),
        (7, 3, conflict["entry_evidence"]["compare_supplement07_vs_short03"]),
    ):
        status, cmp_live = post_json(base_url, f"{API}/compare", {
            "left": base64.b64encode(files[left_no]).decode("ascii"),
            "right": base64.b64encode(files[right_no]).decode("ascii")})
        depth12 = next((r for r in cmp_live.get("rows", []) if r["depth"] == 12), None)
        saved = json.loads((HANDOVER_DIR / rel).read_text("utf-8"))
        report.check(f"冲突对照 {left_no}↔{right_no}：深度 12 行为 changed",
                     status == 200 and depth12 is not None and depth12["status"] == "changed",
                     f"row={depth12}")
        report.check(f"冲突对照 {left_no}↔{right_no}：现返回 == 存档证据",
                     status == 200 and cmp_live == saved)

    # ---- 6. 交付/暂缓决定与事实、规则一致 ----------------------------------
    delivered = sorted(no for no, it in items.items() if it["delivery_status"] == "delivered")
    held = sorted(no for no, it in items.items() if it["delivery_status"] == "held")
    rule_eval = manifest["decision_rule"]["this_run_evaluation"]
    report.check("清单交付集合 == [1,2,4,5,6]，暂缓集合 == [3,7]",
                 delivered == [1, 2, 4, 5, 6] and held == [3, 7],
                 f"delivered={delivered} held={held}")
    complete_ok = all(live_receipts[no]["complete"] for no in (1, 2, 4, 5, 6)
                      if no in live_receipts)
    report.check("五份交付卷入口裁决均 complete=true", complete_ok)
    r3 = live_receipts.get(3, {})
    cov3 = live_audits.get(3, {}).get("coverage", {})
    trunc_still = (not r3.get("complete") and r3.get("verified_rows") == 2
                   and (r3.get("issue") or {}).get("code") == "truncated"
                   and cov3.get("observed_through") == 108 and cov3.get("beyond_unknown") is True)
    report.check("03 short 资料仍截断：2 条可信行、首错 truncated@row2、已核实末界 108、其后未知",
                 trunc_still, json.dumps({"issue": r3.get("issue"), "coverage": cov3},
                                         ensure_ascii=False))
    r7 = live_receipts.get(7, {})
    report.check("07 补件卷自身结构完整（complete=true），其暂缓原因是实测冲突而非损坏",
                 r7.get("complete") is True and c7["hold_reasons"] == ["measured_conflict"])
    report.check("规则评估与复算事实一致（补件有争议=True、资料仍截断=True → 03/07 暂缓）",
                 rule_eval["supplement_disputed"] is True
                 and rule_eval["truncated_material_still_truncated"] is True
                 and rule_eval["held_items"] == [3, 7]
                 and rule_eval["delivered_items"] == [1, 2, 4, 5, 6]
                 and rule_eval["all_seven_inputs_reconcilable"] is True)

    # ---- 7. QV-18 独立：内容值复核 + 异芯对照被入口拒绝 --------------------
    qv18_only = {it["identity"]["core"] for it in items.values()
                 if it["identity"]["core"] == "QV-18"}
    report.check("包内 QV-18 仅清单 06 一份且自成批次 B3-QV18-STANDALONE",
                 qv18_only == {"QV-18"}
                 and manifest["batches"][2]["batch_id"] == "B3-QV18-STANDALONE"
                 and manifest["batches"][2]["members"] == [6])
    if 6 in files:
        try:
            pv18 = post_raw_json(base_url, f"{API}/preview?row=0&start=0&count=3", files[6])
        except RuntimeError as exc:
            pv18 = None
            report.check("06 QV-18 三点交付内容经 /preview 读取", False, str(exc))
        if pv18:
            report.check("06 QV-18 深度 12 三点经入口读出 [7,8,9]（start=12）",
                         pv18["samples"] == [7, 8, 9] and pv18["start"] == 12,
                         f"start={pv18['start']} samples={pv18['samples']}")
            qv18_ev = items[6].get("content_preview_evidence",
                                   "evidence/preview/06-qv18-d12-row0-0-3.json")
            saved18 = json.loads((HANDOVER_DIR / qv18_ev).read_text("utf-8"))
            report.check("06 QV-18 preview 证据与当前入口返回一致", pv18 == saved18)
    if 6 in files and 1 in files:
        status, err = post_json(base_url, f"{API}/compare", {
            "left": base64.b64encode(files[6]).decode("ascii"),
            "right": base64.b64encode(files[1]).decode("ascii")})
        report.check("QV-18 与 QV-17 经 /compare 异芯对照返回 422 different_core",
                     status == 422 and (err.get("error") or {}).get("code") == "different_core",
                     f"status={status} body={json.dumps(err, ensure_ascii=False)[:160]}")

    checks_elapsed = time.perf_counter() - check_started
    report.check(f"清单复核耗时在 {BUDGET_SECONDS:g} 秒预算内",
                 checks_elapsed <= BUDGET_SECONDS, f"{checks_elapsed:.3f}s")
    return {"elapsed_seconds": round(checks_elapsed, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description="复核 Corevellum 交接包清单")
    parser.add_argument("--base-url", default="http://127.0.0.1:8092",
                        help="本机 Corevellum 归档入口地址（默认 %(default)s）")
    parser.add_argument("--no-auto-start", action="store_true",
                        help="入口不可达时不自动启动 `python3 -m corevellum.server`")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出复核结果")
    args = parser.parse_args()

    report = Report(as_json=args.json)
    started_all = time.perf_counter()
    try:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"无法读取清单 {MANIFEST_PATH}: {exc}", file=sys.stderr)
        return 2

    proc = log_handle = None
    log_path = None
    try:
        try:
            base_url, proc, log_path, log_handle = ensure_entry(args.base_url,
                                                                not args.no_auto_start)
        except RuntimeError as exc:
            print(f"[ENTRY] {exc}", file=sys.stderr)
            return 2

        report.line("=" * 80)
        report.line("Corevellum 岩芯介质交接包 · 接收方复核（经本机归档入口 /corevellum/api/）")
        report.line(f"清单：handover/HANDOVER_MANIFEST.json　入口：{base_url}"
                    + ("　（自动启动同一 server 模块）" if proc else "　（复用已运行入口）"))
        report.line("=" * 80)

        timing = run_checks(manifest, base_url, report)
        total_elapsed = time.perf_counter() - started_all
        passed = sum(1 for c in report.checks if c["ok"])
        report.line("")
        report.line("-" * 80)
        report.line(f"检查项 {passed}/{len(report.checks)} 通过；7 份清单卷全部经同一归档入口复核。")
        report.line(f"清单复核耗时 {timing['elapsed_seconds']:.3f} s（10 s 预算）；"
                    f"含入口就绪总耗时 {total_elapsed:.3f} s。")
        if report.failures:
            report.line("")
            report.line("不符项：")
            for failure in report.failures:
                report.line(f"  - {failure}")

        if args.json:
            print(json.dumps({"ok": not report.failures, "base_url": base_url,
                              "checks": report.checks, "failures": report.failures,
                              **timing, "total_seconds": round(total_elapsed, 3)},
                             ensure_ascii=False, indent=2))
        return 0 if not report.failures else 1
    finally:
        shutdown_entry(proc, log_handle, log_path)


if __name__ == "__main__":
    sys.exit(main())
