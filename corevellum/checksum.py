from zlib import crc32

from .errors import ArchiveError
from .layout import CHECK


def seal(data):
    return CHECK.pack(crc32(data))


def verify(cursor, start, code):
    finish = cursor.position
    expected, = cursor.unpack(CHECK)
    if expected != crc32(cursor.data[start:finish]):
        raise ArchiveError(code, start)
