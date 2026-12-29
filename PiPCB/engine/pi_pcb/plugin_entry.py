"""What KiCad runs when the toolbar button is pressed.

KiCad starts this in the plugin's own Python environment with the address of its API in the
environment. The board is read from the editor, reviewed, and the page opens in the browser.
Errors are shown as a page too, and printed: KiCad 10.0.1 and later show plugin output in the
editor's message list.
"""
from __future__ import annotations

import html
import os
import sys
import tempfile
import traceback
import webbrowser
from pathlib import Path


def _show_error(title, detail):
    print(f"Pi PCB: {title}\n{detail}", file=sys.stderr, flush=True)
    page = (f"<!doctype html><meta charset=utf-8><title>Pi PCB</title><body style='font:16px system-ui;max-width:720px;margin:40px auto;line-height:1.6'>"
            f"<h1 style='font-size:20px'>Pi PCB: {html.escape(title)}</h1><pre style='white-space:pre-wrap'>{html.escape(detail)}</pre></body>")
    path = Path(tempfile.gettempdir()) / "pi-pcb-error.html"
    path.write_text(page, encoding="utf-8")
    if not os.environ.get("PI_PCB_NO_BROWSER"):            # set by the tests
        webbrowser.open(path.as_uri())


def review():
    from . import session
    from .kicad_live import LiveBoard, LiveError
    from .server import ReviewServer
    try:
        live = LiveBoard()
        board = live.read()
    except LiveError as error:
        _show_error("KiCad could not be read", str(error))
        return 1
    try:
        server = ReviewServer(live.read, session.load_profile(board), live)
        server.run_review()
    except Exception as error:
        _show_error("the review stopped", f"{type(error).__name__}: {error}\n\n{traceback.format_exc()}")
        return 1
    return server.serve(open_browser=not os.environ.get("PI_PCB_NO_BROWSER"))


def markers():
    """Review and put the findings into KiCad's design rules window, without a browser."""
    from . import engine, session
    from .kicad_live import LiveBoard, LiveError
    try:
        live = LiveBoard()
        board = live.read()
        found = engine.run(board, session.load_profile(board))
        added = live.mark([finding for finding in found.active if finding.status == "fail"])
    except LiveError as error:
        _show_error("KiCad could not be read", str(error))
        return 1
    print(f"Pi PCB: {added} markers added. Open Inspect > Design Rules Checker to see them.", flush=True)
    return 0
