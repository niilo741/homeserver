"""Health dashboard: python3 server.py, then open http://localhost:8321"""
import argparse
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import db
import garmin

STATIC = Path(__file__).parent / "static"
sync_lock = threading.Lock()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def allowed(self):
        # Without these checks another website open in the browser could read or trigger the API
        port = self.server.server_port
        hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
        origin = self.headers.get("Origin")
        origins = {f"http://{h}" for h in hosts}
        if self.server.public_host:
            hosts.add(self.server.public_host)
            origins.add(f"https://{self.server.public_host}")
        if self.headers.get("Host") in hosts and (not origin or origin in origins):
            return True
        self.reply({"error": "Forbidden"}, 403)
        return False

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/api/data":
            con = db.connect(self.server.db_path)
            try:
                self.reply(db.dashboard(con))
            finally:
                con.close()
        else:
            super().do_GET()

    def do_POST(self):
        if not self.allowed():
            return
        if self.path != "/api/sync":
            return self.reply({"error": "Not found"}, 404)
        if not sync_lock.acquire(blocking=False):
            return self.reply({"problems": ["A sync is already running."]}, 409)
        con = db.connect(self.server.db_path)
        try:
            self.reply({"problems": garmin.sync(con)})
        except garmin.GarminError as e:
            self.reply({"problems": [str(e)]}, 502)
        finally:
            con.close()
            sync_lock.release()


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port", type=int, default=8321)
    args.add_argument("--db", default=db.DEFAULT_PATH)
    args.add_argument("--public-host", help="extra host name to accept, such as a Tailscale name")
    args = args.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.db_path = args.db
    server.public_host = args.public_host
    print(f"Health dashboard: http://localhost:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
