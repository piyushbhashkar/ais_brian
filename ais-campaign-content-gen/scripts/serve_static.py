"""Serves app/static like the FastAPI app does (/ -> index.html, /static/* -> files) for ?mock=1 walks."""
import http.server
import mimetypes
import os
import sys
import urllib.parse

ROOT = os.path.abspath(sys.argv[1])
PORT = int(sys.argv[2])


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path in ("/", "/index.html"):
            return self.send_file(os.path.join(ROOT, "index.html"))
        if url.path.startswith("/static/"):
            rel = urllib.parse.unquote(url.path[len("/static/"):])
            return self.send_file(os.path.normpath(os.path.join(ROOT, rel)))
        self.send_error(404)

    def send_file(self, path):
        if not path.startswith(ROOT + os.sep) and path != os.path.join(ROOT, "index.html") or not os.path.isfile(path):
            return self.send_error(404)
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("font/woff2", ".woff2")
http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
