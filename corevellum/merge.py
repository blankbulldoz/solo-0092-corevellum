"""两个班次同芯卷的位置级合卷。

物理深度约定与选读一致：一条记录声明首样点深度 ``row.depth``，行内第 ``k`` 个
样点位于物理深度 ``row.depth + k``，区间左闭右开。两侧卷都必须是同芯且通过整卷
核验（目录与卷尾完整）的封卷。

合卷扫描按两侧已排序、互不重叠的记录区间做边界归并：

* 同一物理深度两侧样点相等：交叠去重，成品中只保留一份；
* 同一物理深度两侧样点不等：登记冲突深度与双方取值，合卷不可交付；
* 仅一侧覆盖的深度按原值保留；记录之间的间隔以输出行边界保留为空档。

本模块只做纯计算，不持有请求间状态；HTTP 层在完整规划后才调用 writer 生成附件。
"""
from dataclasses import dataclass
from struct import unpack_from

from .coverage import spans_from_intervals
from .errors import ArchiveError
from .samples import ScanRow

MAX_REPORT_CONFLICTS = 100


@dataclass(frozen=True)
class MergeConflict:
    depth: int
    left: int
    right: int


@dataclass(frozen=True)
class OverlapSpan:
    start: int
    stop: int
    points: int


@dataclass(frozen=True)
class MergePlan:
    core: str
    left_id: str
    right_id: str
    complete_inputs: bool
    mergeable: bool
    conflicts: tuple
    overlaps: tuple
    segments: list
    observed_through: int
    rows: tuple
    row_reports: tuple
    points: int
    left_points: int
    right_points: int
    overlap_points: int
    dedup_points: int

    def conflict_view(self, limit=MAX_REPORT_CONFLICTS):
        items = [{"depth": c.depth, "left": c.left, "right": c.right}
                 for c in self.conflicts[:limit]]
        return {"conflicts": items, "conflict_count": len(self.conflicts),
                "conflicts_truncated": len(self.conflicts) > limit,
                "conflict_depths": [c.depth for c in self.conflicts[:limit]]}

    def report(self):
        return {
            "schema": 1,
            "core": self.core,
            "left_id": self.left_id,
            "right_id": self.right_id,
            "complete_inputs": self.complete_inputs,
            "mergeable": self.mergeable,
            "points": self.points,
            "left_points": self.left_points,
            "right_points": self.right_points,
            "overlap_points": self.overlap_points,
            "dedup_points": self.dedup_points,
            **self.conflict_view(),
            "overlaps": [{"start": o.start, "stop": o.stop, "points": o.points}
                         for o in self.overlaps],
            "coverage": {"segments": self.segments,
                         "observed_through": self.observed_through,
                         "beyond_unknown": False},
            "rows": list(self.row_reports),
        }

    def delivery_details(self):
        """合卷被拒绝时放进错误信封 details 的业务诊断。"""
        return {"mergeable": False, "reason": "conflict", "core": self.core,
                "left_id": self.left_id, "right_id": self.right_id,
                "overlaps": [{"start": o.start, "stop": o.stop, "points": o.points}
                             for o in self.overlaps],
                **self.conflict_view()}


def _u16(samples: bytes, byte_offset: int) -> int:
    return unpack_from("<H", samples, byte_offset)[0]


def _require_sealed(left, right):
    if left.header is None:
        raise left.issue or ArchiveError("magic", 0)
    if right.header is None:
        raise right.issue or ArchiveError("magic", 0)
    if left.header.core != right.header.core:
        raise ArchiveError("different_core")
    if not left.complete:
        raise ArchiveError("incomplete_volume", details={
            "side": "left", "volume_id": left.volume_id,
            "issue": left.issue.report() if left.issue else None})
    if not right.complete:
        raise ArchiveError("incomplete_volume", details={
            "side": "right", "volume_id": right.volume_id,
            "issue": right.issue.report() if right.issue else None})


def build_merge_plan(left, right):
    """规划两份已核验卷的合卷。冲突不抛异常，由调用方决定是否交付。"""
    _require_sealed(left, right)
    core = left.header.core
    lrows = [frame.row for frame in left.frames]
    rrows = [frame.row for frame in right.frames]
    left_points = sum(row.count for row in lrows)
    right_points = sum(row.count for row in rrows)

    conflicts = []
    overlaps = []
    output_rows = []          # 无冲突时可直接交给 writer 的 ScanRow
    row_reports = []          # 每个并集连续覆盖段的台账
    union_intervals = []      # (start, stop)，覆盖投影以此为准

    buffer = bytearray()      # 当前连续段的规范样点字节
    run_start = None
    run_stop = None
    sources = {"left": 0, "right": 0, "overlap": 0}

    points = 0
    overlap_points = 0
    dedup_points = 0

    li = ri = 0
    at = min(lrows[0].depth, rrows[0].depth)
    infinity = 1 << 62

    def close_run(stop):
        if run_start is None:
            return
        union_intervals.append((run_start, stop))
        row_reports.append({"depth": run_start, "stop": stop,
                            "points": stop - run_start, "sources": dict(sources)})
        if buffer:
            output_rows.append(ScanRow(run_start, len(buffer) // 2, bytes(buffer)))

    while li < len(lrows) or ri < len(rrows):
        while li < len(lrows) and lrows[li].stop <= at:
            li += 1
        while ri < len(rrows) and rrows[ri].stop <= at:
            ri += 1
        lrow = lrows[li] if li < len(lrows) else None
        rrow = rrows[ri] if ri < len(rrows) else None

        nxt = infinity
        l_active = False
        r_active = False
        if lrow is not None:
            l_active = lrow.depth <= at < lrow.stop
            nxt = min(nxt, lrow.stop if l_active else lrow.depth)
        if rrow is not None:
            r_active = rrow.depth <= at < rrow.stop
            nxt = min(nxt, rrow.stop if r_active else rrow.depth)

        length = nxt - at
        if length <= 0:  # 防御性避免任何边界异常导致死循环
            at += 1
            continue

        if not l_active and not r_active:
            # 两侧记录之间的空档：结束当前连续覆盖段，空档由输出行边界保留。
            close_run(at)
            buffer.clear()
            run_start = None
            run_stop = None
            sources = {"left": 0, "right": 0, "overlap": 0}
            at = nxt
            continue

        if run_start is None:
            run_start = at
        run_stop = nxt

        if l_active and r_active:
            lo_l = at - lrow.depth
            hi_l = nxt - lrow.depth
            lo_r = at - rrow.depth
            hi_r = nxt - rrow.depth
            lb = lrow.samples[lo_l * 2:hi_l * 2]
            rb = rrow.samples[lo_r * 2:hi_r * 2]
            overlap_points += length
            points += length  # 交叠位置在并集中只计一次
            sources["overlap"] += length
            if lb == rb:
                buffer.extend(lb)  # 规范小端字节两侧相同，去重保留一份
                dedup_points += length
                if overlaps and overlaps[-1].stop == at:
                    overlaps[-1] = OverlapSpan(overlaps[-1].start, nxt,
                                               overlaps[-1].points + length)
                else:
                    overlaps.append(OverlapSpan(at, nxt, length))
            else:
                # 快路径未中：逐深度定位所有冲突，便于交接时指明深度。
                for k in range(length):
                    depth = at + k
                    lv = _u16(lrow.samples, (lo_l + k) * 2)
                    rv = _u16(rrow.samples, (lo_r + k) * 2)
                    if lv != rv:
                        conflicts.append(MergeConflict(depth, lv, rv))
                # 冲突段取值有歧义，不拼入成品字节；本次规划不可交付。
        elif l_active:
            buffer.extend(lrow.samples[(at - lrow.depth) * 2:(nxt - lrow.depth) * 2])
            sources["left"] += length
            points += length
        else:
            buffer.extend(rrow.samples[(at - rrow.depth) * 2:(nxt - rrow.depth) * 2])
            sources["right"] += length
            points += length

        at = nxt

    close_run(run_stop if run_stop is not None else at)

    mergeable = not conflicts
    spans, observed_through = spans_from_intervals(union_intervals)

    return MergePlan(
        core=core, left_id=left.volume_id, right_id=right.volume_id,
        complete_inputs=True, mergeable=mergeable,
        conflicts=tuple(conflicts), overlaps=tuple(overlaps),
        segments=spans, observed_through=observed_through,
        rows=tuple(output_rows) if mergeable else (),
        row_reports=tuple(row_reports),
        points=points, left_points=left_points, right_points=right_points,
        overlap_points=overlap_points, dedup_points=dedup_points)


def merge_attachment(left, right, version=2, encoding="plain"):
    """规划并在无冲突时生成合卷字节；冲突/未封卷以 ArchiveError 拒绝交付。"""
    from .writer import write_volume

    plan = build_merge_plan(left, right)
    if not plan.mergeable:
        raise ArchiveError("merge_conflict", details=plan.delivery_details())
    return write_volume(plan.core, version, encoding, list(plan.rows))
