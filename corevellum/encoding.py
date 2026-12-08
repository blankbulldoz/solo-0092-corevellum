import zlib

from .errors import ArchiveError
from .layout import COMPRESSED, PLAIN


def check_encoding(version, kind):
    if kind not in (PLAIN, COMPRESSED) or kind == COMPRESSED and version == 1:
        raise ArchiveError("encoding")


def decode(kind, stored, expected_size):
    if kind == PLAIN:
        if len(stored) != expected_size:
            raise ArchiveError("decoded_size")
        return bytes(stored)
    stream = zlib.decompressobj()
    try:
        result = stream.decompress(stored, expected_size + 1)
    except zlib.error:
        raise ArchiveError("compressed_stream") from None
    if len(result) != expected_size:
        raise ArchiveError("decoded_size")
    if not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ArchiveError("compressed_boundary")
    return result


def encode(kind, samples):
    return samples if kind == PLAIN else zlib.compress(samples)
