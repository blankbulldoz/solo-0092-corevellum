def spans_from_intervals(intervals):
    """把已排序、互不重叠的 ``(depth, stop)`` 区间投影成 observed/gap 段。

    坐标与卷内约定一致：深度为左闭右开的样点位置；首段之前从 0 计空档，
    相邻区间（depth == 上一段 stop）并入同一段 observed，区间之间的间隔保留为 gap。
    """
    spans = []
    stop = 0
    for depth, end in intervals:
        if depth != stop:
            spans.append({"kind": "gap", "start": stop, "stop": depth})
        if spans and spans[-1]["kind"] == "observed":
            spans[-1]["stop"] = end
        else:
            spans.append({"kind": "observed", "start": depth, "stop": end})
        stop = end
    return spans, stop


def spans_from_rows(rows):
    return spans_from_intervals([(row.depth, row.stop) for row in rows])


def depth_runs(verdict):
    spans, observed_through = spans_from_rows([frame.row for frame in verdict.frames])
    return {"segments": spans, "observed_through": observed_through,
            "beyond_unknown": not verdict.complete}
