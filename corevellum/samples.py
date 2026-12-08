from dataclasses import dataclass
from struct import pack, unpack

from .errors import ArchiveError
from .limits import MAX_DEPTH, MAX_POINTS


@dataclass(frozen=True)
class ScanRow:
    depth: int
    count: int
    samples: bytes

    @property
    def stop(self):
        return self.depth + self.count

    def values(self, start, stop):
        return unpack(f"<{stop - start}H", self.samples[start * 2:stop * 2])


def check_range(depth, count):
    if type(depth) is not int or not 0 <= depth < MAX_DEPTH:
        raise ArchiveError("depth")
    if not 1 <= count <= MAX_POINTS or depth + count > MAX_DEPTH:
        raise ArchiveError("sample_count")


def from_values(depth, values):
    if not isinstance(values, list):
        raise ArchiveError("samples")
    count = len(values)
    check_range(depth, count)
    if any(type(value) is not int or not 0 <= value <= 65535 for value in values):
        raise ArchiveError("samples")
    return ScanRow(depth, count, pack(f"<{count}H", *values))
