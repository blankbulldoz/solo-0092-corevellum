import re
from dataclasses import dataclass

from .errors import ArchiveError
from .layout import HEADER, MAGIC, VERSIONS
from .limits import MAX_NAME, MAX_ROWS


@dataclass(frozen=True)
class VolumeHeader:
    version: int
    core: str
    rows: int


def valid_core(name):
    return isinstance(name, str) and re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,31}", name) is not None


def parse_header(cursor):
    magic, version, size, rows = cursor.unpack(HEADER)
    if magic != MAGIC:
        raise ArchiveError("magic", 0)
    if version not in VERSIONS:
        raise ArchiveError("version", 4)
    if not 1 <= size <= MAX_NAME or not 1 <= rows <= MAX_ROWS:
        raise ArchiveError("header_shape", 5)
    try:
        name = cursor.take(size).tobytes().decode("ascii")
    except UnicodeDecodeError:
        raise ArchiveError("core", HEADER.size) from None
    if not valid_core(name):
        raise ArchiveError("core", HEADER.size)
    return VolumeHeader(version, name, rows)


def encode_header(header):
    if not valid_core(header.core):
        raise ArchiveError("core")
    if type(header.version) is not int or header.version not in VERSIONS:
        raise ArchiveError("version")
    if not 1 <= header.rows <= MAX_ROWS:
        raise ArchiveError("header_shape")
    name = header.core.encode("ascii")
    return HEADER.pack(MAGIC, header.version, len(name), header.rows) + name
