def depth_runs(verdict):
    spans = []
    stop = 0
    for frame in verdict.frames:
        row = frame.row
        if row.depth != stop:
            spans.append({"kind": "gap", "start": stop, "stop": row.depth})
        if spans and spans[-1]["kind"] == "observed":
            spans[-1]["stop"] = row.stop
        else:
            spans.append({"kind": "observed", "start": row.depth, "stop": row.stop})
        stop = row.stop
    return {"segments": spans, "observed_through": stop, "beyond_unknown": not verdict.complete}
