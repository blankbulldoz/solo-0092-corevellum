from .audit import audit
from .bins import bins_csv, bins_report, export_filename, parse_bin_range
from .compare import compare
from .errors import ArchiveError
from .examples import EXAMPLES, example
from .exchange import convert
from .intake import document, embedded_volume, read_scan
from .limits import MAX_MESSAGE, MAX_PACKET
from .preview import preview
from .receipt import receipt
from .reply import Reply, json_reply, volume_reply
from .routeargs import integer
from .summary import summarize
from .writer import write_volume

API = "/corevellum/api/"
OPERATIONS = {"audit", "preview", "receipt", "convert", "compare", "write", "bins"}


def bins_reply(verdict, args):
    start, end, width = parse_bin_range(args)
    report = bins_report(verdict, start, end, width)
    fmt = args.get("format", "json")
    if fmt == "csv":
        return Reply(200, "text/csv; charset=utf-8", bins_csv(report),
                     export_filename(report, "csv"))
    if fmt != "json":
        raise ArchiveError("query")
    return json_reply(report)


def post_budget(path):
    if not path.startswith(API) or path[len(API):] not in OPERATIONS:
        return None
    return MAX_MESSAGE if path[len(API):] in {"write", "compare"} else MAX_PACKET


def get_api(path, args):
    if path == API + "examples":
        return json_reply(EXAMPLES)
    if path == API + "example":
        name = args.get("name", "sealed")
        return volume_reply(example(name), name)
    if path == API + "bins":
        name = args.get("name")
        if name is None:
            return None
        return bins_reply(audit(example(name)), args)
    return None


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
    if operation == "bins":
        return bins_reply(verdict, args)
    raise ArchiveError("query")
