"""
api/cron.py — Scheduled Vercel Cron endpoint for automatic monthly sheet rollover & sync.

Runs daily at 00:00 MMT (17:30 UTC via vercel.json cron) and can also be called manually:
  GET /api/cron
Creates the new monthly worksheet (e.g. "2026 December", "2027 January") automatically
on the first day of every month, builds summary formulas (Monthly Total, KBZPay Total,
WavePay Total, NUGPay Total), and syncs all donations belonging to each month.
"""
import json
import os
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
        cron_secret = os.getenv("CRON_SECRET", "").strip()
        if cron_secret:
            auth_header = self.headers.get("Authorization", "").strip()
            if auth_header != f"Bearer {cron_secret}":
                self._send(401, json.dumps({"ok": False, "error": "Unauthorized"}))
                return

        try:
            sheets.setup_sheets()
            monthly_results = sheets.sync_all_monthly_sheets()
            annual_results = sheets.sync_due_annual_sheets()
            self._send(200, json.dumps({
                "ok": True,
                "current_month_tab": sheets.month_tab_name(),
                "synced_months": monthly_results,
                "synced_annuals": annual_results,
            }, ensure_ascii=False))
        except Exception as e:
            self._send(500, json.dumps({"ok": False, "error": str(e)}))
