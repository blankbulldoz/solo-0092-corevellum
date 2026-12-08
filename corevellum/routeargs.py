from urllib.parse import parse_qs, urlsplit

from .errors import ArchiveError


def parse_target(target):
    try:
        parts = urlsplit(target)
        args = parse_qs(parts.query, keep_blank_values=True, max_num_fields=8)
    except ValueError:
        raise ArchiveError("query") from None
    if any(len(values) != 1 for values in args.values()):
        raise ArchiveError("query")
    return parts.path, {key: values[0] for key, values in args.items()}


def integer(args, name, fallback):
    value = args.get(name)
    if value is None:
        return fallback
    if not 1 <= len(value) <= 9 or not value.isascii() or not value.isdecimal():
        raise ArchiveError("query")
    return int(value)


def bounded_integer(args, name, upper):
    value = args.get(name)
    if value is None or not 1 <= len(value) <= 10 or not value.isascii() or not value.isdecimal():
        raise ArchiveError("query")
    number = int(value)
    if number > upper:
        raise ArchiveError("window")
    return number
