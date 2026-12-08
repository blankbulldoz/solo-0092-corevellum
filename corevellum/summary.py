from .coverage import depth_runs
from .identity import row_identity
from .layout import PLAIN
from .receipt import receipt


def summarize(verdict):
    return {"receipt": receipt(verdict), "coverage": depth_runs(verdict), "rows": [
        {"number": frame.number, "start": frame.row.depth, "stop": frame.row.stop,
         "points": frame.row.count, "offset": frame.begin, "end": frame.end,
         "encoding": "plain" if frame.encoding == PLAIN else "compressed",
         "sample_id": row_identity(frame.row)} for frame in verdict.frames
    ]}
