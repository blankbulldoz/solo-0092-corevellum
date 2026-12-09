#!/usr/bin/env python3
"""Corevellum 现场岩芯介质交接包 · 制包脚本（生产方使用，可重复运行）。

全部卷字节与证据都经由仓库本机已有的归档入口产生：
  - 五份内置样卷：GET  /corevellum/api/example?name=<name> （规范确定性字节）
  - 两份新三点卷：POST /corevellum/api/write                 （从扫描行制卷）
  - 身份凭单：     POST /corevellum/api/receipt
  - 核验摘要：     POST /corevellum/api/audit
  - 两代对照：     POST /corevellum/api/compare
  - 冲突样值：     POST /corevellum/api/preview

服务端使用 corevellum.server.build_server（与 `python3 -m corevellum.server`
同一个处理器与入口模块），监听回环临时端口，请求结束即释放，不留服务端文件。

运行：在仓库根目录执行  python3 handover/build_handover.py
"""
from __future__ import annotations

import base64
import json
import sys
import threading
from datetime import datetime, timezone
from http.client import HTTPConnection
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from corevellum.server import build_server  # noqa: E402

HANDOVER = Path(__file__).resolve().parent
VOL_ROOT = HANDOVER / "volumes"
EVID = HANDOVER / "evidence"

BUILTIN_NAMES = ["historic", "sealed", "short", "transect", "transect-old"]

# ---- 清单静态定义（身份字段由入口回执动态填齐） -----------------------------

WRITE_QV18 = {
    "core": "QV-18", "version": 2, "encoding": "compressed",
    "rows": [{"depth": 12, "samples": [7, 8, 9]}],
}
WRITE_QV17_SUPP = {
    "core": "QV-17", "version": 2, "encoding": "compressed",
    "rows": [{"depth": 12, "samples": [99, 1, 2]}],
}

ITEMS = [
    {
        "no": 1, "item_id": "builtin-historic", "title": "内置样卷 historic · 旧版整卷",
        "source_kind": "builtin_example", "example_name": "historic",
        "batch_id": "B1-SHORT-QV17", "batch_dir": "batch-short-line",
        "file_name": "01-QV-17-historic-v1-plain.crvl",
        "line_id": "LINE-QV17-SHORT",
        "generation": "第一代表示：CRVL 卷首版本 1，记录编码 plain（标记 0，小端原样）",
        "role": "QV-17 短测线同芯同读数两代表示之旧代原卷",
        "delivery_status": "delivered",
        "delivery_version": "原卷字节交付：CRVL v1 / plain（未转码，保留原卷身份）",
        "note": "与 02 sealed 读数身份相同、卷字节身份不同；HTTP compare 三行全部 same。",
    },
    {
        "no": 2, "item_id": "builtin-sealed", "title": "内置样卷 sealed · 当前版整卷",
        "source_kind": "builtin_example", "example_name": "sealed",
        "batch_id": "B1-SHORT-QV17", "batch_dir": "batch-short-line",
        "file_name": "02-QV-17-sealed-v2-compressed.crvl",
        "line_id": "LINE-QV17-SHORT",
        "generation": "第二代表示：CRVL 卷首版本 2，单条 zlib 数据流（编码标记 1）",
        "role": "QV-17 短测线同芯同读数两代表示之当前代原卷（03 截断件的完整母卷）",
        "delivery_status": "delivered",
        "delivery_version": "原卷字节交付：CRVL v2 / compressed（未转码，保留原卷身份）",
        "note": "与 01 historic readings_id 相同；03 short 是其末条截去 40 字节的前缀副本。",
    },
    {
        "no": 3, "item_id": "builtin-short", "title": "内置样卷 short · 末条记录截断",
        "source_kind": "builtin_example", "example_name": "short",
        "batch_id": "B1-SHORT-QV17", "batch_dir": "batch-short-line",
        "file_name": "03-QV-17-short-truncated-v2.crvl",
        "line_id": "LINE-QV17-SHORT",
        "generation": "当前代字节的截断件：CRVL v2 / compressed，声明 3 行，末行结构短读",
        "role": "末条截断资料：仅前两条记录（深度 12、44）经核验可保留",
        "delivery_status": "held",
        "hold_reasons": ["last_record_truncated"],
        "delivery_version": "不予整卷交付；作为已核实前缀证据随包封存（只读复核）",
        "note": "入口裁决 complete=false，首处问题 row=2 / code=truncated；已核实末界 observed_through=108，之后 beyond_unknown。",
    },
    {
        "no": 4, "item_id": "builtin-transect", "title": "内置样卷 transect · 长测线当前版",
        "source_kind": "builtin_example", "example_name": "transect",
        "batch_id": "B2-LONG-QV17", "batch_dir": "batch-long-line",
        "file_name": "04-QV-17-transect-v2-compressed.crvl",
        "line_id": "LINE-QV17-LONG",
        "generation": "第二代表示：CRVL v2 / compressed，96 条记录每条 4096 点",
        "role": "QV-17 长测线同芯同读数两代表示之当前代原卷",
        "delivery_status": "delivered",
        "delivery_version": "原卷字节交付：CRVL v2 / compressed（未转码，保留原卷身份）",
        "note": "深度自 17 起每 4101 一行；与 05 transect-old readings_id 相同，96/96 行 same。",
    },
    {
        "no": 5, "item_id": "builtin-transect-old", "title": "内置样卷 transect-old · 长测线旧版",
        "source_kind": "builtin_example", "example_name": "transect-old",
        "batch_id": "B2-LONG-QV17", "batch_dir": "batch-long-line",
        "file_name": "05-QV-17-transect-old-v1-plain.crvl",
        "line_id": "LINE-QV17-LONG",
        "generation": "第一代表示：CRVL v1 / plain，96 条记录每条 4096 点",
        "role": "QV-17 长测线同芯同读数两代表示之旧代原卷",
        "delivery_status": "delivered",
        "delivery_version": "原卷字节交付：CRVL v1 / plain（未转码，保留原卷身份）",
        "note": "体积大于当前压缩代；与 04 transect 规范读数完全一致。",
    },
    {
        "no": 6, "item_id": "made-qv18", "title": "新制 QV-18 三点卷 · 深度 12 起 [7,8,9]",
        "source_kind": "written_via_entry", "write_payload": WRITE_QV18,
        "batch_id": "B3-QV18-STANDALONE", "batch_dir": "independent-qv18",
        "file_name": "06-QV-18-d12-7-8-9-v2-compressed.crvl",
        "line_id": "LINE-QV18-STANDALONE",
        "generation": "新制交付卷：CRVL v2 / compressed，单条记录 3 点",
        "role": "QV-18 独立岩芯介质，独立批次交付，不与 QV-17 测线归并",
        "delivery_status": "delivered",
        "delivery_version": "制卷入口产出的交付卷：CRVL v2 / compressed（write 请求版本 2、编码 compressed）",
        "note": "整卷核验完整；本包内无同芯对照卷，compare 遇异芯会以 different_core 拒绝，故独立成批。",
    },
    {
        "no": 7, "item_id": "made-qv17-supplement", "title": "新制 QV-17 三点补件 · 深度 12 起 [99,1,2]",
        "source_kind": "written_via_entry", "write_payload": WRITE_QV17_SUPP,
        "batch_id": "B1-SHORT-QV17", "batch_dir": "batch-short-line",
        "file_name": "07-QV-17-supplement-d12-99-1-2-v2-compressed.crvl",
        "line_id": "LINE-QV17-SHORT",
        "generation": "新制补件卷：CRVL v2 / compressed，单条记录 3 点",
        "role": "QV-17 短测线补件，用于与内置短测线逐深度核对",
        "delivery_status": "held",
        "hold_reasons": ["measured_conflict"],
        "delivery_version": "补件卷本身核验完整，但因首个实测冲突未决而暂缓交付",
        "note": "与 02/01/03 的深度 12 行在首样点即冲突：补件 99 vs 原线 0；按规则与 03 一并暂缓。",
    },
]

BATCHES = [
    {
        "batch_id": "B1-SHORT-QV17", "title": "短测线分批 · QV-17 三行短测线（深度 12 / 44 / 160）",
        "line_id": "LINE-QV17-SHORT", "members": [1, 2, 3, 7],
        "delivery_state": "paired_generations_delivered__truncated_copy_and_disputed_supplement_held",
        "grouping_rule": "同芯（QV-17）同读数（readings_id 相同）的两代表示归为同一条测线：01 旧代 + 02 当前代；各自保留原卷 volume_id 与交付版本。",
        "delivered_members": [1, 2], "held_members": [3, 7],
        "hold_rule_applied": "末条截断资料（03）保留已核实范围；补件（07）标出首个实测冲突后仍有争议，且 03 仍截断 → 03 与 07 两者均暂缓交付。",
    },
    {
        "batch_id": "B2-LONG-QV17", "title": "长测线分批 · QV-17 96 行 transect 长测线",
        "line_id": "LINE-QV17-LONG", "members": [4, 5],
        "delivery_state": "delivered",
        "grouping_rule": "04 transect（v2/compressed）与 05 transect-old（v1/plain）同芯同 96 行读数，readings_id 相同，HTTP compare 96 行全部 same，归为同一条长测线的两代表示。",
        "delivered_members": [4, 5], "held_members": [],
        "hold_rule_applied": "无截断、无冲突，两代原卷均整卷核验完整，正常交付。",
    },
    {
        "batch_id": "B3-QV18-STANDALONE", "title": "独立交付 · QV-18 三点卷（深度 12 起 [7,8,9]）",
        "line_id": "LINE-QV18-STANDALONE", "members": [6],
        "delivery_state": "delivered",
        "grouping_rule": "岩芯 QV-18 与 QV-17 测线不同芯，按任务要求独立成批、独立交付。",
        "delivered_members": [6], "held_members": [],
        "hold_rule_applied": "新制卷整卷核验完整（1 行 3 点），无对照争议，独立交付。",
    },
]


class EntryClient:
    def __init__(self, port: int):
        self.port = port

    def call(self, method: str, path: str, body: bytes | None = None,
             content_type: str | None = None) -> tuple[int, bytes]:
        conn = HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            conn.request(method, path, body=body, headers=headers)
            reply = conn.getresponse()
            data = reply.read()
            return reply.status, data
        finally:
            conn.close()

    def json_call(self, method: str, path: str, payload: dict | None = None) -> dict:
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status, data = self.call(method, path, body, "application/json")
        result = json.loads(data.decode("utf-8"))
        if status != 200:
            raise RuntimeError(f"{method} {path} -> {status}: {data[:300]!r}")
        return result

    def raw_post(self, path: str, raw: bytes) -> dict:
        status, data = self.call("POST", path, raw, "application/octet-stream")
        if status != 200:
            raise RuntimeError(f"POST {path} -> {status}: {data[:300]!r}")
        return json.loads(data.decode("utf-8"))


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    VOL_ROOT.mkdir(parents=True, exist_ok=True)
    (EVID / "receipts").mkdir(parents=True, exist_ok=True)
    (EVID / "audits").mkdir(parents=True, exist_ok=True)
    (EVID / "compare").mkdir(parents=True, exist_ok=True)
    (EVID / "conflict").mkdir(parents=True, exist_ok=True)
    (EVID / "lineage").mkdir(parents=True, exist_ok=True)
    (EVID / "preview").mkdir(parents=True, exist_ok=True)

    steps = []
    volumes: dict[int, bytes] = {}

    with build_server(0) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        client = EntryClient(server.server_port)
        base = "/corevellum/api"

        # 1) 五份内置样卷：经 example 入口取规范字节
        for spec in ITEMS:
            if spec["source_kind"] != "builtin_example":
                continue
            name = spec["example_name"]
            status, data = client.call("GET", f"{base}/example?name={name}")
            if status != 200:
                raise RuntimeError(f"example {name} -> {status}")
            volumes[spec["no"]] = data
            steps.append({"step": "fetch_builtin_example", "item_no": spec["no"],
                           "endpoint": f"GET {base}/example?name={name}", "status": status,
                           "bytes": len(data), "sha256": __import__("hashlib").sha256(data).hexdigest()})

        # 2) 两份新卷：经 write 入口制卷
        for spec in ITEMS:
            if spec["source_kind"] != "written_via_entry":
                continue
            payload = spec["write_payload"]
            status, data = client.call("POST", f"{base}/write",
                                       json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                       "application/json")
            if status != 200:
                raise RuntimeError(f"write {spec['item_id']} -> {status}: {data[:300]!r}")
            volumes[spec["no"]] = data
            steps.append({"step": "write_scan_volume", "item_no": spec["no"],
                          "endpoint": f"POST {base}/write", "request": payload, "status": status,
                          "bytes": len(data), "sha256": __import__("hashlib").sha256(data).hexdigest()})

        # 3) 落盘卷文件
        for spec in ITEMS:
            target_dir = VOL_ROOT / spec["batch_dir"]
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / spec["file_name"]
            target.write_bytes(volumes[spec["no"]])
            spec["relative_file"] = f"volumes/{spec['batch_dir']}/{spec['file_name']}"

        # 4) 逐卷 receipt + audit 证据
        for spec in ITEMS:
            raw = volumes[spec["no"]]
            slug = spec["file_name"].split(".")[0]
            receipt = client.raw_post(f"{base}/receipt", raw)
            audit = client.raw_post(f"{base}/audit", raw)
            write_json(EVID / "receipts" / f"{slug}.receipt.json", receipt)
            write_json(EVID / "audits" / f"{slug}.audit.json", audit)
            spec["receipt"] = receipt
            spec["audit"] = audit
            spec["evidence_receipt"] = f"evidence/receipts/{slug}.receipt.json"
            spec["evidence_audit"] = f"evidence/audits/{slug}.audit.json"
            steps.append({"step": "receipt_and_audit", "item_no": spec["no"],
                          "volume_id": receipt["volume_id"], "complete": receipt["complete"],
                          "verified_rows": receipt["verified_rows"]})

        by_no = {spec["no"]: spec for spec in ITEMS}

        # 5) 两代同读数对照（短测线 / 长测线）
        def compare_file(no_left: int, no_right: int, out_name: str) -> dict:
            body = {"left": base64.b64encode(volumes[no_left]).decode("ascii"),
                    "right": base64.b64encode(volumes[no_right]).decode("ascii")}
            result = client.json_call("POST", f"{base}/compare", body)
            write_json(EVID / "compare" / out_name, result)
            return result

        cmp_short = compare_file(1, 2, "short-line-generations.historic01-left-vs-sealed02-right.json")
        cmp_long = compare_file(5, 4, "long-line-generations.transect-old05-left-vs-transect04-right.json")
        cmp_conf_sup_sealed = compare_file(7, 2, "conflict.depth12.supplement07-left-vs-sealed02-right.json")
        cmp_conf_sup_short = compare_file(7, 3, "conflict.depth12.supplement07-left-vs-short03-right.json")

        # 6) 冲突两侧样值：经 preview 入口取首行样点
        def preview(no: int, row: int, start: int, count: int) -> dict:
            return client.raw_post(f"{base}/preview?row={row}&start={start}&count={count}",
                                   volumes[no])

        pv_ref_sealed = preview(2, 0, 0, 32)
        pv_ref_hist = preview(1, 0, 0, 32)
        pv_ref_short = preview(3, 0, 0, 32)
        pv_sup = preview(7, 0, 0, 3)
        pv_qv18 = preview(6, 0, 0, 3)
        write_json(EVID / "conflict" / "preview-02-sealed-row0-0-32.json", pv_ref_sealed)
        write_json(EVID / "conflict" / "preview-01-historic-row0-0-32.json", pv_ref_hist)
        write_json(EVID / "conflict" / "preview-03-short-row0-0-32.json", pv_ref_short)
        write_json(EVID / "conflict" / "preview-07-supplement-row0-0-3.json", pv_sup)
        write_json(EVID / "preview" / "06-qv18-d12-row0-0-3.json", pv_qv18)

        ref_values = pv_ref_sealed["samples"]
        sup_values = pv_sup["samples"]
        first_mismatch = None
        for i in range(min(len(ref_values), len(sup_values))):
            if ref_values[i] != sup_values[i]:
                first_mismatch = {"sample_index": i, "depth": pv_ref_sealed["start"] + i,
                                  "reference_value": ref_values[i], "supplement_value": sup_values[i]}
                break
        if first_mismatch is None:
            raise RuntimeError("expected depth-12 conflict not found")

        # 7) 截断件与完整母卷的前缀血缘
        short_bytes = volumes[3]
        sealed_bytes = volumes[2]
        lineage = {
            "truncated_item_no": 3, "truncated_file": by_no[3]["relative_file"],
            "intact_current_generation_item_no": 2, "intact_current_generation_file": by_no[2]["relative_file"],
            "short_is_byte_prefix_of_sealed": sealed_bytes.startswith(short_bytes),
            "short_bytes": len(short_bytes), "sealed_bytes": len(sealed_bytes),
            "removed_tail_bytes": len(sealed_bytes) - len(short_bytes),
            "explanation": "内置 short 由 sealed 同源整卷在末条记录 CRC 尾部前 2 字节处截断，"
                           "并因此丢失卷尾目录；前两条记录字节与 sealed 完全一致。",
        }
        write_json(EVID / "lineage" / "short-prefix-of-sealed.json", lineage)

        conflict = {
            "conflict_id": "C1-QV17-SHORT-DEPTH12-FIRST-MEASURED",
            "pairing_rule": "compare 按记录物理起始深度配对；样点按记录内零基顺序对位；深度坐标以记录声明深度为第 0 样点。",
            "first_conflict": first_mismatch,
            "reference_side": {
                "role": "QV-17 短测线内置原线深度 12 行（32 点 [0,1,...,31]）",
                "manifest_no": 2, "item_id": "builtin-sealed",
                "file": by_no[2]["relative_file"], "volume_id": by_no[2]["receipt"]["volume_id"],
                "format": f"CRVL v{by_no[2]['receipt']['version']} / compressed",
                "row_sample_id": None,  # 下方按 depth=12 行填齐
                "value_at_conflict": first_mismatch["reference_value"],
                "preview_samples": ref_values,
            },
            "supplement_side": {
                "role": "另制 QV-17 短测线补件深度 12 行（三点 [99,1,2]）",
                "manifest_no": 7, "item_id": "made-qv17-supplement",
                "file": by_no[7]["relative_file"], "volume_id": by_no[7]["receipt"]["volume_id"],
                "format": f"CRVL v{by_no[7]['receipt']['version']} / compressed",
                "row_sample_id": next(r["sample_id"] for r in by_no[7]["audit"]["rows"]),
                "value_at_conflict": first_mismatch["supplement_value"],
                "preview_samples": sup_values,
            },
            "carried_by_same_reading_line": [
                {"manifest_no": 1, "item_id": "builtin-historic",
                 "file": by_no[1]["relative_file"], "volume_id": by_no[1]["receipt"]["volume_id"],
                 "row_sample_id": next(r["sample_id"] for r in by_no[1]["audit"]["rows"] if r["start"] == 12),
                 "relation": "旧代表示，深度 12 规范行与 sealed 相同"},
                {"manifest_no": 3, "item_id": "builtin-short",
                 "file": by_no[3]["relative_file"], "volume_id": by_no[3]["receipt"]["volume_id"],
                 "row_sample_id": next(r["sample_id"] for r in by_no[3]["audit"]["rows"] if r["start"] == 12),
                 "relation": "末条截断件，已核实深度 12 行与 sealed 相同"},
            ],
            "partial_agreement": "补件第 1、2 样点为 1、2，与原线第 1、2 样点一致；首个分歧位于第 0 样点。",
            "entry_evidence": {
                "compare_supplement07_vs_sealed02": "evidence/compare/conflict.depth12.supplement07-left-vs-sealed02-right.json",
                "compare_supplement07_vs_short03": "evidence/compare/conflict.depth12.supplement07-left-vs-short03-right.json",
                "preview_reference_sealed": "evidence/conflict/preview-02-sealed-row0-0-32.json",
                "preview_reference_historic": "evidence/conflict/preview-01-historic-row0-0-32.json",
                "preview_reference_short": "evidence/conflict/preview-03-short-row0-0-32.json",
                "preview_supplement": "evidence/conflict/preview-07-supplement-row0-0-3.json",
            },
            "decision_trigger": "补件在首个配对深度 12 即出现实测值冲突（争议未决），且 03 short 仍 complete=false（资料仍截断）；"
                                "按本次交接规则，03 截断资料与 07 争议补件两者均暂缓交付。",
        }
        # 填齐 reference 行 sample_id
        conflict["reference_side"]["row_sample_id"] = next(
            r["sample_id"] for r in by_no[2]["audit"]["rows"] if r["start"] == 12)
        write_json(EVID / "conflict" / "qv17-first-conflict-depth12.json", conflict)

        # 8) 组装清单
        items_manifest = []
        for spec in ITEMS:
            rec = spec["receipt"]
            aud = spec["audit"]
            entry = {
                "no": spec["no"], "item_id": spec["item_id"], "title": spec["title"],
                "source_kind": spec["source_kind"],
                "example_name": spec.get("example_name"),
                "production_request": spec.get("write_payload"),
                "file": spec["relative_file"],
                "sha256": rec["volume_id"],
                "bytes": rec["byte_count"],
                "batch_id": spec["batch_id"], "line_id": spec["line_id"],
                "generation": spec["generation"], "role": spec["role"],
                "delivery_status": spec["delivery_status"],
                "delivery_version": spec["delivery_version"],
                "hold_reasons": spec.get("hold_reasons", []),
                "note": spec["note"],
                "identity": {
                    "volume_id": rec["volume_id"],
                    "byte_count": rec["byte_count"],
                    "readings_id": rec["readings_id"],
                    "core": rec["core"], "version": rec["version"],
                    "declared_rows": rec["declared_rows"],
                    "verified_rows": rec["verified_rows"],
                    "verified_points": rec["verified_points"],
                    "complete": rec["complete"],
                    "index_offset": rec["index_offset"],
                    "issue": rec["issue"],
                },
                "coverage": aud["coverage"],
                "verified_rows_detail": aud["rows"],
                "evidence": {"receipt": spec["evidence_receipt"], "audit": spec["evidence_audit"]},
            }
            if spec["no"] == 7:
                entry["conflict_evidence"] = "evidence/conflict/qv17-first-conflict-depth12.json"
            if spec["no"] == 6:
                entry["content_preview_evidence"] = "evidence/preview/06-qv18-d12-row0-0-3.json"
            if spec["no"] == 3:
                entry["lineage_evidence"] = "evidence/lineage/short-prefix-of-sealed.json"
            items_manifest.append(entry)

        manifest = {
            "schema": "corevellum-handover-manifest/1",
            "package": "Corevellum 岩芯介质现场交接包（r010-run-4358eq47）",
            "generated_at_utc": started,
            "producer_builder": "handover/build_handover.py",
            "archive_entry": {
                "module": "corevellum.server",
                "start_command": "python3 -m corevellum.server --port 8092",
                "default_base_url": "http://127.0.0.1:8092",
                "api_prefix": "/corevellum/api/",
                "note": "制包与接收复核均只通过该既有 HTTP 归档入口；卷内容由请求持有，服务端不落盘。",
            },
            "receiver_verification": {
                "command": "python3 handover/verify_handover.py",
                "wrapper": "bash handover/verify_handover.sh",
                "budget_seconds": 10,
                "what_it_checks": [
                    "清单 7 个卷文件存在且 SHA-256 等于清单 volume_id（原卷字节身份）",
                    "经同一归档入口 POST /receipt、/audit 复核岩芯、代际、行数、读数身份与裁决",
                    "五份内置卷与 GET /example 规范字节逐字节一致（原卷身份可回溯到样卷目录）",
                    "短/长两批两代表示 readings_id 相同而 volume_id 与交付版本各自保留",
                    "深度 12 首个实测冲突的两侧值与卷身份经 /compare、/preview 复现",
                    "交付/暂缓决定与既定规则及入口裁决一致",
                ],
            },
            "decision_rule": {
                "grouping": "短测线、长测线分批交接；每批把同芯同读数的两代表示归到同一条测线，同时保留各自原卷身份（volume_id）与交付版本（CRVL 版本/编码）。",
                "qv18": "QV-18 独立交付。",
                "truncated": "末条截断的 short 保留已核实范围（深度 12–108，前两条记录），不按整卷交付。",
                "supplement": "新制 QV-17 [99,1,2]@12 作为短测线补件核对；首个实测冲突在深度 12：原线 0 vs 补件 99。",
                "hold_both": "补件有争议（深度 12 实测冲突未决）或资料仍截断（short complete=false）时，截断资料 03 与补件 07 两者均暂缓交付。",
                "this_run_evaluation": {
                    "supplement_disputed": True,
                    "truncated_material_still_truncated": True,
                    "held_items": [3, 7],
                    "delivered_items": [1, 2, 4, 5, 6],
                    "all_seven_inputs_reconcilable": True,
                },
            },
            "batches": BATCHES,
            "lineage_pairs": [
                {"line_id": "LINE-QV17-SHORT", "items": [1, 2],
                 "same_readings_id": by_no[1]["receipt"]["readings_id"] == by_no[2]["receipt"]["readings_id"],
                 "readings_id": by_no[1]["receipt"]["readings_id"],
                 "volume_ids": [by_no[1]["receipt"]["volume_id"], by_no[2]["receipt"]["volume_id"]],
                 "compare_evidence": "evidence/compare/short-line-generations.historic01-left-vs-sealed02-right.json",
                 "compare_all_same": all(r["status"] == "same" for r in cmp_short["rows"])},
                {"line_id": "LINE-QV17-LONG", "items": [5, 4],
                 "same_readings_id": by_no[5]["receipt"]["readings_id"] == by_no[4]["receipt"]["readings_id"],
                 "readings_id": by_no[5]["receipt"]["readings_id"],
                 "volume_ids": [by_no[5]["receipt"]["volume_id"], by_no[4]["receipt"]["volume_id"]],
                 "compare_evidence": "evidence/compare/long-line-generations.transect-old05-left-vs-transect04-right.json",
                 "compare_all_same": all(r["status"] == "same" for r in cmp_long["rows"]),
                 "compared_rows": len(cmp_long["rows"])},
            ],
            "conflicts": [conflict],
            "items": items_manifest,
            "build_steps": steps,
        }
        write_json(HANDOVER / "HANDOVER_MANIFEST.json", manifest)
        write_json(EVID / "build-report.json", {
            "builder": "handover/build_handover.py",
            "archive_entry_used": "corevellum.server.build_server（与 python3 -m corevellum.server 同一入口模块/处理器）",
            "started_at_utc": started,
            "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "request_steps": steps,
        })

        # 9) 人读核对表（由清单渲染，避免手抄漂移）
        render_checklist(manifest)

        server.shutdown()
        thread.join(timeout=5)

    print(f"[build] manifest -> {HANDOVER / 'HANDOVER_MANIFEST.json'}")
    print(f"[build] volumes -> {VOL_ROOT}")
    print(f"[build] evidence -> {EVID}")
    print("[build] 7/7 items processed; delivered=[1,2,4,5,6] held=[3,7]")
    return 0


def render_checklist(manifest: dict) -> None:
    lines = [
        "# Corevellum 交接清单（接收方逐一复核用）",
        "",
        f"生成时间（UTC）：{manifest['generated_at_utc']}　清单模式：`corevellum-handover-manifest/1`",
        "",
        "复核命令（经仓库既有归档入口，预算 10 秒）：",
        "",
        "```bash",
        "python3 handover/verify_handover.py",
        "# 或： bash handover/verify_handover.sh",
        "```",
        "",
        "## 七份输入总表",
        "",
        "| 序号 | 卷身份（文件 / 原卷 volume_id 前 16） | 岩芯 | 版本·编码 | 记录(已核/声明) | 读数身份 readings_id 前 12 | 入口裁决 | 交付决定 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for it in manifest["items"]:
        ident = it["identity"]
        vid = ident["volume_id"][:16]
        rid = (ident["readings_id"] or "")[:12]
        issue = "完整" if ident["complete"] else f"截断 {ident['issue']['code']}@row{ident['issue']['row']}"
        status_cn = {"delivered": "✅ 交付", "held": "⛔ 暂缓"}[it["delivery_status"]]
        lines.append(
            f"| {it['no']} | `{it['file']}`<br>`{vid}…` | {ident['core']} | "
            f"v{ident['version']}·{it['verified_rows_detail'][0]['encoding'] if it['verified_rows_detail'] else ('plain' if ident['version']==1 else 'compressed')} | "
            f"{ident['verified_rows']}/{ident['declared_rows']} | `{rid}…` | {issue} | {status_cn} |"
        )
    lines += ["", "## 分批归线", ""]
    for b in manifest["batches"]:
        lines.append(f"### {b['batch_id']} — {b['title']}")
        lines.append("")
        lines.append(f"- 测线编号：`{b['line_id']}`")
        lines.append(f"- 批次状态：`{b['delivery_state']}`")
        lines.append(f"- 成员清单序号：{b['members']}；交付：{b['delivered_members'] or '无'}；暂缓：{b['held_members'] or '无'}")
        lines.append(f"- 归线依据：{b['grouping_rule']}")
        lines.append(f"- 取舍凭据：{b['hold_rule_applied']}")
        lines.append("")
    c = manifest["conflicts"][0]
    fc = c["first_conflict"]
    lines += [
        "## 首个实测冲突（QV-17 短测线补件核对）",
        "",
        f"- 冲突编号：`{c['conflict_id']}`",
        f"- 首个冲突深度：**{fc['depth']}**（记录起点深度 12，样点序号 {fc['sample_index']}）",
        f"- 两侧值：原短测线（清单 02 / 同线 01、03）= **{fc['reference_value']}**；补件（清单 07）= **{fc['supplement_value']}**",
        f"- 原线卷身份：`{c['reference_side']['volume_id']}`（row sample_id `{c['reference_side']['row_sample_id'][:16]}…`）",
        f"- 补件卷身份：`{c['supplement_side']['volume_id']}`（row sample_id `{c['supplement_side']['row_sample_id'][:16]}…`）",
        f"- {c['partial_agreement']}",
        f"- 处置：{c['decision_trigger']}",
        "",
        "## 凭据索引",
        "",
        "- 每卷凭单：`evidence/receipts/NN-*.receipt.json`（POST /receipt 原始返回）",
        "- 每卷核验摘要：`evidence/audits/NN-*.audit.json`（POST /audit，含 coverage 与行样点摘要）",
        "- 两代对照：`evidence/compare/`（短测线 01↔02、长测线 05↔04、冲突 07↔02、07↔03）",
        "- 冲突样值：`evidence/conflict/`（/preview 原始返回与冲突定案 JSON）",
        "- 截断血缘：`evidence/lineage/short-prefix-of-sealed.json`",
        "- 制包步骤与每次入口请求：`evidence/build-report.json` 及 `HANDOVER_MANIFEST.json` 的 `build_steps`",
        "",
    ]
    (HANDOVER / "CHECKLIST.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
