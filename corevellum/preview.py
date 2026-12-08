from .errors import ArchiveError
from .limits import MAX_PREVIEW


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
