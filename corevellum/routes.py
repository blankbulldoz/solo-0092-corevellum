from .audit import audit
from .compare import compare
from .errors import ArchiveError
from .examples import EXAMPLES, example
from .exchange import convert
from .intake import document, embedded_volume, read_scan
from .limits import MAX_MESSAGE, MAX_PACKET
from .preview import preview
from .receipt import receipt
from .relay import REGISTRY
from .reply import json_reply, volume_reply
from .routeargs import integer
from .summary import summarize
from .writer import write_volume

API = "/corevellum/api/"
RELAY = API + "relay/"
OPERATIONS = {"audit", "preview", "receipt", "convert", "compare", "write"}
RELAY_OPS = {"upload", "progress", "receipt", "convert", "close"}


def relay_operation(path):
    if not path.startswith(RELAY):
        return None
    operation = path[len(RELAY):]
    return operation if operation in RELAY_OPS else ""


def post_budget(path):
    relay_op = relay_operation(path)
    if relay_op:
        return MAX_PACKET
    if relay_op is None and path.startswith(RELAY):
        return None
    if not path.startswith(API) or path[len(API):] not in OPERATIONS:
        return None
    return MAX_MESSAGE if path[len(API):] in {"write", "compare"} else MAX_PACKET


def session_arg(args):
    session_id = args.get("session")
    if not session_id:
        raise ArchiveError("relay_session")
    return session_id


def get_api(path, args):
    if path == API + "examples":
        return json_reply(EXAMPLES)
    if path == API + "example":
        name = args.get("name", "sealed")
        return volume_reply(example(name), name)
    relay_op = relay_operation(path)
    if relay_op in {"progress", "receipt", "convert", "close"}:
        return relay_api(relay_op, args, b"")
    return None


def post_api(path, args, data):
    relay_op = relay_operation(path)
    if relay_op is not None:
        return relay_api(relay_op, args, data)
    operation = path[len(API):]
    if operation == "write":
        payload = document(data)
        version = payload.get("version", 2)
        return volume_reply(write_volume(payload.get("core"), version,
                                         payload.get("encoding", "plain"), read_scan(payload)), "scan")
    if operation == "compare":
        payload = document(data)
        return json_reply(compare(audit(embedded_volume(payload, "left")),
                                  audit(embedded_volume(payload, "right"))))
    verdict = audit(data)
    if operation == "audit":
        return json_reply(summarize(verdict))
    if operation == "receipt":
        return json_reply(receipt(verdict), attachment="corevellum-receipt.json")
    if operation == "preview":
        return json_reply(preview(verdict, integer(args, "row", 0), integer(args, "start", 0),
                                  integer(args, "count", 1)))
    if operation == "convert":
        return volume_reply(convert(verdict, integer(args, "version", 2),
                                    args.get("encoding", "plain")), "converted")
    raise ArchiveError("query")


def relay_api(operation, args, data):
    session_id = session_arg(args)
    if operation == "upload":
        offset = integer(args, "offset", -1)
        if offset < 0:
            raise ArchiveError("relay_offset")
        return json_reply(REGISTRY.upload(session_id, offset, data))
    session = REGISTRY.use(session_id)
    if operation == "progress":
        return json_reply(session.snapshot())
    if operation == "close":
        return json_reply(REGISTRY.close(session_id))
    verdict = session.verdict
    if operation == "receipt":
        return json_reply(receipt(verdict), attachment="corevellum-relay-receipt.json")
    if operation == "convert":
        return volume_reply(convert(verdict, integer(args, "version", 2),
                                    args.get("encoding", "plain")), "converted")
    raise ArchiveError("query")
