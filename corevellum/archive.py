"""离线归档工具：在 HTTP 之外消费同一条卷读取契约。

用法::

    python3 -m corevellum.archive verify <file.crvl> [--strict]
    python3 -m corevellum.archive records <file.crvl> [--limit N] [--no-samples]
    python3 -m corevellum.archive first <file.crvl>

``-`` 作为路径表示标准输入（任意 ``read(n)`` 源）。

输出契约
--------
``verify`` 输出单个 JSON 报告，字段与网页 ``POST /corevellum/api/audit``
的 ``receipt`` 及记录表对应：``verified_rows``、``issue``、``complete``、
``volume_id``、``readings_id`` 等。结构可处理但前缀截断时进程仍以 0 结束
（诊断在 JSON 内）；加 ``--strict`` 时整卷未封卷以退出码 2 表示不可交付。

``records`` 输出 JSONL 事件流：每条已核实记录一行 ``{"event":"record",...}``，
全部声明记录读完后再给 ``{"event":"seal",...}`` 或
``{"event":"issue",...}``。``--limit N``（例如 1）在发出 N 条后立即结束，
不读取后续记录、不核实目录——这正是“只读第一条”的独立消费姿态。

``first`` 输出第一条已核实记录的单个 JSON 对象后退出。

本工具与网页服务共用 :mod:`corevellum.reader`、
:mod:`corevellum.frames`、:mod:`corevellum.catalog` 等同一套版本、样点与
封卷判断，不复制任何格式规则。
"""

import argparse
import json
import sys
from pathlib import Path

from .audit import Verdict
from .errors import ArchiveError
from .identity import readings_identity, row_identity
from .layout import PLAIN
from .reader import RecordReader

CONTRACT = "record-stream/1"
TOOL = "corevellum-archive"


def emit(value, stream=sys.stdout):
    json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))
    stream.write("\n")


def record_event(frame, with_samples=True):
    row = frame.row
    event = {
        "event": "record",
        "number": frame.number,
        "depth": row.depth,
        "stop": row.stop,
        "points": row.count,
        "encoding": "plain" if frame.encoding == PLAIN else "compressed",
        "begin": frame.begin,
        "end": frame.end,
        "sample_id": row_identity(row),
    }
    if with_samples:
        event["samples"] = list(row.values(0, row.count))
    return event


def open_reader(path):
    if path == "-":
        return RecordReader.for_source(sys.stdin.buffer)
    return RecordReader.for_path(Path(path))


def build_report(path, verdict):
    header = verdict.header
    return {
        "tool": TOOL,
        "contract": CONTRACT,
        "path": "<stdin>" if path == "-" else str(Path(path)),
        "byte_count": verdict.byte_count,
        "volume_id": verdict.volume_id,
        "header": None if header is None else {
            "version": header.version,
            "core": header.core,
            "declared_rows": header.rows,
        },
        "verified_rows": len(verdict.frames),
        "verified_points": sum(frame.row.count for frame in verdict.frames),
        "readings_id": None if header is None else readings_identity(
            header.core, [frame.row for frame in verdict.frames]),
        "complete": verdict.complete,
        "deliverable": verdict.complete,
        "index_offset": verdict.index_offset,
        "issue": verdict.issue.report() if verdict.issue else None,
        "records": [record_event(frame, with_samples=False) for frame in verdict.frames],
    }


def command_verify(args):
    with open_reader(args.path) as reader:
        reader.run_all()
        if args.path == "-":
            byte_count = reader.cursor.position
            volume_id = reader.cursor.digest()
        else:
            byte_count = Path(args.path).stat().st_size
            volume_id = reader.cursor.digest()
        verdict = Verdict(reader.header, tuple(reader.frames), reader.issue,
                          reader.index_offset, byte_count, volume_id)
        report = build_report(args.path, verdict)
    emit(report)
    if args.strict and not verdict.complete:
        return 2
    return 0


def command_records(args):
    with open_reader(args.path) as reader:
        reader.read_header()
        emitted = 0
        for frame in reader.records():
            emit(record_event(frame, with_samples=not args.no_samples))
            emitted += 1
            if args.limit is not None and emitted >= args.limit:
                return 0
        if reader.issue is not None:
            emit({"event": "issue", "issue": reader.issue.report(),
                  "verified_rows": len(reader.frames)})
            return 0
        reader.seal()
        if reader.issue is not None:
            emit({"event": "issue", "issue": reader.issue.report(),
                  "verified_rows": len(reader.frames)})
        else:
            emit({"event": "seal", "complete": True,
                  "index_offset": reader.index_offset,
                  "verified_rows": len(reader.frames)})
    return 0


def command_first(args):
    with open_reader(args.path) as reader:
        frame = reader.first_record()
        emit(record_event(frame, with_samples=True), sys.stdout)
    return 0


def add_path(parser):
    parser.add_argument("path", help=".crvl 卷文件路径；- 表示标准输入")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python3 -m corevellum.archive",
        description="岩页离线归档工具：共用网页的逐条卷读取、样点与封卷规则。")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="完整读取并输出与网页 audit 对应的 JSON 报告")
    add_path(p_verify)
    p_verify.add_argument("--strict", action="store_true",
                          help="整卷未通过目录与卷末核实时报退出码 2")
    p_verify.set_defaults(func=command_verify)

    p_records = sub.add_parser("records", help="逐条输出 JSONL 记录事件流")
    add_path(p_records)
    p_records.add_argument("--limit", type=int, default=None,
                            help="只输出前 N 条记录后立即结束（不封卷）")
    p_records.add_argument("--no-samples", action="store_true",
                           help="事件中不携带规范样点值")
    p_records.set_defaults(func=command_records)

    p_first = sub.add_parser("first", help="只读取第一条已核实记录并输出")
    add_path(p_first)
    p_first.set_defaults(func=command_first)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    limit = getattr(args, "limit", None)
    if limit is not None and limit < 1:
        parser.error("--limit 必须为正整数")
    try:
        return args.func(args)
    except ArchiveError as error:
        emit({"error": error.report()}, sys.stderr)
        return 2
    except FileNotFoundError as error:
        emit({"error": {"code": "no_such_file", "path": getattr(error, "filename", None)}},
             sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
