from .checksum import seal, verify
from .errors import ArchiveError
from .layout import INDEX_HEAD, INDEX_ITEM, INDEX_TAG


def read_catalog(cursor, expected):
    start = cursor.position
    tag, count = cursor.unpack(INDEX_HEAD)
    if tag != INDEX_TAG or count != len(expected):
        raise ArchiveError("catalog_header", start)
    entries = [cursor.unpack(INDEX_ITEM) for _ in range(count)]
    verify(cursor, start, "catalog_checksum")
    if entries != expected:
        raise ArchiveError("catalog_mapping", start)
    if not cursor.finished():
        raise ArchiveError("trailing_bytes", cursor.position)
    return start


def write_catalog(entries):
    content = INDEX_HEAD.pack(INDEX_TAG, len(entries)) + b"".join(
        INDEX_ITEM.pack(*entry) for entry in entries
    )
    return content + seal(content)
