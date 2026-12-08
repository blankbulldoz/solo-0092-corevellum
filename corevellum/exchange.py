from .errors import ArchiveError
from .identity import digest, readings_identity
from .writer import write_volume


def convert(verdict, version, encoding):
    if not verdict.complete:
        raise ArchiveError("incomplete_volume")
    return write_volume(verdict.header.core, version, encoding, [item.row for item in verdict.frames])


def quota_report(quota, forecast_bytes):
    return {"code": "quota_exceeded", "quota": quota, "forecast_bytes": forecast_bytes,
            "deficit": forecast_bytes - quota}


def deliver(verdict, version, encoding, quota):
    product = convert(verdict, version, encoding)
    if quota is not None and len(product) > quota:
        raise ArchiveError("quota_exceeded", details=quota_report(quota, len(product)))
    return product


def forecast(verdict, version, encoding, quota):
    product = convert(verdict, version, encoding)
    rows = [item.row for item in verdict.frames]
    deliverable = None if quota is None else len(product) <= quota
    return {"schema": 1, "kind": "conversion_forecast", "core": verdict.header.core,
            "target": {"version": version, "encoding": encoding},
            "source_volume_id": verdict.volume_id, "source_bytes": verdict.byte_count,
            "readings_id": readings_identity(verdict.header.core, rows),
            "forecast_bytes": len(product), "product_volume_id": digest(product),
            "quota": quota, "deliverable": deliverable,
            "reason": quota_report(quota, len(product)) if deliverable is False else None}
