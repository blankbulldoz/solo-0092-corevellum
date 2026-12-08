from .identity import readings_identity


def receipt(verdict):
    header = verdict.header
    rows = [frame.row for frame in verdict.frames]
    return {"schema": 1, "volume_id": verdict.volume_id, "byte_count": verdict.byte_count,
            "version": header.version if header else None, "core": header.core if header else None,
            "declared_rows": header.rows if header else None, "verified_rows": len(rows),
            "verified_points": sum(row.count for row in rows),
            "readings_id": readings_identity(header.core, rows) if header else None,
            "complete": verdict.complete, "index_offset": verdict.index_offset,
            "issue": verdict.issue.report() if verdict.issue else None}
