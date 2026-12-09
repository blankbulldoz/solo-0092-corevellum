"""逐条读取契约：网页复核与离线归档工具共用的卷读取编排。

本模块只负责“按什么顺序消费一条卷”，不重新定义任何格式规则：

* 卷首、格式代际与岩芯名规则： :mod:`corevellum.header`
* 每条记录的标记/编号、深度与样点预算、存储长度、记录 CRC、
  两代编码的严格解码： :func:`corevellum.frames.read_frame`
* 卷尾目录、目录 CRC、目录映射与“目录之后恰好 EOF”：
  :func:`corevellum.catalog.read_catalog`

两类游标满足同一个小协议（``position`` / ``take`` / ``unpack`` /
``checksum`` / ``finished``）：

* :class:`corevellum.cursor.Cursor` —— 整块内存字节上的零拷贝游标，
  HTTP 的 ``audit`` 路径使用它；
* :class:`PullCursor` —— 按源对象 ``read(n)`` 按需拉取的游标，
  离线归档工具、管道与分块增量源使用它。短读会循环补齐到声明长度，
  源提前 EOF 时抛出与内存游标同偏移语义的 ``truncated``。

三种消费姿态：

1. 完整读面（HTTP audit 与离线 verify 共用）::

       reader = RecordReader.for_bytes(data).run_all()

2. 逐条消费（归档工具的 JSONL 流）::

       with RecordReader.for_path(path) as reader:
           reader.read_header()
           for frame in reader.records():
               ...  # 只有结构、校验、解码、顺序全部成立的记录才会产出
           reader.seal()      # 目录与卷末核实成功后 complete 才为真

3. 只读第一条：源尚未提供后续字节也能拿到第一条并结束，
   不会预取第二条记录或卷尾目录::

       with RecordReader.for_source(source) as reader:
           first = reader.first_record()

整卷能否交付永远以 :meth:`RecordReader.seal` 的目录+卷末核实为准；
已核实前缀与首处问题在任何消费姿态下都保存在 ``frames`` 与 ``issue``。
"""

from hashlib import sha256
from zlib import crc32

from .catalog import read_catalog
from .cursor import Cursor
from .errors import ArchiveError
from .frames import VerifiedFrame, read_frame
from .header import VolumeHeader, parse_header
from .limits import MAX_PACKET
from .order import ScanOrder


class PullCursor:
    """按需拉取的字节游标，适配任何提供 ``read(size) -> bytes`` 的源。

    ``read`` 允许短读（管道、非阻塞分块源）；:meth:`take` 会循环累积到
    恰好 ``size`` 字节，或在源给出空字节时按请求起点抛出 ``truncated``，
    与 :class:`Cursor` 的故障偏移保持一致。

    已取出的字节同时进入一段紧凑历史（供记录/目录 CRC 按跨度复核）和一个
    SHA-256 状态（使流式读面也能报告整对象身份）。
    """

    def __init__(self, source, max_bytes=MAX_PACKET):
        self.source = source
        self.max_bytes = max_bytes
        self.position = 0
        self._history = bytearray()
        self._hasher = sha256()
        self._pushback = b""
        self._eof = False

    def _read_from_source(self, size):
        chunk = self.source.read(size)
        if chunk:
            self._hasher.update(chunk)
        return chunk

    def _pull(self, size):
        if self._pushback:
            chunk = self._pushback[:size]
            self._pushback = self._pushback[len(chunk):]
            return chunk
        return self._read_from_source(size)

    def take(self, size):
        start = self.position
        pieces = []
        remaining = size
        while remaining > 0:
            chunk = self._pull(remaining)
            if not chunk:
                self._eof = True
                raise ArchiveError("truncated", start)
            pieces.append(chunk)
            self.position += len(chunk)
            self._history.extend(chunk)
            if self.position > self.max_bytes:
                raise ArchiveError("packet_budget", start)
            remaining -= len(chunk)
        return pieces[0] if len(pieces) == 1 else b"".join(pieces)

    def unpack(self, layout):
        return layout.unpack(self.take(layout.size))

    def checksum(self, start, end):
        return crc32(memoryview(self._history)[start:end])

    def finished(self):
        """是否已到源末尾。用一字节探针区分 EOF 与“还有尾随字节”。"""
        if self._eof:
            return True
        probe = self._pull(1)
        if not probe:
            self._eof = True
            return True
        self._pushback = probe + self._pushback
        return False

    def digest(self):
        return self._hasher.hexdigest()


class ChunkSource:
    """把可迭代的字节块适配成 ``read(n)`` 源，用于确定性的增量核对。"""

    def __init__(self, chunks):
        self._iterator = iter(chunks)
        self._buffer = b""

    def read(self, size):
        while len(self._buffer) < size:
            try:
                chunk = next(self._iterator)
            except StopIteration:
                break
            if chunk:
                self._buffer += bytes(chunk)
        out = self._buffer[:size]
        self._buffer = self._buffer[len(out):]
        return out


class RecordReader:
    """逐条读取契约的有状态编排器，HTTP 复核与离线归档工具共用。

    状态与网页核验状态机一致：卷首有效 → 逐条承认完整记录 →
    目录绑定且恰好 EOF 才 ``complete``。任何一条记录失败都会留下
    ``issue`` 并停止推进，但此前已确认的 ``frames`` 始终是可信前缀。
    """

    def __init__(self, cursor, *, source=None, owns_source=False):
        self.cursor = cursor
        self._source = source
        self._owns_source = owns_source
        self.header: VolumeHeader | None = None
        self.order = ScanOrder()
        self.frames: list[VerifiedFrame] = []
        self.issue: ArchiveError | None = None
        self.index_offset: int | None = None
        self.records_exhausted = False

    @classmethod
    def for_bytes(cls, data):
        """消费整块内存卷（HTTP 路径）；超出接收预算直接 packet_budget。"""
        if len(data) > MAX_PACKET:
            raise ArchiveError("packet_budget")
        return cls(Cursor(data))

    @classmethod
    def for_source(cls, source):
        """消费任意 ``read(n)`` 二进制源（管道、文件对象、:class:`ChunkSource`）。

        源的生命周期由调用方管理；本读取器不会关闭它。
        """
        return cls(PullCursor(source), source=source)

    @classmethod
    def for_path(cls, path):
        """打开本地 .crvl 文件作为按需拉取源；读取器拥有并负责关闭句柄。"""
        handle = open(path, "rb")
        return cls(PullCursor(handle), source=handle, owns_source=True)

    def read_header(self):
        """解析并缓存卷首；卷首非法时抛出 :class:`ArchiveError`。"""
        if self.header is None:
            self.header = parse_header(self.cursor)
        return self.header

    def records(self):
        """逐条产出已核实记录的生成器。

        每个 :class:`VerifiedFrame` 都已经过 ``read_frame`` 的全部职责确认
        （帧结构与编号、深度/样点预算与顺序、存储长度、记录 CRC、严格解码）。
        首处记录故障被捕获到 :attr:`issue` 并结束迭代；调用方也可以在任意
        一条记录后提前 ``break``/关闭——此时不会拉取更后续的字节。
        """
        header = self.read_header()
        for number in range(header.rows):
            try:
                frame = read_frame(self.cursor, number, header.version, self.order)
            except ArchiveError as error:
                self.issue = error
                return
            self.frames.append(frame)
            yield frame
        self.records_exhausted = True

    def seal(self):
        """核实卷尾目录与卷末边界；成功返回目录起始偏移，否则返回 None。

        只有声明的全部记录都已逐条读完才允许封卷；提前停止的读取不得调用
        本方法来声明整卷交付。
        """
        if self.issue is not None or not self.records_exhausted:
            return None
        expected = [(frame.number, frame.begin, frame.row.depth) for frame in self.frames]
        try:
            self.index_offset = read_catalog(self.cursor, expected)
        except ArchiveError as error:
            self.issue = error
            self.index_offset = None
        return self.index_offset

    def run_all(self):
        """完整读面：卷首 → 全部记录 → 目录封卷。

        格式诊断不会抛出（与 HTTP ``audit`` 一致），而是保存在
        :attr:`issue`；源 IO 等非格式错误仍向上传播。
        """
        try:
            self.read_header()
        except ArchiveError as error:
            self.issue = error
            return self
        for _ in self.records():
            pass
        if self.issue is None:
            self.seal()
        return self

    def first_record(self):
        """只读第一条已核实记录并立即结束，不触碰后续记录与目录。

        即使源此刻只提供了卷首加第一条帧的字节也能成功；第一条本身
        不完整时抛出对应的 :class:`ArchiveError`。
        """
        self.read_header()
        iterator = self.records()
        try:
            frame = next(iterator)
        except StopIteration:
            if self.issue is not None:
                raise self.issue
            raise ArchiveError("truncated", self.cursor.position)
        else:
            iterator.close()
            return frame

    @property
    def complete(self):
        """整卷可交付：目录绑定成功且卷末恰好结束，期间无首处问题。"""
        return self.index_offset is not None and self.issue is None

    def close(self):
        if self._owns_source and self._source is not None:
            close = getattr(self._source, "close", None)
            if callable(close):
                close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
