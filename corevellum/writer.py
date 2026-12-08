from .catalog import write_catalog
from .encoding import check_encoding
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


def write_volume(core, version, encoding, rows):
    kind = encoding_id(encoding)
    data = bytearray(encode_header(VolumeHeader(version, core, len(rows))))
    check_encoding(version, kind)
    order = ScanOrder()
    entries = []
    for number, row in enumerate(rows):
        check_range(row.depth, row.count)
        order.check(row.depth, row.count)
        if len(row.samples) != row.count * 2:
            raise ArchiveError("decoded_size")
        entries.append((number, len(data), row.depth))
        data.extend(write_frame(number, kind, row))
        order.accept(row.depth, row.count)
    data.extend(write_catalog(entries))
    if len(data) > MAX_PACKET:
        raise ArchiveError("packet_budget")
    return bytes(data)
