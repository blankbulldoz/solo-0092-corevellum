from dataclasses import dataclass

from .errors import ArchiveError
from .frames import VerifiedFrame
from .header import VolumeHeader
from .identity import digest
from .limits import MAX_PACKET
from .reader import RecordReader


@dataclass(frozen=True)
class Verdict:
    header: VolumeHeader | None
    frames: tuple[VerifiedFrame, ...]
    issue: ArchiveError | None
    index_offset: int | None
    byte_count: int
    volume_id: str

    @property
    def complete(self):
        return self.index_offset is not None


def audit(data):
    # 接收预算属于 HTTP 入口语义：超限必须直接抛出，由传输层映射为 413，
    # 不能变成 complete=false 的诊断结论。
    if len(data) > MAX_PACKET:
        raise ArchiveError("packet_budget")
    volume_id = digest(data)
    # 网页复核与离线归档工具共用 RecordReader 的逐条编排；这里传入整块
    # 字节游标，保持零拷贝与既有诊断偏移。
    reader = RecordReader.for_bytes(data).run_all()
    return Verdict(reader.header, tuple(reader.frames), reader.issue,
                   reader.index_offset, len(data), volume_id)
