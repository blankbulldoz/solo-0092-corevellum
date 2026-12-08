from dataclasses import dataclass

from .catalog import read_catalog
from .cursor import Cursor
from .errors import ArchiveError
from .frames import VerifiedFrame, read_frame
from .header import VolumeHeader, parse_header
from .identity import digest
from .limits import MAX_PACKET
from .order import ScanOrder


@dataclass(frozen=True)
class Verdict:
    header: VolumeHeader | None
    frames: tuple[VerifiedFrame, ...]
    issue: ArchiveError | None
    index_offset: int | None
    byte_count: int
    volume_id: str

    @property
    def complete(self):
        return self.index_offset is not None


def audit(data):
    if len(data) > MAX_PACKET:
        raise ArchiveError("packet_budget")
    cursor = Cursor(data)
    volume_id = digest(data)
    header = None
    frames = []
    issue = None
    index_offset = None
    try:
        header = parse_header(cursor)
        order = ScanOrder()
        for number in range(header.rows):
            frames.append(read_frame(cursor, number, header.version, order))
        expected = [(item.number, item.begin, item.row.depth) for item in frames]
        index_offset = read_catalog(cursor, expected)
    except ArchiveError as error:
        issue = error
    return Verdict(header, tuple(frames), issue, index_offset, len(data), volume_id)
