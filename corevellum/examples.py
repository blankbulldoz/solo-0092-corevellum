from functools import lru_cache
from random import Random

from .audit import audit
from .errors import ArchiveError
from .samples import from_values
from .writer import write_volume


def example_rows(workload=False):
    if not workload:
        return [from_values(12, list(range(32))), from_values(44, [1200] * 64),
                from_values(160, [0, 0, 18, 1200, 65535] * 10)]
    source = Random(1907)
    return [from_values(17 + index * 4101,
                        [index] * 4096 if index % 3 else source.choices(range(65536), k=4096))
            for index in range(96)]


EXAMPLES = {"historic": "旧版整卷", "sealed": "当前整卷", "altered": "同芯测值已变整卷",
            "short": "末条记录截断", "transect": "长测线", "transect-old": "长测线旧版"}


@lru_cache(maxsize=len(EXAMPLES))
def example(name):
    if name not in EXAMPLES:
        raise ArchiveError("sample_name")
    historic = name in {"historic", "transect-old"}
    rows = example_rows(name in {"transect", "transect-old"})
    if name == "altered":
        # Same core name and same row layout, one reading changed: a complete
        # volume whose canonical readings no longer match the sealed receipt.
        changed = rows[-1]
        last = list(changed.values(0, changed.count))
        last[-1] = (last[-1] + 1) % 65536
        rows = rows[:-1] + [from_values(changed.depth, last)]
    data = write_volume("QV-17", 1 if historic else 2, "plain" if historic else "compressed", rows)
    if name == "short":
        last = audit(data).frames[-1]
        return data[:last.end - 2]
    return data
