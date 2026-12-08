from .errors import ArchiveError
from .layout import VERSIONS
from .limits import MAX_DEPTH, MAX_PREVIEW
from .samples import ScanRow, check_range
from .writer import write_volume


def preview(verdict, number, start, count):
    if not 0 <= number < len(verdict.frames):
        raise ArchiveError("unverified_row", row=number)
    frame = verdict.frames[number]
    row = frame.row
    if not 0 <= start < row.count or not 1 <= count <= min(MAX_PREVIEW, row.count - start):
        raise ArchiveError("window", row=number)
    return {"row": number, "start": row.depth + start, "stop": row.depth + start + count,
            "byte_span": [frame.begin, frame.end], "samples": row.values(start, start + count),
            "volume_id": verdict.volume_id}


def slice_rows(verdict, start, stop):
    """按绝对深度 [start, stop) 投影已核实记录，逐点保留原值与原深度。

    区间触及已核实前缀之后的未知深度时拒绝；区间内没有任何样点时拒绝。
    返回 (投影行列表, 命中的源记录号列表)，行之间的空档由绝对深度天然保留。
    """
    if type(start) is not int or type(stop) is not int or not 0 <= start < stop <= MAX_DEPTH:
        raise ArchiveError("window")
    if verdict.header is None:
        raise verdict.issue or ArchiveError("incomplete_volume")
    known_through = verdict.frames[-1].row.stop if verdict.frames else 0
    if not verdict.complete and stop > known_through:
        raise ArchiveError("unknown_depth", detail={"start": start, "stop": stop,
                                                    "known_through": known_through})
    rows = []
    source_rows = []
    for frame in verdict.frames:
        row = frame.row
        if row.stop <= start or row.depth >= stop:
            continue
        clip_start = max(start, row.depth)
        clip_stop = min(stop, row.stop)
        offset = clip_start - row.depth
        samples = row.samples[offset * 2:(clip_stop - row.depth) * 2]
        rows.append(ScanRow(clip_start, clip_stop - clip_start, samples))
        source_rows.append(frame.number)
    if not rows:
        raise ArchiveError("window", detail={"start": start, "stop": stop})
    return rows, source_rows


def slice_volume(verdict, start, stop, version=2, encoding="plain"):
    """在完整生成并封存后才交给 HTTP 层的复测卷。"""
    if type(version) is not int or version not in VERSIONS:
        raise ArchiveError("version")
    rows, source_rows = slice_rows(verdict, start, stop)
    data = write_volume(verdict.header.core, version, encoding, rows)
    return data, rows, source_rows
