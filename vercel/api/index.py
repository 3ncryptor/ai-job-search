"""Vercel's entry point for the hosted dashboard: every /api/ call goes to tools/hosted.py.

tools/vercel_build.py copies the modules it needs into api/_lib and the dashboard's page into
public/, so this folder is all that is uploaded (make deploy MODE=vercel)."""

import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_lib"))
from hosted import MAX_BODY, Hosted  # noqa: E402

APP = Hosted()


class handler(BaseHTTPRequestHandler):  # Vercel's Python runtime looks for this name
    def do_GET(self):
        self._answer("GET")

    def do_POST(self):
        self._answer("POST")

    def _answer(self, method):
        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        body = self.rfile.read(min(max(length, 0), MAX_BODY + 1)) if length > 0 else b""
        status, extra, out = APP.handle(method, self.path.split("?", 1)[0], dict(self.headers.items()), body)
        self.send_response(int(status))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in extra.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(out)
