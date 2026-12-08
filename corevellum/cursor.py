from .errors import ArchiveError


class Cursor:
    def __init__(self, data):
        self.data = memoryview(data)
        self.position = 0

    def take(self, size):
        start = self.position
        end = start + size
        if end > len(self.data):
            raise ArchiveError("truncated", start)
        self.position = end
        return self.data[start:end]

    def unpack(self, layout):
        return layout.unpack(self.take(layout.size))

    def finished(self):
        return self.position == len(self.data)
