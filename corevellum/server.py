import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .assets import asset
from .errors import ArchiveError
from .reply import json_reply
from .routeargs import parse_target
from .routes import get_api, post_api, post_budget
from .transport import admitted, body_size


class WorkbenchHandler(BaseHTTPRequestHandler):
    timeout = 8

    def answer(self, reply):
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.mime)
        self.send_header("Content-Length", str(len(reply.body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'")
        if reply.attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{reply.attachment}"')
        self.end_headers()
        self.wfile.write(reply.body)

    def do_GET(self):
        self.handle_operation(self.get_reply)

    def do_POST(self):
        self.handle_operation(self.post_reply)

    def handle_operation(self, endpoint):
        try:
            try:
                reply = endpoint(*parse_target(self.path))
            except ArchiveError as error:
                if error.code == "packet_budget":
                    status = 413
                elif error.code == "busy":
                    status = 503
                else:
                    status = 422
                reply = json_reply({"error": error.report()}, status)
            except TimeoutError:
                reply = json_reply({"error": {"code": "body_timeout"}}, 408)
            self.answer(reply or json_reply({"error": {"code": "not_found"}}, 404))
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def get_reply(self, path, args):
        return asset(path) or get_api(path, args)

    def post_reply(self, path, args):
        limit = post_budget(path)
        if limit is None:
            return None
        size = body_size(self.headers, limit)
        with admitted() as allowed:
            if not allowed:
                return json_reply({"error": {"code": "busy"}}, 503)
            data = self.rfile.read(size)
            if len(data) != size:
                raise ArchiveError("body_length")
            return post_api(path, args, data)

    def log_message(self, format, *args):
        return


def build_server(port):
    return ThreadingHTTPServer(("127.0.0.1", port), WorkbenchHandler)


def main():
    args = argparse.ArgumentParser(description="启动岩页归档复核服务")
    args.add_argument("--port", type=int, default=8092)
    with build_server(args.parse_args().port) as server:
        print(f"岩页工作台  http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
