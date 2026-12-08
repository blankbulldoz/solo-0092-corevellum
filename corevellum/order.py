from .errors import ArchiveError
from .limits import MAX_TOTAL


class ScanOrder:
    def __init__(self):
        self.stop = 0
        self.total = 0

    def check(self, depth, count):
        if depth < self.stop:
            raise ArchiveError("depth_order")
        if self.total + count > MAX_TOTAL:
            raise ArchiveError("volume_budget")

    def accept(self, depth, count):
        self.stop = depth + count
        self.total += count
