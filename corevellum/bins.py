"""Absolute-depth bin summaries for external reading tools.

A bin report partitions a requested absolute depth half-open range
``[start, end)`` into consecutive bins of the requested nominal ``width``
(the range origin anchors the grid, so the final bin may be shorter).

Every depth point in the range belongs to exactly one of three mutually
exclusive states derived from the same verified prefix as the audit and
coverage views:

* ``observed`` -- a sample inside a verified frame; its intensity feeds
  the bin's verified sample count and min/max;
* ``gap`` -- a known unrecorded interval inside the verified prefix
  (leading or inter-record gaps, plus the fully verified volume's tail);
* ``unknown`` -- depths after the verified prefix tail when the volume did
  not pass whole-volume verification (the truncated last record and
  everything after the published prefix stays pending).

Bins made entirely of gap or unknown points keep their interval and
coverage state but carry ``min``/``max`` of ``None``.
"""
import csv
import io

from .coverage import depth_runs
from .errors import ArchiveError
from .limits import MAX_DEPTH

BIN_SCHEMA = 1
MAX_BINS = 20_000

# Fixed ordering for ``coverage_kinds``; the single label is one of these
# or ``mixed`` when a bin crosses two or three coverage states.
KIND_ORDER = ("observed", "gap", "unknown")


def _depth_value(args, names):
    for name in names:
        value = args.get(name)
        if value is None:
            continue
        if not 1 <= len(value) <= 10 or not value.isascii() or not value.isdecimal():
            raise ArchiveError("query")
        return int(value)
    raise ArchiveError("bin_range")


def parse_bin_range(args):
    """Parse and validate ``start``/``end``/``width`` query parameters."""
    start = _depth_value(args, ("start",))
    end = _depth_value(args, ("end", "stop"))
    width = _depth_value(args, ("width", "bin_width"))
    if not (0 <= start < end <= MAX_DEPTH) or width < 1 or width > MAX_DEPTH:
        raise ArchiveError("bin_range")
    if (end - start + width - 1) // width > MAX_BINS:
        raise ArchiveError("bin_range")
    return start, end, width


def _overlap(bins, field, start, width, interval_start, interval_end,
             sample_fn=None):
    """Add the overlap of ``[interval_start, interval_end)`` with each bin.

    Bin starts lie on the ``start``-anchored width grid; the final bin stop
    is clipped to the requested range end. ``field`` names the point-count
    counter to increment; when ``field`` is ``None`` the overlap is treated
    as verified samples and ``sample_fn(a, b)`` returns the intensity
    tuple for the frame-relative slice ``[a, b)``. Returns points covered.
    """
    range_end = bins[-1]["stop"]
    if interval_end <= start or interval_start >= range_end:
        return 0
    first = (max(interval_start, start) - start) // width
    k = max(0, first)
    covered = 0
    while k < len(bins):
        item = bins[k]
        if item["start"] >= interval_end:
            break
        lo = max(interval_start, item["start"])
        hi = min(interval_end, item["stop"])
        if lo < hi:
            length = hi - lo
            if field is None:
                item["sample_points"] += length
                values = sample_fn(lo - interval_start, hi - interval_start)
                low = min(values)
                high = max(values)
                if item["min"] is None or low < item["min"]:
                    item["min"] = low
                if item["max"] is None or high > item["max"]:
                    item["max"] = high
            else:
                item[field] += length
            covered += length
        k += 1
    return covered


def bins_report(verdict, start, end, width):
    """Build the machine-readable bin report for one verified verdict."""
    count = (end - start + width - 1) // width
    bins = [
        {"index": index,
         "start": start + index * width,
         "stop": min(start + (index + 1) * width, end),
         "width": min(width, end - (start + index * width)),
         "sample_points": 0,
         "gap_points": 0,
         "unknown_points": 0,
         "min": None,
         "max": None}
        for index in range(count)
    ]

    sample_total = 0
    for frame in verdict.frames:
        row = frame.row
        frame_start, frame_stop = row.depth, row.stop
        if frame_stop <= start or frame_start >= end:
            continue
        # Intensities map one-to-one onto absolute depth offsets from the
        # record's declared physical depth (the preview mapping is identical).
        sample_total += _overlap(
            bins, None, start, width, frame_start, frame_stop,
            lambda a, b, row=row: row.values(a, b))

    coverage = depth_runs(verdict)
    gap_total = 0
    for segment in coverage["segments"]:
        if segment["kind"] != "gap":
            continue
        gap_total += _overlap(
            bins, "gap_points", start, width,
            segment["start"], segment["stop"])

    unknown_total = 0
    if coverage["beyond_unknown"]:
        # The verified prefix tail is observed_through; everything after it
        # stays pending, including a damaged last record's declared region.
        unknown_total += _overlap(
            bins, "unknown_points", start, width,
            coverage["observed_through"], end)

    point_fields = {"observed": "sample_points", "gap": "gap_points",
                    "unknown": "unknown_points"}
    for bin_item in bins:
        kinds = [kind for kind in KIND_ORDER
                 if bin_item[point_fields[kind]]]
        bin_item["coverage_kinds"] = kinds
        bin_item["coverage"] = kinds[0] if len(kinds) == 1 else "mixed"

    return {
        "schema": BIN_SCHEMA,
        "type": "depth_bins",
        "volume_id": verdict.volume_id,
        "core": verdict.header.core if verdict.header else None,
        "version": verdict.header.version if verdict.header else None,
        "complete": verdict.complete,
        "issue": verdict.issue.report() if verdict.issue else None,
        "range": {"start": start, "end": end},
        "width": width,
        "alignment": "range_start",
        "bin_count": len(bins),
        "partial_last": bins[-1]["width"] < width if bins else False,
        "depth_points": end - start,
        "sample_points": sample_total,
        "gap_points": gap_total,
        "unknown_points": unknown_total,
        "coverage": coverage,
        "bins": bins,
    }


CSV_COLUMNS = ("volume_id", "core", "index", "start", "stop", "width",
               "sample_points", "gap_points", "unknown_points", "min", "max",
               "coverage", "coverage_kinds")


def bins_csv(report):
    """Serialize a bin report as flat UTF-8 CSV with one row per bin.

    Every row repeats the bound ``volume_id`` and core name so a downloaded
    export is self-identifying and can never be mistaken for another volume.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for bin_item in report["bins"]:
        writer.writerow([
            report["volume_id"], report["core"] or "", bin_item["index"],
            bin_item["start"], bin_item["stop"], bin_item["width"],
            bin_item["sample_points"], bin_item["gap_points"],
            bin_item["unknown_points"],
            "" if bin_item["min"] is None else bin_item["min"],
            "" if bin_item["max"] is None else bin_item["max"],
            bin_item["coverage"], "|".join(bin_item["coverage_kinds"]),
        ])
    return buffer.getvalue().encode("utf-8")


def export_filename(report, extension):
    core = report.get("core") or "volume"
    depth_range = report["range"]
    return (f"corevellum-bins-{core}-{depth_range['start']}-"
            f"{depth_range['end']}-w{report['width']}.{extension}")
