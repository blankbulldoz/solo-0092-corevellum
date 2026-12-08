from contextlib import contextmanager
from threading import BoundedSemaphore

from .errors import ArchiveError
from .limits import MAX_ACTIVE


slots = BoundedSemaphore(MAX_ACTIVE)


@contextmanager
def admitted():
    if not slots.acquire(blocking=False):
        yield False
        return
    try:
        yield True
    finally:
        slots.release()


def body_size(headers, limit):
    lengths = headers.get_all("Content-Length", [])
    if len(lengths) != 1 or headers.get("Transfer-Encoding") is not None:
        raise ArchiveError("body_length")
    value = lengths[0].strip()
    if not 1 <= len(value) <= 9 or not value.isascii() or not value.isdecimal():
        raise ArchiveError("body_length")
    size = int(value)
    if size > limit:
        raise ArchiveError("packet_budget")
    return size
