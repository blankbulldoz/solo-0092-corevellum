from .errors import ArchiveError
from .writer import write_volume


def convert(verdict, version, encoding):
    if not verdict.complete:
        raise ArchiveError("incomplete_volume")
    return write_volume(verdict.header.core, version, encoding, [item.row for item in verdict.frames])
