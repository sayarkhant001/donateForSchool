"""
api/refresh.py — Millisecond live cache clear & reload for Payment Accounts, Settings, and Bot Commands.
Access: GET https://your-vercel-url/api/refresh
"""
import json
from http.server import BaseHTTPRequestHandler
from api.index import _perform_millisecond_refresh


class handler(BaseHTTPRequestHandler):

    def log_message(self, format, *args):
        pass

    def _send(self, status: int, body: str):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        try:
            res = _perform_millisecond_refresh(sync_commands=True, reload_sheets=True)
            self._send(200, json.dumps({"ok": True, **res}, ensure_ascii=False))
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}))
