from .errors import ArchiveError
from .identity import row_identity


def compare(left, right):
    if left.header is None or right.header is None or left.header.core != right.header.core:
        raise ArchiveError("different_core")
    old = {frame.row.depth: frame.row for frame in left.frames}
    new = {frame.row.depth: frame.row for frame in right.frames}
    results = []
    for depth in sorted(old.keys() | new.keys()):
        a, b = old.get(depth), new.get(depth)
        if a is None:
            status = "right_only" if left.complete else "left_unconfirmed"
        elif b is None:
            status = "left_only" if right.complete else "right_unconfirmed"
        else:
            status = "same" if a == b else "changed"
        results.append({"depth": depth, "status": status,
                        "left": None if a is None else [a.count, row_identity(a)],
                        "right": None if b is None else [b.count, row_identity(b)]})
    return {"core": left.header.core, "left_id": left.volume_id, "right_id": right.volume_id,
            "complete_inputs": left.complete and right.complete, "rows": results}
