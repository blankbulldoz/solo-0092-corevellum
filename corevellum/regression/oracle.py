"""独立兼容预言机（regression oracle）。

本模块是归档兼容回归的期望值来源。它**不导入** ``corevellum`` 包中的任何
实现，只依据两类公开材料独立重算：

1. ``PROJECT_SPEC.md``「字节布局」表公布的线格式（小端、无填充、CRC32、
   两代版本与两种编码、目录条目顺序）；
2. 仓库 README / 例卷定义中公布的已知扫描内容：
   - 小样卷 ``historic``（旧版 v1 / 原样）与 ``sealed``（当前版 v2 /
     单条 zlib）共用三行已知扫描线：深度 12 的 0..31、深度 44 的 64 个
     1200、深度 160 的 ``[0,0,18,1200,65535]`` 重复 10 次；
   - 长测线 ``transect-old`` / ``transect`` 共 96 行、每行 4096 点，
     深度 ``17 + 行号*4101``；行号为 3 的倍数时用种子 1907 的可复算
     伪随机序列（逐行共享同一个 ``random.Random(1907)``，按行号顺序
     各取 4096 点），其余行全部等于行号。

预言机提供：

- :func:`build_volume`：按公开格式独立封卷（自带 CRC 与目录）；
- :func:`parse_layout`：对完整卷做严格独立解析（校验 CRC、解码）；
- :func:`simulate_prefix`：对任意严格字节前缀独立模拟核验状态机，给出
  当时可发布的连续记录范围、完整判定、首处诊断与转码门控预期；
- :func:`readings_identity` / :func:`sample_digest` /
  :func:`coverage_segments`：身份与覆盖投影的独立计算；
- :func:`manifest`：输出可供人工/外部复核的期望清单。

所有期望值均可由标准库（struct/zlib/hashlib/random）从上述公开规则重算。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from random import Random
from struct import Struct, unpack_from
from typing import Any, Iterable, Sequence
from zlib import crc32, compress as zlib_compress, decompressobj

# ---------------------------------------------------------------------------
# 公开格式常量（逐字来自 PROJECT_SPEC.md 字节布局表，独立重新声明）
# ---------------------------------------------------------------------------

MAGIC = b"CRVL"
FRAME_TAG = b"R!"
INDEX_TAG = b"CX"

HEADER = Struct("<4sBBH")        # 卷首固定部分：魔数4 + 版本1 + 名长1 + 记录数2 = 8
FRAME = Struct("<2sIHHBI")       # 记录头：标签2 + 深度4 + 点数2 + 编号2 + 编码1 + 存储长4 = 15
INDEX_HEAD = Struct("<2sH")      # 目录头：标签2 + 条目数2 = 4
INDEX_ITEM = Struct("<HII")      # 目录项：记录号2 + 偏移4 + 物理深度4 = 10
CHECK = Struct("<I")             # CRC32 = 4

VERSION_OLD = 1
VERSION_NEW = 2
VERSIONS = (VERSION_OLD, VERSION_NEW)
PLAIN = 0
COMPRESSED = 1
ENCODING_ID = {"plain": PLAIN, "compressed": COMPRESSED}

MAX_NAME = 32
MAX_ROWS = 512
MAX_POINTS = 8192
MAX_TOTAL = 1_000_000
MAX_DEPTH = 2_000_000_000
MAX_PREVIEW = 128

SMALL_CORE = "QV-17"
SMALL_ROWS: tuple[tuple[int, list[int]], ...] = (
    (12, list(range(32))),
    (44, [1200] * 64),
    (160, [0, 0, 18, 1200, 65535] * 10),
)

TRANSECT_CORE = "QV-17"
TRANSECT_ROW_COUNT = 96
TRANSECT_POINTS = 4096
TRANSECT_BASE_DEPTH = 17
TRANSECT_DEPTH_STEP = 4101
TRANSECT_SEED = 1907

# 选读锚点：(卷键, 记录号, 行内起点, 点数, 说明)。坐标为从零开始的整数
# 样点位置，窗口为左闭右开；绝对深度起点 = 行深度 + start。
ANCHORS: tuple[tuple[str, int, int, int, str], ...] = (
    ("transect-old", 0, 0, 8, "旧整卷首行伪随机头部"),
    ("transect", 0, 0, 8, "新整卷首行伪随机头部（与旧版同值）"),
    ("transect-old", 0, 4088, 8, "旧整卷首行伪随机尾部近行界"),
    ("transect", 0, 4088, 8, "新整卷首行伪随机尾部近行界"),
    ("transect-old", 1, 100, 4, "旧整卷固定值行（全 1）中段"),
    ("transect", 1, 100, 4, "新整卷固定值行（全 1）中段"),
    ("transect-old", 2, 0, 4, "旧整卷固定值行（全 2）卷首"),
    ("transect", 2, 0, 4, "新整卷固定值行（全 2）卷首"),
    ("transect-old", 3, 0, 8, "旧整卷第三条伪随机行"),
    ("transect", 3, 0, 8, "新整卷第三条伪随机行"),
    ("transect-old", 95, 4092, 4, "旧整卷末行尾部（深度 393708 行界）"),
    ("transect", 95, 4092, 4, "新整卷末行尾部（深度 393708 行界）"),
    ("historic", 0, 29, 3, "小样旧卷经典窗口 29..31（止深 44）"),
    ("sealed", 0, 29, 3, "小样新卷经典窗口 29..31（止深 44）"),
)


class OracleError(RuntimeError):
    """独立解析过程中发现的格式违约（期望值构建不应触发）。"""


# ---------------------------------------------------------------------------
# 基础哈希 / 校验 / 规范样点
# ---------------------------------------------------------------------------

def crc32_of(data: bytes) -> int:
    return crc32(data) & 0xFFFFFFFF


def sha256_hex(data: bytes) -> str:
    return sha256(data).hexdigest()


def canonical_samples(values: Sequence[int]) -> bytes:
    return Struct(f"<{len(values)}H").pack(*values)


def sample_digest(values: Sequence[int] | bytes) -> str:
    """记录级摘要只覆盖规范小端样点字节（与编码方式无关）。"""
    if isinstance(values, (bytes, bytearray, memoryview)):
        raw = bytes(values)
    else:
        raw = canonical_samples(values)
    return sha256_hex(raw)


def readings_identity(core: str, rows: Iterable[tuple[int, Sequence[int] | bytes]]) -> str:
    """``readings_id`` 的独立实现：芯名 + NUL + 每行深度u32/点数u16/规范样点。"""
    digest = sha256(core.encode("ascii") + b"\0")
    for depth, samples in rows:
        if isinstance(samples, (bytes, bytearray, memoryview)):
            raw = bytes(samples)
            count = len(raw) // 2
        else:
            count = len(samples)
            raw = canonical_samples(samples)
        digest.update(Struct("<IH").pack(depth, count))
        digest.update(raw)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# 已知扫描内容的独立复算
# ---------------------------------------------------------------------------

def small_rows() -> list[tuple[int, list[int]]]:
    """两份完整小样卷共用的已知三行扫描内容。"""
    return [(depth, list(values)) for depth, values in SMALL_ROWS]


def transect_rows() -> list[tuple[int, list[int]]]:
    """按公布规则独立复算 96 行长测线内容。

    注意伪随机分支与固定分支的选择发生在列表推导的条件表达式中：只有
    ``index % 3 == 0`` 的行才调用共享的 ``Random(1907).choices``，因此
    随机流的调用次序与例卷生成器完全一致。
    """
    source = Random(TRANSECT_SEED)
    rows: list[tuple[int, list[int]]] = []
    for index in range(TRANSECT_ROW_COUNT):
        depth = TRANSECT_BASE_DEPTH + index * TRANSECT_DEPTH_STEP
        if index % 3 == 0:
            values = source.choices(range(65536), k=TRANSECT_POINTS)
        else:
            values = [index] * TRANSECT_POINTS
        rows.append((depth, values))
    return rows


def known_volume_specs() -> dict[str, dict[str, Any]]:
    """四个受检完整卷的独立期望构建规格（键与 /example 名称一致）。"""
    small = small_rows()
    transect = transect_rows()
    return {
        "historic": {
            "label": "旧版整卷（小样）", "core": SMALL_CORE, "version": VERSION_OLD,
            "encoding": "plain", "rows": small,
        },
        "sealed": {
            "label": "当前整卷（小样）", "core": SMALL_CORE, "version": VERSION_NEW,
            "encoding": "compressed", "rows": small,
        },
        "transect-old": {
            "label": "旧版长测线整卷", "core": TRANSECT_CORE, "version": VERSION_OLD,
            "encoding": "plain", "rows": transect,
        },
        "transect": {
            "label": "当前长测线整卷", "core": TRANSECT_CORE, "version": VERSION_NEW,
            "encoding": "compressed", "rows": transect,
        },
    }


# ---------------------------------------------------------------------------
# 独立封卷（按公开布局表重新实现，不调用被测 writer）
# ---------------------------------------------------------------------------

def _seal(data: bytes) -> bytes:
    return CHECK.pack(crc32_of(data))


def build_volume(core: str, version: int, encoding: str,
                 rows: Sequence[tuple[int, Sequence[int]]]) -> bytes:
    """按 PROJECT_SPEC 布局构建完整卷字节，目录由实际记录位置生成。"""
    if encoding not in ENCODING_ID:
        raise OracleError(f"unknown encoding {encoding!r}")
    kind = ENCODING_ID[encoding]
    name = core.encode("ascii")
    if not (1 <= len(name) <= MAX_NAME):
        raise OracleError("core name length out of range")
    if not 1 <= len(rows) <= MAX_ROWS:
        raise OracleError("row count out of range")
    if kind == COMPRESSED and version == VERSION_OLD:
        raise OracleError("v1 cannot carry compressed records")

    out = bytearray(HEADER.pack(MAGIC, version, len(name), len(rows)))
    out.extend(name)
    entries: list[tuple[int, int, int]] = []
    total_points = 0
    order_stop = 0
    for number, (depth, values) in enumerate(rows):
        count = len(values)
        if not (1 <= count <= MAX_POINTS) or depth < 0 or depth + count > MAX_DEPTH:
            raise OracleError(f"row {number} range violation")
        if depth < order_stop:
            raise OracleError(f"row {number} overlaps depth order")
        total_points += count
        if total_points > MAX_TOTAL:
            raise OracleError("total points budget")
        order_stop = depth + count
        samples = canonical_samples(values)
        stored = samples if kind == PLAIN else zlib_compress(samples)
        if not (1 <= len(stored) <= count * 2 + 64):
            raise OracleError(f"row {number} stored size violates bound")
        begin = len(out)
        frame_head = FRAME.pack(FRAME_TAG, depth, count, number, kind, len(stored))
        frame = frame_head + stored
        out.extend(frame)
        out.extend(_seal(frame))
        entries.append((number, begin, depth))

    catalog_head = INDEX_HEAD.pack(INDEX_TAG, len(entries))
    catalog = bytearray(catalog_head)
    for number, offset, depth in entries:
        catalog.extend(INDEX_ITEM.pack(number, offset, depth))
    out.extend(catalog)
    out.extend(_seal(bytes(catalog)))
    if len(out) > 4 * 1024 * 1024:
        raise OracleError("packet budget")
    return bytes(out)


def build_all_expected() -> dict[str, bytes]:
    return {name: build_volume(spec["core"], spec["version"], spec["encoding"], spec["rows"])
            for name, spec in known_volume_specs().items()}


# ---------------------------------------------------------------------------
# 独立严格解析（完整卷）——用于锚点坐标与字节跨度
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FrameLayout:
    number: int
    begin: int
    end: int                 # 记录 CRC 之后的位置
    depth: int
    count: int
    kind: int
    stored_len: int
    samples: bytes           # 解码后的规范小端样点
    sample_id: str

    def values(self, start: int, count: int) -> tuple[int, ...]:
        return unpack_from(f"<{count}H", self.samples, start * 2)


@dataclass(frozen=True)
class Layout:
    core: str
    version: int
    declared: int
    frames: tuple[FrameLayout, ...]
    index_offset: int
    total: int

    def frame(self, number: int) -> FrameLayout:
        return self.frames[number]


def _decode_strict(kind: int, stored: bytes, expected_size: int) -> bytes:
    if kind == PLAIN:
        if len(stored) != expected_size:
            raise OracleError("decoded_size")
        return stored
    stream = decompressobj()
    try:
        result = stream.decompress(stored, expected_size + 1)
    except Exception as exc:  # zlib.error
        raise OracleError("compressed_stream") from exc
    if len(result) != expected_size or not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise OracleError("compressed_boundary")
    return result


def parse_layout(data: bytes) -> Layout:
    """严格解析整卷并复核全部 CRC、编码边界与目录映射。"""
    if len(data) < HEADER.size:
        raise OracleError("header truncated")
    magic, version, name_len, declared = HEADER.unpack_from(data, 0)
    if magic != MAGIC:
        raise OracleError("magic")
    if version not in VERSIONS:
        raise OracleError("version")
    if not (1 <= name_len <= MAX_NAME and 1 <= declared <= MAX_ROWS):
        raise OracleError("header_shape")
    name_start = HEADER.size
    name_end = name_start + name_len
    if len(data) < name_end:
        raise OracleError("core truncated")
    core = bytes(data[name_start:name_end]).decode("ascii")
    pos = name_end
    frames: list[FrameLayout] = []
    expected_entries: list[tuple[int, int, int]] = []
    for number in range(declared):
        begin = pos
        if len(data) < pos + FRAME.size:
            raise OracleError(f"frame {number} header truncated")
        tag, depth, count, serial, kind, stored_len = FRAME.unpack_from(data, pos)
        if tag != FRAME_TAG or serial != number:
            raise OracleError(f"frame {number} header")
        if not (0 <= depth < MAX_DEPTH and 1 <= count <= MAX_POINTS
                and depth + count <= MAX_DEPTH):
            raise OracleError(f"frame {number} range")
        if kind not in (PLAIN, COMPRESSED) or (kind == COMPRESSED and version == VERSION_OLD):
            raise OracleError(f"frame {number} encoding")
        content_start = pos + FRAME.size
        crc_start = content_start + stored_len
        end = crc_start + CHECK.size
        if len(data) < end:
            raise OracleError(f"frame {number} body/crc truncated")
        stored = bytes(data[content_start:crc_start])
        want_crc, = CHECK.unpack_from(data, crc_start)
        if want_crc != crc32_of(data[begin:crc_start]):
            raise OracleError(f"frame {number} checksum")
        samples = _decode_strict(kind, stored, count * 2)
        frames.append(FrameLayout(number, begin, end, depth, count, kind,
                                 stored_len, samples, sample_digest(samples)))
        expected_entries.append((number, begin, depth))
        pos = end
    index_offset = pos
    if len(data) < pos + INDEX_HEAD.size:
        raise OracleError("catalog head truncated")
    ctag, ccount = INDEX_HEAD.unpack_from(data, pos)
    if ctag != INDEX_TAG or ccount != declared:
        raise OracleError("catalog header")
    entries_start = pos + INDEX_HEAD.size
    entries_end = entries_start + INDEX_ITEM.size * ccount
    if len(data) < entries_end + CHECK.size:
        raise OracleError("catalog body/crc truncated")
    entries = [INDEX_ITEM.unpack_from(data, entries_start + i * INDEX_ITEM.size)
               for i in range(ccount)]
    cat_crc, = CHECK.unpack_from(data, entries_end)
    if cat_crc != crc32_of(data[pos:entries_end]):
        raise OracleError("catalog checksum")
    if entries != expected_entries:
        raise OracleError("catalog mapping")
    if entries_end + CHECK.size != len(data):
        raise OracleError("trailing bytes")
    return Layout(core, version, declared, tuple(frames), index_offset, len(data))


# ---------------------------------------------------------------------------
# 前缀状态机模拟：逐个字节边界给出当时的可发布范围与诊断
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ExpectedIssue:
    code: str
    offset: int | None
    row: int | None


@dataclass(frozen=True)
class AcceptedFrame:
    number: int
    begin: int
    end: int
    depth: int
    count: int
    kind: int
    sample_id: str


@dataclass(frozen=True)
class PrefixExpectation:
    k: int
    header_parsed: bool
    version: int | None
    core: str | None
    declared_rows: int | None
    frames: tuple[AcceptedFrame, ...]
    complete: bool
    index_offset: int | None
    issue: ExpectedIssue | None

    @property
    def verified_rows(self) -> int:
        return len(self.frames)

    @property
    def verified_points(self) -> int:
        return sum(f.count for f in self.frames)

    def audit_issue_tuple(self) -> tuple[str, int | None, int | None] | None:
        if self.issue is None:
            return None
        return (self.issue.code, self.issue.offset, self.issue.row)


def _fail(k: int, *, code: str, offset: int | None, row: int | None,
          header_parsed: bool = False, version: int | None = None,
          core: str | None = None, declared_rows: int | None = None,
          frames: tuple[AcceptedFrame, ...] = (),
          index_offset: int | None = None) -> PrefixExpectation:
    return PrefixExpectation(
        k=k, header_parsed=header_parsed, version=version, core=core,
        declared_rows=declared_rows, frames=frames, complete=False,
        index_offset=index_offset, issue=ExpectedIssue(code, offset, row))


def simulate_prefix(prefix: bytes) -> PrefixExpectation:
    """模拟被测 ``audit`` 对 ``data[:k]`` 的逐前缀裁决（k=len(prefix)）。

    诊断的 code/offset/row 归属严格按公开响应约定与实现边界复现：记录阶段
    的故障由 ``read_frame`` 包装为带记录号 row；卷首与目录阶段 row=None。
    """
    k = len(prefix)

    # ---- 卷首 ----
    if k < HEADER.size:
        return _fail(k, code="truncated", offset=0, row=None)
    magic, version, name_len, declared = HEADER.unpack_from(prefix, 0)
    if magic != MAGIC:
        return _fail(k, code="magic", offset=0, row=None)
    if version not in VERSIONS:
        return _fail(k, code="version", offset=4, row=None)
    if not (1 <= name_len <= MAX_NAME or 1 <= declared <= MAX_ROWS):
        return _fail(k, code="header_shape", offset=5, row=None)
    name_start = HEADER.size
    name_end = name_start + name_len
    if k < name_end:
        # parse_header 在读取芯名时抛错，卷首对象未返回：服务凭单中
        # version/core/declared_rows 均为 None（卷首未解读成功）。
        return _fail(k, code="truncated", offset=name_start, row=None)
    try:
        core = bytes(prefix[name_start:name_end]).decode("ascii")
    except UnicodeDecodeError:
        return _fail(k, code="core", offset=HEADER.size, row=None)
    if not _valid_core(core):
        return _fail(k, code="core", offset=HEADER.size, row=None)

    header_kw = dict(header_parsed=True, version=version, core=core,
                     declared_rows=declared)
    pos = name_end
    accepted: list[AcceptedFrame] = []
    expected_catalog: list[tuple[int, int, int]] = []
    order_stop = 0
    total_points = 0

    # ---- 记录逐条推进：只有结构/校验/解码/上下文全部成立才入可信前缀 ----
    for number in range(declared):
        begin = pos
        if k < pos + FRAME.size:
            return _fail(k, code="truncated", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        tag, depth, count, serial, kind, stored_len = FRAME.unpack_from(prefix, pos)
        if tag != FRAME_TAG or serial != number:
            return _fail(k, code="frame_header", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if not (0 <= depth < MAX_DEPTH):
            return _fail(k, code="depth", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if not (1 <= count <= MAX_POINTS or depth + count > MAX_DEPTH):
            return _fail(k, code="sample_count", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if kind not in (PLAIN, COMPRESSED) or (kind == COMPRESSED and version == VERSION_OLD):
            return _fail(k, code="encoding", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if depth < order_stop:
            return _fail(k, code="depth_order", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if total_points + count > MAX_TOTAL:
            return _fail(k, code="volume_budget", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        if not (1 <= stored_len <= count * 2 + 64):
            return _fail(k, code="stored_size", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)

        content_start = pos + FRAME.size
        crc_start = content_start + stored_len
        if k < crc_start:
            # 存储内容或其读入位置不足：故障读入位置为内容起点
            return _fail(k, code="truncated", offset=content_start, row=number,
                         frames=tuple(accepted), **header_kw)
        stored = bytes(prefix[content_start:crc_start])
        end = crc_start + CHECK.size
        if k < end:
            # 记录尾 CRC 不完整：故障读入位置为 CRC 起点
            return _fail(k, code="truncated", offset=crc_start, row=number,
                         frames=tuple(accepted), **header_kw)
        want_crc, = CHECK.unpack_from(prefix, crc_start)
        if want_crc != crc32_of(prefix[begin:crc_start]):
            return _fail(k, code="frame_checksum", offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)
        try:
            canonical = _decode_strict(kind, stored, count * 2)
        except OracleError as exc:
            return _fail(k, code=str(exc), offset=begin, row=number,
                         frames=tuple(accepted), **header_kw)

        accepted.append(AcceptedFrame(
            number=number, begin=begin, end=end, depth=depth, count=count,
            kind=kind, sample_id=sample_digest(canonical)))
        expected_catalog.append((number, begin, depth))
        order_stop = depth + count
        total_points += count
        pos = end

    # ---- 卷尾目录：目录完整、映射一致且恰好 EOF 才判完整 ----
    cat_start = pos
    if k < cat_start + INDEX_HEAD.size:
        return _fail(k, code="truncated", offset=cat_start, row=None,
                     frames=tuple(accepted), **header_kw)
    ctag, ccount = INDEX_HEAD.unpack_from(prefix, cat_start)
    if ctag != INDEX_TAG or ccount != declared:
        return _fail(k, code="catalog_header", offset=cat_start, row=None,
                     frames=tuple(accepted), **header_kw)
    entries_start = cat_start + INDEX_HEAD.size
    entries_end = entries_start + INDEX_ITEM.size * ccount
    if k < entries_end:
        # 逐项读目录：首个读不全的条目起点即故障偏移
        fully = (k - entries_start) // INDEX_ITEM.size
        fail_offset = entries_start + INDEX_ITEM.size * fully
        return _fail(k, code="truncated", offset=fail_offset, row=None,
                     frames=tuple(accepted), **header_kw)
    entries = [INDEX_ITEM.unpack_from(prefix, entries_start + i * INDEX_ITEM.size)
               for i in range(ccount)]
    if k < entries_end + CHECK.size:
        return _fail(k, code="truncated", offset=entries_end, row=None,
                     frames=tuple(accepted), **header_kw)
    cat_crc, = CHECK.unpack_from(prefix, entries_end)
    if cat_crc != crc32_of(prefix[cat_start:entries_end]):
        return _fail(k, code="catalog_checksum", offset=cat_start, row=None,
                     frames=tuple(accepted), **header_kw)
    if entries != expected_catalog:
        return _fail(k, code="catalog_mapping", offset=cat_start, row=None,
                     frames=tuple(accepted), **header_kw)
    final_end = entries_end + CHECK.size
    if k != final_end:
        return _fail(k, code="trailing_bytes", offset=final_end, row=None,
                     frames=tuple(accepted), **header_kw)
    return PrefixExpectation(
        k=k, header_parsed=True, version=version, core=core, declared_rows=declared,
        frames=tuple(accepted), complete=True, index_offset=cat_start, issue=None)


def _valid_core(name: str) -> bool:
    import re
    return re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,31}", name) is not None


# ---------------------------------------------------------------------------
# 覆盖投影（独立复算 depth_runs 的邻接合并/空档保留规则）
# ---------------------------------------------------------------------------

def prefix_coverage(expectation: PrefixExpectation) -> dict[str, Any]:
    """与服务 audit 的 coverage 字段同构（beyond_unknown 取裁决完整位）。"""
    spans: list[dict[str, int | str]] = []
    stop = 0
    for frame in expectation.frames:
        if frame.depth != stop:
            spans.append({"kind": "gap", "start": stop, "stop": frame.depth})
        if spans and spans[-1]["kind"] == "observed":
            spans[-1]["stop"] = frame.depth + frame.count
        else:
            spans.append({"kind": "observed", "start": frame.depth,
                          "stop": frame.depth + frame.count})
        stop = frame.depth + frame.count
    return {"segments": spans, "observed_through": stop,
            "beyond_unknown": not expectation.complete}


# ---------------------------------------------------------------------------
# 期望清单（供人工/外部复核与报告嵌入）
# ---------------------------------------------------------------------------

def prefix_outcome_histogram(data: bytes) -> dict[str, int]:
    """统计一个完整卷所有字节前缀的预期裁决类别分布。"""
    histogram: dict[str, int] = {}
    for k in range(len(data) + 1):
        exp = simulate_prefix(data[:k])
        if exp.complete:
            key = "complete"
        else:
            key = f"rows={exp.verified_rows}:{exp.issue.code}@{exp.issue.offset}"
        histogram[key] = histogram.get(key, 0) + 1
    return dict(sorted(histogram.items()))


def anchor_expectations(expected_bytes: dict[str, bytes]) -> list[dict[str, Any]]:
    layouts = {name: parse_layout(data) for name, data in expected_bytes.items()}
    specs = known_volume_specs()
    out: list[dict[str, Any]] = []
    for volume, row, start, count, note in ANCHORS:
        layout = layouts[volume]
        frame = layout.frame(row)
        values = specs[volume]["rows"][row][1]
        expected_values = list(values[start:start + count])
        out.append({
            "volume": volume, "note": note, "row": row, "start": start,
            "count": count, "samples": expected_values,
            "depth_start": frame.depth + start,
            "depth_stop": frame.depth + start + count,
            "byte_span": [frame.begin, frame.end],
            "sample_id": frame.sample_id,
            "volume_sha256": sha256_hex(expected_bytes[volume]),
        })
    return out


def manifest() -> dict[str, Any]:
    expected = build_all_expected()
    result: dict[str, Any] = {
        "format": {
            "magic": MAGIC.decode(), "frame_tag": FRAME_TAG.decode(),
            "index_tag": INDEX_TAG.decode(),
            "header_size": HEADER.size, "frame_head_size": FRAME.size,
            "index_head_size": INDEX_HEAD.size, "index_item_size": INDEX_ITEM.size,
            "check_size": CHECK.size, "versions": list(VERSIONS),
            "encoding": {"plain": PLAIN, "compressed": COMPRESSED},
        },
        "known_content": {
            "small_core": SMALL_CORE,
            "small_rows": [{"depth": d, "count": len(v), "first": v[:8],
                             "last": v[-8:]} for d, v in small_rows()],
            "transect": {"rows": TRANSECT_ROW_COUNT, "points_per_row": TRANSECT_POINTS,
                         "base_depth": TRANSECT_BASE_DEPTH, "depth_step": TRANSECT_DEPTH_STEP,
                         "prng_seed": TRANSECT_SEED,
                         "row0_first8": transect_rows()[0][1][:8]},
        },
        "volumes": {},
        "anchors": anchor_expectations(expected),
        "prefix_histograms": {name: prefix_outcome_histogram(data)
                              for name, data in expected.items()
                              if name in ("historic", "sealed")},
    }
    for name, data in expected.items():
        layout = parse_layout(data)
        spec = known_volume_specs()[name]
        result["volumes"][name] = {
            "label": spec["label"], "bytes": len(data),
            "sha256": sha256_hex(data),
            "core": layout.core, "version": layout.version,
            "encoding": spec["encoding"], "rows": layout.declared,
            "verified_points": sum(f.count for f in layout.frames),
            "index_offset": layout.index_offset,
            "readings_id": readings_identity(layout.core,
                                             [(f.depth, f.samples) for f in layout.frames]),
            "first_frame_span": [layout.frames[0].begin, layout.frames[0].end],
            "last_frame_span": [layout.frames[-1].begin, layout.frames[-1].end],
        }
    return result


def main() -> None:
    print(json.dumps(manifest(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
