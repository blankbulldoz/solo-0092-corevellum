from hashlib import sha256
from struct import pack


def digest(data):
    return sha256(data).hexdigest()


def row_identity(row):
    return digest(row.samples)


def readings_identity(core, rows):
    value = sha256(core.encode("ascii") + b"\0")
    for row in rows:
        value.update(pack("<IH", row.depth, row.count))
        value.update(row.samples)
    return value.hexdigest()
