"""Resumable upload sessions that keep a verified prefix across interruptions.

A session owns one growing byte buffer for a single volume. Uploads are byte
ranges addressed by absolute offset, so a fragment may end inside a record or
the catalog. After every accepted change the same prefix-driven audit used for
one-shot uploads decides which records are trustworthy; a fragment that only
re-sends bytes already held never advances the review a second time.
"""
import re
from threading import Lock
from time import monotonic

from .audit import audit
from .errors import ArchiveError
from .limits import MAX_PACKET, MAX_SESSIONS, MAX_SESSION_ID, RELAY_IDLE_SECONDS

SESSION_NAME = re.compile(r"[A-Za-z0-9_-]{1,%d}$" % MAX_SESSION_ID)


class RelaySession:
    def __init__(self, session_id):
        self.session_id = session_id
        self.buffer = bytearray()
        self.lock = Lock()
        self.verdict = audit(b"")
        self.last_used = monotonic()
        self.uploads = 0
        self.duplicates = 0

    def upload(self, offset, data):
        with self.lock:
            self.last_used = monotonic()
            end = offset + len(data)
            if offset < 0 or offset > len(self.buffer) or end > MAX_PACKET:
                raise ArchiveError("relay_offset", offset)
            overlap = min(end, len(self.buffer)) - offset
            if overlap > 0 and bytes(data[:overlap]) != bytes(self.buffer[offset:offset + overlap]):
                raise ArchiveError("byte_conflict", offset)
            # A sealed volume keeps its identity: extra trailing bytes cannot be
            # appended after the catalog already proved the volume ended.
            if self.verdict.complete and end > len(self.buffer):
                raise ArchiveError("byte_conflict", len(self.buffer))
            if end <= len(self.buffer):
                self.duplicates += 1
                duplicate = True
            else:
                self.buffer.extend(data[overlap:])
                self.verdict = audit(bytes(self.buffer))
                self.uploads += 1
                duplicate = False
            return self.snapshot(duplicate)

    def snapshot(self, duplicate=False):
        verdict = self.verdict
        return {
            "session": self.session_id,
            "offset": len(self.buffer),
            "duplicate": duplicate,
            "complete": verdict.complete,
            "verified_rows": len(verdict.frames),
            "declared_rows": verdict.header.rows if verdict.header else None,
            "byte_count": verdict.byte_count,
            "volume_id": verdict.volume_id,
            "issue": verdict.issue.report() if verdict.issue else None,
        }


class RelayRegistry:
    def __init__(self):
        self.lock = Lock()
        self.sessions = {}

    def _sweep(self, now):
        expired = [session_id for session_id, session in self.sessions.items()
                   if now - session.last_used > RELAY_IDLE_SECONDS]
        for session_id in expired:
            del self.sessions[session_id]

    def _session(self, session_id, create):
        if not isinstance(session_id, str) or SESSION_NAME.fullmatch(session_id) is None:
            raise ArchiveError("relay_session")
        now = monotonic()
        with self.lock:
            self._sweep(now)
            session = self.sessions.get(session_id)
            if session is None:
                if not create:
                    raise ArchiveError("relay_session")
                if len(self.sessions) >= MAX_SESSIONS:
                    raise ArchiveError("busy")
                session = RelaySession(session_id)
                self.sessions[session_id] = session
            return session

    def upload(self, session_id, offset, data):
        session = self._session(session_id, create=True)
        return session.upload(offset, data)

    def progress(self, session_id):
        session = self._session(session_id, create=False)
        with session.lock:
            session.last_used = monotonic()
            return session.snapshot()

    def use(self, session_id):
        return self._session(session_id, create=False)

    def close(self, session_id):
        if not isinstance(session_id, str) or SESSION_NAME.fullmatch(session_id) is None:
            raise ArchiveError("relay_session")
        with self.lock:
            self._sweep(monotonic())
            if self.sessions.pop(session_id, None) is None:
                raise ArchiveError("relay_session")
        return {"session": session_id, "closed": True}


REGISTRY = RelayRegistry()
