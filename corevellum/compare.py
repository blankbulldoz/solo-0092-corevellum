from .errors import ArchiveError
from .identity import row_identity

MODES = ("row", "depth")


def compare(left, right, mode="depth"):
    if left.header is None or right.header is None or left.header.core != right.header.core:
        raise ArchiveError("different_core")
    if not isinstance(mode, str) or mode not in MODES:
        raise ArchiveError("compare_mode")
    if mode == "row":
        return _row_report(left, right)
    return _depth_report(left, right)


def _base(left, right, mode):
    return {"core": left.header.core, "mode": mode,
            "left_id": left.volume_id, "right_id": right.volume_id,
            "complete_inputs": left.complete and right.complete}


def _row_report(left, right):
    """Pair records by start depth, preserving row-cut changes as before."""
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
    return {**_base(left, right, "row"), "rows": results}


def _depth_report(left, right):
    """Compare verified sample values at physical depth, independent of row cuts.

    Record boundaries of both sides are swept together into elementary depth
    ranges. A range covered on both sides is compared point by point, and only
    differing samples produce changed runs; changed runs report their first and
    last differing depth plus the count of differing points. A range covered on
    one side only is a definite omission when the other volume is complete, and
    is otherwise only unconfirmed.
    """
    left_spans = _spans(left)
    right_spans = _spans(right)
    edges = sorted({edge for span in left_spans + right_spans
                    for edge in (span[0], span[1])})
    pieces = []
    left_index = right_index = 0
    for start, stop in zip(edges, edges[1:]):
        while left_index < len(left_spans) and left_spans[left_index][1] <= start:
            left_index += 1
        while right_index < len(right_spans) and right_spans[right_index][1] <= start:
            right_index += 1
        left_span = _covering(left_spans, left_index, start)
        right_span = _covering(right_spans, right_index, start)
        if left_span is not None and right_span is not None:
            pieces.extend(_value_pieces(start, stop, left_span[2], right_span[2]))
        elif left_span is not None:
            pieces.append(_piece(start, stop,
                                 "left_only" if right.complete else "right_unconfirmed"))
        elif right_span is not None:
            pieces.append(_piece(start, stop,
                                 "right_only" if left.complete else "left_unconfirmed"))
    return {**_base(left, right, "depth"), "segments": _merge(pieces)}


def _spans(verdict):
    return [(frame.row.depth, frame.row.stop, frame.row) for frame in verdict.frames]


def _covering(spans, index, depth):
    if index < len(spans) and spans[index][0] <= depth < spans[index][1]:
        return spans[index]
    return None


def _piece(start, stop, status, first_change=None, last_change=None, changed=None):
    both = status in ("same", "changed")
    left_covered = both or status in ("left_only", "right_unconfirmed")
    right_covered = both or status in ("right_only", "left_unconfirmed")
    piece = {"start": start, "stop": stop, "status": status,
             "left_points": stop - start if left_covered else 0,
             "right_points": stop - start if right_covered else 0}
    if first_change is not None:
        piece["first_change"] = first_change
        piece["last_change"] = last_change
        piece["changed_points"] = changed
    return piece


def _value_pieces(start, stop, left_row, right_row):
    """Split a depth range covered by both sides into same and changed runs."""
    left = memoryview(left_row.samples)[2 * (start - left_row.depth):2 * (stop - left_row.depth)]
    right = memoryview(right_row.samples)[2 * (start - right_row.depth):2 * (stop - right_row.depth)]
    count = stop - start
    if left == right:
        return [_piece(start, stop, "same")]
    pieces = []
    block = 512
    for at in range(0, count, block):
        end = min(at + block, count)
        if left[2 * at:2 * end] == right[2 * at:2 * end]:
            pieces.append(_piece(start + at, start + end, "same"))
        else:
            pieces.extend(_run_pieces(left, right, at, end, start))
    return pieces


def _run_pieces(left, right, at, end, start):
    """Emit minimal same/changed runs for one differing block."""
    pieces = []
    run_at = at
    run_status = _sample_status(left, right, at)
    for offset in range(at + 1, end):
        status = _sample_status(left, right, offset)
        if status != run_status:
            pieces.append(_value_run(start + run_at, start + offset, run_status))
            run_at, run_status = offset, status
    pieces.append(_value_run(start + run_at, start + end, run_status))
    return pieces


def _value_run(start, stop, status):
    if status == "changed":
        return _piece(start, stop, status, start, stop - 1, stop - start)
    return _piece(start, stop, status)


def _sample_status(left, right, offset):
    return "same" if left[2 * offset:2 * offset + 2] == right[2 * offset:2 * offset + 2] else "changed"


def _merge(pieces):
    merged = []
    for piece in sorted(pieces, key=lambda item: item["start"]):
        previous = merged[-1] if merged else None
        if previous is not None and previous["stop"] == piece["start"] \
                and previous["status"] == piece["status"]:
            previous["stop"] = piece["stop"]
            previous["left_points"] += piece["left_points"]
            previous["right_points"] += piece["right_points"]
            if "changed_points" in piece:
                previous["changed_points"] = previous.get("changed_points", 0) + piece["changed_points"]
                previous["first_change"] = min(previous.get("first_change", piece["first_change"]),
                                               piece["first_change"])
                previous["last_change"] = max(previous.get("last_change", piece["last_change"]),
                                              piece["last_change"])
        else:
            merged.append(dict(piece))
    return merged
