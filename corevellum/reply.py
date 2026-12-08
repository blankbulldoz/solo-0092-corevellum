from dataclasses import dataclass
import json


@dataclass(frozen=True)
class Reply:
    status: int
    mime: str
    body: bytes
    attachment: str | None = None


def json_reply(value, status=200, attachment=None):
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return Reply(status, "application/json; charset=utf-8", data, attachment)


def volume_reply(data, name):
    return Reply(200, "application/octet-stream", data, name + ".crvl")
