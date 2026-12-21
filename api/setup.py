"""
api/setup.py — One-time / maintenance Google Sheets tab & monthly rollover initialization.
Access: GET https://your-vercel-url/api/setup
"""
import json
from http.server import BaseHTTPRequestHandler
from lib import sheets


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
            sheets.setup_sheets()
            cmds_synced = 0
            try:
                from api.index import bot, _sync_bot_commands
                cmds_synced = _sync_bot_commands(bot)
            except Exception:
                pass
            self._send(200, json.dumps({
                "ok": True,
                "msg": "Sheets setup complete — Donations, Admins, and monthly summary tabs initialized",
                "current_month_tab": sheets.month_tab_name(),
                "admins_count": len(sheets.get_admins(active_only=True)),
                "commands_synced": cmds_synced,
            }, ensure_ascii=False))
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}))
