"""A small web server on this computer for the page: "Review again", "Select in KiCad", markers.

It listens on 127.0.0.1 only, on a free port, and every request must carry the random token that
is written into the page. It stops by itself a while after the page is closed.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import engine, kicad_file, report, session
from . import profile as profile_module

IDLE_SECONDS = 180


class ReviewServer:
    def __init__(self, load_board, profile, live=None):
        self.load_board = load_board                # returns a fresh Board each time
        self.profile = profile
        self.live = live                            # a kicad_live.LiveBoard, or None
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self.seen = time.monotonic()
        self.review = None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def run_review(self):
        board = self.load_board()
        self.review = engine.run(board, self.profile)
        return self.review

    def live_info(self):
        return {"base": self.base, "token": self.token, "kicad": self.live is not None, "can_save": bool(self.review and self.review.board.path),
                "profile": {key: value for key, value in vars(self.profile).items() if key not in ("nets", "waivers", "source")}}

    def page(self):
        return report.page(self.review, self.live_info())

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body, kind="application/json"):
                data = body.encode("utf-8") if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _allowed(self):
                return secrets.compare_digest(self.headers.get("X-Pi-PCB-Token", ""), server.token)

            def do_GET(self):
                server.seen = time.monotonic()
                if self.path == "/" + server.token:
                    with server.lock:
                        self._send(200, server.page(), "text/html")
                elif self.path == "/alive" and self._allowed():
                    self._send(200, "{}")
                else:
                    self._send(404, json.dumps({"error": "not found"}))

            def do_POST(self):
                server.seen = time.monotonic()
                if not self._allowed():
                    self._send(403, json.dumps({"error": "wrong token"}))
                    return
                try:
                    length = min(int(self.headers.get("Content-Length", 0)), 2_000_000)
                    body = json.loads(self.rfile.read(length) or b"{}")
                    with server.lock:
                        answer = server.answer(self.path, body)
                    self._send(200, json.dumps(answer, ensure_ascii=False))
                except (ValueError, profile_module.ProfileError, kicad_file.BoardReadError) as error:
                    self._send(400, json.dumps({"error": str(error)}))
                except Exception as error:
                    traceback.print_exc()
                    self._send(500, json.dumps({"error": f"{type(error).__name__}: {error}"}))

        return Handler

    def answer(self, path, body):
        if path == "/review":
            if body.get("profile") is not None:
                profile = profile_module.from_dict(body["profile"])
                profile.waivers = profile.waivers or self.profile.waivers
                self.profile = profile
            review = self.run_review()
            return {"review": report.review_dict(review), "drawing": report.drawing(review.board)}
        if path == "/select":
            if self.live is None:
                raise ValueError("This page was not opened from KiCad.")
            return {"selected": self.live.select(body.get("items", []))}
        if path == "/mark":
            if self.live is None:
                raise ValueError("This page was not opened from KiCad.")
            findings = [finding for finding in self.review.active if finding.status == "fail"]
            return {"markers": self.live.mark(findings)}
        if path == "/save-profile":
            data = dict(body["profile"])
            if not data.get("waivers") and self.profile.waivers:            # the page does not edit them, so they must not get lost
                data["waivers"] = [{key: value for key, value in vars(waiver).items() if value} for waiver in self.profile.waivers]
            return {"path": str(session.save_profile(self.review.board, data))}
        raise ValueError(f"Unknown request {path}")

    def serve(self, open_browser=True):
        """Serve until the page has been gone for a while."""
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        address = f"{self.base}/{self.token}"
        if open_browser:
            webbrowser.open(address)
        print(f"Pi PCB page: {address}", flush=True)
        try:
            while time.monotonic() - self.seen < IDLE_SECONDS:
                time.sleep(2)
        except KeyboardInterrupt:
            pass
        finally:
            self.httpd.shutdown()
        return 0


def serve_file(path, profile, open_browser=True, variant=None):
    server = ReviewServer(lambda: session.load_board(path, variant), profile)
    server.run_review()
    return server.serve(open_browser)
