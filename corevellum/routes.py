from .audit import audit
from .compare import compare
from .errors import ArchiveError
from .examples import EXAMPLES, example
from .exchange import convert
from .intake import document, embedded_volume, read_scan
from .limits import MAX_MESSAGE, MAX_PACKET
from .merge import build_merge_plan, merge_attachment
from .preview import preview
from .receipt import receipt
from .reply import json_reply, volume_reply
from .routeargs import integer
from .summary import summarize
from .writer import write_volume

API = "/corevellum/api/"
OPERATIONS = {"audit", "preview", "receipt", "convert", "compare", "write",
              "merge", "merge-plan"}


def post_budget(path):
    if not path.startswith(API) or path[len(API):] not in OPERATIONS:
        return None
    if path[len(API):] in {"write", "compare", "merge", "merge-plan"}:
        return MAX_MESSAGE
    return MAX_PACKET


def get_api(path, args):
    if path == API + "examples":
        return json_reply(EXAMPLES)
    if path == API + "example":
        name = args.get("name", "sealed")
        return volume_reply(example(name), name)
    return None


def _merge_inputs(payload):
    return audit(embedded_volume(payload, "left")), audit(embedded_volume(payload, "right"))


def _merge_options(args, payload):
    if "version" in args:
        version = integer(args, "version", 2)
    else:
        version = payload.get("version", 2)
    if type(version) is not int or version not in (1, 2):
        raise ArchiveError("version")
    encoding = args.get("encoding") or payload.get("encoding") or "plain"
    if encoding not in ("plain", "compressed"):
        raise ArchiveError("encoding")
    return version, encoding


def post_api(path, args, data):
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
    if operation == "merge-plan":
        payload = document(data)
        left, right = _merge_inputs(payload)
        return json_reply(build_merge_plan(left, right).report())
    if operation == "merge":
        payload = document(data)
        left, right = _merge_inputs(payload)
        version, encoding = _merge_options(args, payload)
        return volume_reply(merge_attachment(left, right, version, encoding), "merged")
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
