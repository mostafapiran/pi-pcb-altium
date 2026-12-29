"""Carries out what PiPCB.pas asks for. PiPCB.cmd starts it with the folder that holds the request.

    request.txt     "PiPCB 1", the action (review or rules) and the file of the board
    done.txt        the answer, written last: 0, or 1 when it failed, then lines for the user
    messages.txt    the findings for the Messages panel (review)
    review.html     the report (review)
    log.txt         what the program printed, and errors in full

The window shows that something is going on and closes once the answer is there. A second process without a window
does the work and stays: it serves the report to the browser, so that "Review again" and the form for currents and
voltages work, and ends a few minutes after the page was closed.

Needs Python 3.9 or later and the folder engine beside this file. PI_PCB_NO_BROWSER=1 opens no page and no folder.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "engine"))

from pi_pcb import __version__, kicad_file, profile, report, rules_export, session  # noqa: E402
from pi_pcb.server import ReviewServer  # noqa: E402

VERSION = "0.1.0"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FORMAT = "PiPCB 1"
EXPECTED = (kicad_file.BoardReadError, profile.ProfileError, OSError, ValueError)     # their text says what to do; anything else is a fault of the program


def quiet():
    return bool(os.environ.get("PI_PCB_NO_BROWSER"))


def answer(folder, code, *lines):
    """Written beside and moved into place, so that the script never reads half of it."""
    part = folder / "done.part"
    part.write_bytes("".join(f"{line}\r\n" for line in (code, *(report.one_line(line) for line in lines))).encode("ascii"))
    os.replace(part, folder / "done.txt")


def read_request(folder):
    """(action, file of the board)"""
    lines = (folder / "request.txt").read_text(encoding="ascii").splitlines()
    if len(lines) < 3 or lines[0].strip() != FORMAT:
        raise ValueError("PiPCB.pas and run_review.py are of different versions. Copy the whole folder PiPCB again.")
    return lines[1].strip(), Path(report.read_out(lines[2]))


class Report(ReviewServer):
    """The report in the browser. Every review, "Review again" included, also writes the files for the script."""

    def __init__(self, folder, board_file):
        board = session.load_board(board_file)
        super().__init__(lambda: session.load_board(board_file), session.load_profile(board))
        self.folder = folder

    def run_review(self):
        review = super().run_review()
        session.write_outputs(review, html=self.folder / "review.html", altium=self.folder / "messages.txt")
        return review


def write_rules(folder, board_file):
    """The limits as a rules file. Returns what to tell the user."""
    board = session.load_board(board_file)
    facts = session.load_profile(board)
    maker, declared = facts.fab_for(board)
    target = folder / f"{board.name}.RUL"
    target.write_bytes(rules_export.altium_rules(board, facts).encode("cp1252", errors="replace"))
    if not quiet():
        subprocess.Popen(["explorer.exe", "/select,", str(target)])
    return (f"Written: {target}", f"Limits of {maker['name']}{'' if declared else ' (none is declared in the report, this is the closest one)'}.",
            "To use them: Design > Rules, right-click in the tree on the left, Import Rules, choose the kinds of rules and this file.",
            "Then look at the priorities: your own rules for nets and classes have to come before PiPCB_maker_...")


def work(folder):
    """The second process."""
    action, board_file = read_request(folder)
    if action == "rules":
        answer(folder, 0, *write_rules(folder, board_file))
        return 0
    if action != "review":
        raise ValueError(f"PiPCB.pas asked for {action!r}, which this version does not know.")
    page = Report(folder, board_file)
    page.run_review()
    answer(folder, 0)
    return 0 if quiet() else page.serve()


def run(folder):
    try:
        return work(folder)
    except EXPECTED as error:
        traceback.print_exc()
        answer(folder, 1, error)
    except Exception as error:
        traceback.print_exc()
        answer(folder, 1, f"{type(error).__name__}: {error}", f"This should not happen. Please report it with the file {folder / 'log.txt'}",
               "at https://github.com/mostafapiran/pi-pcb-altium/issues")
    return 1


def main(arguments):
    folder = Path(arguments[0])
    if "--work" in arguments:
        return run(folder)
    done = folder / "done.txt"
    if done.exists():
        done.unlink()
    print(f"Pi PCB for Altium {VERSION}, engine {__version__}: reading the board and checking it ...", flush=True)
    with open(folder / "log.txt", "w", encoding="utf-8") as log:
        worker = subprocess.Popen([sys.executable, "-u", str(Path(__file__).resolve()), str(folder), "--work"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                  creationflags=NO_WINDOW, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    while not done.exists():
        if worker.poll() is not None and not done.exists():
            answer(folder, 1, "The program ended before it was done.", f"Details: {folder / 'log.txt'}")
        time.sleep(0.1)
    if quiet():
        worker.wait()                                   # otherwise it goes on serving the page
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
