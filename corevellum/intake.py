import base64
import binascii
import json

from .compare import MODES as COMPARE_MODES
from .errors import ArchiveError
from .limits import MAX_PACKET, MAX_ROWS, MAX_TOTAL
from .samples import from_values


def document(raw):
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        raise ArchiveError("request_json") from None
    if not isinstance(value, dict):
        raise ArchiveError("request_json")
    return value


def compare_mode(payload, args):
    value = payload.get("mode", args.get("mode", "depth"))
    if not isinstance(value, str) or value not in COMPARE_MODES:
        raise ArchiveError("compare_mode")
    return value


def read_scan(payload):
    rows = payload.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ArchiveError("header_shape")
    result = []
    total = 0
    for item in rows:
        if not isinstance(item, dict):
            raise ArchiveError("samples")
        row = from_values(item.get("depth"), item.get("samples"))
        total += row.count
        if total > MAX_TOTAL:
            raise ArchiveError("volume_budget")
        result.append(row)
    return result


def embedded_volume(payload, key):
    encoded = payload.get(key)
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_PACKET + 2) // 3):
        raise ArchiveError("embedded_volume")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ArchiveError("embedded_volume") from None
    if len(data) > MAX_PACKET:
        raise ArchiveError("packet_budget")
    return data
