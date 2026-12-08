from pathlib import Path

from .reply import Reply

WEB = Path(__file__).resolve().parents[1] / "web"
FILES = {
    "/": ("index.html", "text/html"),
    "/corevellum/base.css": ("base.css", "text/css"),
    "/corevellum/workbench.css": ("workbench.css", "text/css"),
    "/corevellum/desk.js": ("desk.js", "text/javascript"),
    "/corevellum/api.js": ("api.js", "text/javascript"),
    "/corevellum/views.js": ("views.js", "text/javascript"),
    "/corevellum/labels.js": ("labels.js", "text/javascript"),
    "/corevellum/actions.js": ("actions.js", "text/javascript"),
    "/corevellum/merge.js": ("merge.js", "text/javascript"),
}


def asset(path):
    item = FILES.get(path)
    if item is not None:
        name, mime = item
        return Reply(200, mime + "; charset=utf-8", (WEB / name).read_bytes())
    return None
