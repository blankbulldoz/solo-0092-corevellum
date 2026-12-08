from dataclasses import dataclass

from .checksum import seal, verify
from .encoding import check_encoding, decode, encode
from .errors import ArchiveError
from .layout import FRAME, FRAME_TAG
from .samples import ScanRow, check_range


@dataclass(frozen=True)
class VerifiedFrame:
    number: int
    begin: int
    end: int
    encoding: int
    row: ScanRow


def read_frame(cursor, number, version, order):
    begin = cursor.position
    try:
        tag, depth, count, serial, kind, size = cursor.unpack(FRAME)
        if tag != FRAME_TAG or serial != number:
            raise ArchiveError("frame_header")
        check_range(depth, count)
        check_encoding(version, kind)
        order.check(depth, count)
        if not 1 <= size <= count * 2 + 64:
            raise ArchiveError("stored_size")
        stored = cursor.take(size)
        verify(cursor, begin, "frame_checksum")
        row = ScanRow(depth, count, decode(kind, stored, count * 2))
    except ArchiveError as error:
        offset = begin if error.offset is None else error.offset
        raise ArchiveError(error.code, offset, number) from None
    order.accept(depth, count)
    return VerifiedFrame(number, begin, cursor.position, kind, row)


def write_frame(number, kind, row):
    stored = encode(kind, row.samples)
    data = FRAME.pack(FRAME_TAG, row.depth, row.count, number, kind, len(stored)) + stored
    return data + seal(data)
