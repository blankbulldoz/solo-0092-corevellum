"""Compare a received volume with the sender's archived verification receipt.

The conclusion always publishes the identity facts that were used: the digest
of the bytes actually received, the digest of the canonical readings that were
actually decoded, and the same facts claimed by the sender.  A conclusion may
only certify delivery when both the received volume and the sender receipt were
verified as complete and their identity facts agree.
"""
import re

from .header import valid_core
from .identity import readings_identity

HEX_DIGEST = re.compile(r"[0-9a-f]{64}")

# Facts that identify the object a receipt refers to.  A receipt without these
# cannot be matched to any volume and therefore cannot certify a delivery.
IDENTITY_FIELDS = ("volume_id", "readings_id", "core", "version")

LABELS = {
    "exact": "原封原字节",
    "equivalent": "相同读数的另一种表示",
    "mismatch": "读数不相符",
    "receipt_identity_missing": "寄件凭单缺少身份字段",
    "receipt_identity_invalid": "寄件凭单身份字段不可用",
    "receipt_unverified": "寄件凭单未核实完整",
    "receipt_inconsistent": "寄件凭单身份事实自相矛盾",
    "volume_unverified": "收件卷未核实完整",
}


def volume_facts(verdict):
    """Identity and verification facts computed from the received bytes."""
    header = verdict.header
    rows = [frame.row for frame in verdict.frames]
    return {
        "volume_id": verdict.volume_id,
        "byte_count": verdict.byte_count,
        "version": header.version if header else None,
        "core": header.core if header else None,
        "declared_rows": header.rows if header else None,
        "verified_rows": len(rows),
        "verified_points": sum(row.count for row in rows),
        "readings_id": readings_identity(header.core, rows) if header else None,
        "complete": verdict.complete,
        "index_offset": verdict.index_offset,
        "issue": verdict.issue.report() if verdict.issue else None,
    }


def receipt_facts(document):
    """The identity facts claimed by the sender, restricted to the schema."""
    return {
        "volume_id": document.get("volume_id"),
        "byte_count": document.get("byte_count"),
        "version": document.get("version"),
        "core": document.get("core"),
        "declared_rows": document.get("declared_rows"),
        "verified_rows": document.get("verified_rows"),
        "verified_points": document.get("verified_points"),
        "readings_id": document.get("readings_id"),
        "complete": document.get("complete"),
        "index_offset": document.get("index_offset"),
        "issue": document.get("issue"),
    }


def identity_problems(document):
    """Return (absent, invalid) identity fields in the sender receipt."""
    absent = [key for key in IDENTITY_FIELDS if key not in document]
    invalid = []
    if "volume_id" in document:
        value = document["volume_id"]
        if not isinstance(value, str) or HEX_DIGEST.fullmatch(value) is None:
            invalid.append("volume_id")
    if "readings_id" in document:
        value = document["readings_id"]
        if not isinstance(value, str) or HEX_DIGEST.fullmatch(value) is None:
            invalid.append("readings_id")
    if "core" in document:
        if not valid_core(document["core"]):
            invalid.append("core")
    if "version" in document:
        value = document["version"]
        if type(value) is not int or value not in (1, 2):
            invalid.append("version")
    return absent, invalid


def receipt_complete(document):
    """Return None when the receipt claims a complete verification, else the
    reason it cannot be trusted as a delivery credential."""
    if document.get("complete") is not True:
        return "receipt_unverified"
    if document.get("issue") is not None:
        return "receipt_unverified"
    declared = document.get("declared_rows")
    verified = document.get("verified_rows")
    points = document.get("verified_points")
    index = document.get("index_offset")
    if (type(declared) is not int or type(verified) is not int
            or type(points) is not int or type(index) is not int):
        return "receipt_inconsistent"
    if verified != declared or verified < 1 or points < 1 or index < 0:
        return "receipt_inconsistent"
    return None


def fact(name, receipt_value, volume_value):
    if receipt_value is None or volume_value is None:
        match = None
    else:
        match = receipt_value == volume_value
    return {"name": name, "receipt": receipt_value,
            "volume": volume_value, "match": match}


def reconcile(verdict, document):
    """Return a saveable cross-check conclusion for one volume/receipt pair."""
    received = volume_facts(verdict)
    claimed = receipt_facts(document)
    absent, invalid = identity_problems(document)
    facts = [
        fact("volume_id", claimed["volume_id"], received["volume_id"]),
        fact("readings_id", claimed["readings_id"], received["readings_id"]),
        fact("core", claimed["core"], received["core"]),
        fact("version", claimed["version"], received["version"]),
        fact("byte_count", claimed["byte_count"], received["byte_count"]),
    ]
    same_bytes = facts[0]["match"] is True
    same_readings = facts[1]["match"] is True

    if absent or invalid:
        status = "receipt_identity_missing" if absent else "receipt_identity_invalid"
        conclusive = False
    elif (reason := receipt_complete(document)) is not None:
        status = reason
        conclusive = False
    elif not verdict.complete:
        status = "volume_unverified"
        conclusive = False
    elif same_bytes:
        # The bytes received are the very object the receipt describes.  A
        # genuine receipt of these bytes must agree on every derived fact; if
        # it does not, it was not written for these bytes and cannot be used.
        if all(item["match"] is True for item in facts):
            status = "exact"
            conclusive = True
        else:
            status = "receipt_inconsistent"
            conclusive = False
    elif same_readings:
        status = "equivalent"
        conclusive = True
    else:
        status = "mismatch"
        conclusive = True

    delivery = status in ("exact", "equivalent")
    return {
        "schema": 1,
        "kind": "reconcile",
        "status": status,
        "label": LABELS[status],
        "conclusive": conclusive,
        "delivery_confirmed": delivery,
        "credential": "delivery" if delivery else "not_a_credential",
        "facts": facts,
        "volume": received,
        "receipt": claimed,
        "missing": absent,
        "invalid": invalid,
    }
