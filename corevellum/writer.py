from .catalog import write_catalog
from .encoding import check_encoding, encode
from .errors import ArchiveError
from .frames import write_frame
from .header import VolumeHeader, encode_header
from .layout import COMPRESSED, PLAIN
from .limits import MAX_PACKET
from .order import ScanOrder
from .samples import check_range


def encoding_id(name):
    if name == "plain":
        return PLAIN
    if name == "compressed":
        return COMPRESSED
    raise ArchiveError("encoding")


def best_storage(version, samples):
    options = []
    for kind in (PLAIN, COMPRESSED):
        if kind == COMPRESSED and version == 1:
            continue
        stored = encode(kind, samples)
        options.append((len(stored), kind, stored))
    _, kind, stored = min(options)
    return kind, stored


def write_volume(core, version, encoding, rows):
    uniform = None if encoding == "best" else encoding_id(encoding)
    data = bytearray(encode_header(VolumeHeader(version, core, len(rows))))
    if uniform is not None:
        check_encoding(version, uniform)
    order = ScanOrder()
    entries = []
    for number, row in enumerate(rows):
        check_range(row.depth, row.count)
        order.check(row.depth, row.count)
        if len(row.samples) != row.count * 2:
            raise ArchiveError("decoded_size")
        kind, stored = (uniform, encode(uniform, row.samples)) if uniform is not None \
            else best_storage(version, row.samples)
        entries.append((number, len(data), row.depth))
        data.extend(write_frame(number, kind, row, stored))
        order.accept(row.depth, row.count)
    data.extend(write_catalog(entries))
    if len(data) > MAX_PACKET:
        raise ArchiveError("packet_budget")
    return bytes(data)
