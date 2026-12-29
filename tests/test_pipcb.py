"""The script and the program behind it.

ScriptInPascal compiles PiPCB.pas with Free Pascal against a stand-in for Altium's interface (altium_api.pas, which
follows Altium's documentation) and, on Windows, runs it with the real PiPCB.cmd and engine. That checks the
syntax and the logic, not Altium itself. Free Pascal is fpc on the PATH, or its path in PI_PCB_FPC, with a folder of
units in PI_PCB_FPC_UNITS when it does not know its own.

    python -m unittest discover -s tests
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDER = HERE.parent / "PiPCB"
sys.path[:0] = [str(FOLDER), str(HERE.parent / "tools")]
sys.dont_write_bytecode = True

import run_review  # noqa: E402
import update_engine  # noqa: E402
from pi_pcb import report  # noqa: E402

FPC = os.environ.get("PI_PCB_FPC") or shutil.which("fpc")
WINDOWS = os.name == "nt"
MILLIMETRE = 1 / 2.54e-6                                # Altium's units in a millimetre
VIA = ((25.4 + 45) * MILLIMETRE, (25.4 + 20) * MILLIMETRE)  # the weak via of boards/supply.PcbDoc, seen from Altium's absolute zero


class Workplace:
    """A folder with a copy of the test board, its name full of what file names may hold, and Altium's application data."""

    def __init__(self, name="\u0628\u0631\u062f's (1) & more", board="main \u00e9 5%.PcbDoc"):
        self.root = Path(tempfile.mkdtemp(prefix="pipcb "))
        self.boards = self.root / name
        shutil.copytree(HERE / "boards", self.boards)
        self.board = self.boards / board
        (self.boards / "supply.PcbDoc").rename(self.board)
        project = self.boards / "supply.PrjPcb"
        project.write_bytes(project.read_bytes().replace(b"supply.PcbDoc", board.encode("utf-8")))
        self.data = self.root / "Altium Designer {0F1E}"
        self.data.mkdir()
        self.answers = self.data / "PiPCB"

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        shutil.rmtree(self.root, ignore_errors=True)

    def request(self, action):
        self.answers.mkdir(exist_ok=True)
        (self.answers / "request.txt").write_bytes(f"PiPCB 1\r\n{action}\r\n{report.spelled_out(self.board)}\r\n".encode("ascii"))
        return self.answers

    def answer(self):
        return (self.answers / "done.txt").read_bytes().decode("ascii").splitlines()

    def messages(self):
        return [line.split("\t") for line in (self.answers / "messages.txt").read_bytes().decode("ascii").splitlines()]


class Program(unittest.TestCase):
    """run_review.py without the script."""

    def setUp(self):
        os.environ["PI_PCB_NO_BROWSER"] = "1"
        self.addCleanup(os.environ.pop, "PI_PCB_NO_BROWSER", None)

    def test_review(self):
        with Workplace() as place:
            self.assertEqual(run_review.main([str(place.request("review"))]), 0)
            self.assertEqual(place.answer(), ["0"])
            head, *findings = place.messages()
            self.assertEqual(head[:3], ["PiPCB", "1", "Fix before ordering"])
            self.assertEqual(head[5], report.spelled_out(place.board))
            self.assertEqual(report.read_out(head[5]), str(place.board))
            narrow = next(line for line in findings if line[1] == "PWR-01")
            self.assertEqual(narrow[0], "Error")
            self.assertIn("+5V carries 1.6 A", narrow[6])
            self.assertIn("<html", (place.answers / "review.html").read_text(encoding="utf-8"))

    def test_rules(self):
        with Workplace(board="main.PcbDoc") as place:
            self.assertEqual(run_review.main([str(place.request("rules"))]), 0)
            code, *lines = place.answer()
            self.assertEqual(code, "0")
            self.assertIn("main.RUL", lines[0])
            self.assertIn("JLCPCB", lines[1])
            self.assertIn(b"NAME=PiPCB_maker_width", (place.answers / "main.RUL").read_bytes())

    def test_failures_are_told(self):
        with Workplace() as place:
            folder = place.request("review")
            place.board.write_bytes(b"|RECORD=Board|")
            run_review.main([str(folder)])
            code, reason, *rest = place.answer()
            self.assertEqual(code, "1")
            self.assertIn("ASCII", reason)
            self.assertIn("Traceback", (folder / "log.txt").read_text(encoding="utf-8"))
            place.board.unlink()
            run_review.main([str(folder)])
            self.assertIn("No such board", place.answer()[1])
            (folder / "request.txt").write_text("PiPCB 9\n", encoding="ascii")
            run_review.main([str(folder)])
            self.assertIn("different versions", place.answer()[1])
            (folder / "request.txt").write_text("PiPCB 1\ndance\nx\n", encoding="ascii")
            run_review.main([str(folder)])
            self.assertIn("dance", place.answer()[1])

    def test_review_again_in_the_page_renews_the_messages(self):
        with Workplace() as place:
            page = run_review.Report(place.request("review"), place.board)
            page.run_review()
            before = place.messages()
            threading.Thread(target=page.httpd.serve_forever, daemon=True).start()
            try:
                body = json.dumps({"profile": {"schema": "pi-pcb/profile/1", "fab": "jlcpcb-2layer", "nets": {"+5V": {"current": 0.5}}}}).encode("utf-8")
                request = urllib.request.Request(page.base + "/review", data=body, headers={"X-Pi-PCB-Token": page.token})
                with urllib.request.urlopen(request, timeout=60) as reply:
                    self.assertEqual(json.loads(reply.read())["review"]["board"]["editor"], "altium")
            finally:
                page.httpd.shutdown()
                page.httpd.server_close()
            self.assertIn("PWR-01", [line[1] for line in before])
            self.assertNotIn("PWR-01", [line[1] for line in place.messages()])      # half an ampere is no trouble

    @unittest.skipUnless(WINDOWS, "PiPCB.cmd runs on Windows")
    def test_the_launcher(self):
        with Workplace() as place:
            environment = {**os.environ, "PI_PCB_PYTHON": sys.executable}
            folder = place.request("review")
            command = f'cmd.exe /c ""{FOLDER / "PiPCB.cmd"}" "{folder}""'               # as PiPCB.pas builds it
            subprocess.run(command, env=environment, check=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(place.answer(), ["0"])
            (folder / "done.txt").unlink()
            bare = {"SystemRoot": os.environ["SystemRoot"], "PATH": os.path.join(os.environ["SystemRoot"], "System32"), "ProgramFiles": str(place.root)}
            if not (FOLDER / "python").exists():
                subprocess.run(command, env=bare, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
                self.assertEqual(place.answer()[0], "1")
                self.assertIn("Python 3.9 or later was not found", place.answer()[1])


class Engine(unittest.TestCase):
    def test_the_copy_is_unchanged(self):
        self.assertEqual(update_engine.changed(), [])


class Language(unittest.TestCase):
    """DelphiScript is less than Delphi, and an unknown name stops the whole script. Free Pascal knows more than Altium does, so this looks at the names."""

    KEYWORDS = "and begin const do else end exit false for function if mod nil not of or procedure repeat result then to true until var while".split()
    TYPES = "boolean integer string tstringlist ipcb_board iserverdocument imessagesmanager".split()       # ignored by DelphiScript
    # https://www.altium.com/documentation/altium-designer/scripting/delphiscript/functions
    ROUTINES = "confirmnoyes copy length mkdir ord pos quotedstr runapplication showerror showinfo trim".split()
    # used by the published scripts of https://github.com/Altium-Designer-addons/scripts-libraries
    COMMUNITY = "clientapi_specialfolder_altiumapplicationdata deletefile directoryexists extractfilename extractfilepath fileexists getrunningscriptprojectname inttostr sleep".split()
    STRING_LIST = "add count create free loadfromfile savetofile strings".split()
    # https://docs.developer.altium.com/ad-sdk-docs/ (IClient, IServerDocument, IPCB_ServerInterface, IPCB_Board, IWorkspace, IDXPMessagesManager)
    INTERFACES = ("addmessage beginupdate clearmessagesofclass client dm_messagesmanager dm_showmessageview dofilesave endupdate filename getcurrentpcbboard getdocumentbypath "
                  "getworkspace modified pcbserver").split()

    @staticmethod
    def names(text):
        text = re.sub(r"\{.*?\}|//[^\n]*", " ", text, flags=re.S)
        return re.sub(r"'(?:[^'\n]|'')*'", " ' ", text)

    def test_only_documented_names(self):
        text = self.names((FOLDER / "PiPCB.pas").read_text(encoding="ascii"))
        own = {name.lower() for name in re.findall(r"(?:Function|Procedure)\s+(\w+)", text)}
        own |= {name.strip().lower() for names in re.findall(r"([\w\s,]+):\s*(?:%s)\b" % "|".join(self.TYPES), text, re.I) for name in re.split(r"[,\s]+", names) if name.strip()}
        own |= {name.lower() for name in re.findall(r"(\w+)\s*=\s*\d+;", text)}
        documented = {*self.ROUTINES, *self.COMMUNITY, *self.STRING_LIST, *self.INTERFACES}
        used = {name.lower() for name in re.findall(r"(?<![#\w])[A-Za-z_]\w*", text)}
        self.assertEqual(sorted(used - own - documented - {*self.KEYWORDS, *self.TYPES}), [])
        self.assertEqual(sorted(documented - used), [])                                         # the lists name what is used, nothing more
        self.assertIsNone(re.search(r"[@^]|:=\s*\[", text))                                   # neither pointers nor sets

    def test_only_procedures_to_run_have_no_parameter(self):
        """Altium's list of scripts shows every procedure without a parameter."""
        text = self.names((FOLDER / "PiPCB.pas").read_text(encoding="ascii"))
        self.assertEqual(re.findall(r"^(?:Procedure|Function)\s+(\w+)\s*[;:]", text, re.M), ["ReviewBoard", "ShowFindings", "OpenReport", "WriteRules"])

    def test_line_ends_of_windows(self):
        for name in ("PiPCB.pas", "PiPCB.PrjScr", "PiPCB.cmd"):
            data = (FOLDER / name).read_bytes()
            self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), name)
            self.assertTrue(data.isascii(), name)


def compile_pascal(source, folder):
    """Compile a program with Free Pascal; the stand-in for Altium is found beside the tests."""
    units = os.environ.get("PI_PCB_FPC_UNITS")
    command = [FPC, "-l-", "-ve", f"-FE{folder}", f"-FU{folder}", f"-Fu{HERE}", *([f"-Fu{units}"] if units else []), str(source)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode:
        raise AssertionError(f"Free Pascal refused {source}:\n{result.stdout}{result.stderr}")
    return Path(folder) / (Path(source).stem + (".exe" if WINDOWS else ""))


@unittest.skipUnless(FPC, "Free Pascal is not installed")
class ScriptInPascal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.output = tempfile.mkdtemp(prefix="pipcb-pascal-")
        cls.addClassCleanup(shutil.rmtree, cls.output, ignore_errors=True)
        cls.runner = compile_pascal(HERE / "script_runner.pas", cls.output)

    def run_script(self, place, procedure, board=None, modified=False, answers="", run=True, program=None):
        """The calls that the script made: [[what, field, ...], ...]"""
        log = place.root / "calls.txt"
        log.unlink(missing_ok=True)
        environment = {**os.environ, "MOCK_LOG": str(log), "MOCK_APPDATA": str(place.data), "MOCK_PROJECT": str(FOLDER / "PiPCB.PrjScr"), "MOCK_BOARD": str(place.board) if board is None else board,
                       "MOCK_MODIFIED": "yes" if modified else "no", "MOCK_ANSWERS": answers, "MOCK_RUN": "yes" if run else "no", "PI_PCB_NO_BROWSER": "1", "PI_PCB_PYTHON": sys.executable}
        subprocess.run([str(program or self.runner), procedure], env=environment, check=True, timeout=120)
        return [line.split("\t") for line in log.read_bytes().decode("utf-8").split("\n")[:-1]] if log.exists() else []

    def test_it_compiles(self):
        self.assertTrue(self.runner.exists())

    @unittest.skipUnless(WINDOWS, "the script's file names are those of Windows")
    def test_review_from_start_to_double_click(self):
        with Workplace() as place:
            calls = self.run_script(place, "ReviewBoard", modified=True, answers="y")
            kinds = [call[0] for call in calls]
            self.assertEqual(kinds[:3], ["question", "save", "run"])
            self.assertEqual(calls[1][1:], [str(place.board), ""])
            self.assertNotIn("error", kinds)
            self.assertEqual((kinds.count("begin"), kinds.count("end"), kinds[-1]), (1, 1, "panel"))
            cleared = {call[1] for call in calls if call[0] == "clear"}
            messages = [call[1:] for call in calls if call[0] == "message"]
            self.assertLessEqual({message[0] for message in messages}, cleared)          # what it adds it also takes away
            self.assertEqual(messages[0][0], "[Pi PCB]")
            self.assertTrue(messages[0][1].startswith("Fix before ordering: safety 0, error 2"), messages[0])
            by_source = {message[2]: message for message in messages}
            wide = by_source["Pi PCB PWR-01"]
            self.assertEqual((wide[0], wide[3], wide[6]), ("[Pi PCB Error]", place.board.name, "165"))
            via = by_source["Pi PCB PWR-02"]
            self.assertEqual((via[0], via[4], via[6]), ("[Pi PCB Warning]", "ScriptingSystem:RunScriptText", "163"))
            self.assertIn("its vias at (45, 20)", via[1])
            ground = by_source["Pi PCB EMC-02"]
            self.assertEqual((ground[0], ground[4], ground[5], ground[6]), ("[Pi PCB Hint]", "", "", "164"))

            # the double click: Altium runs the text after "Text=" as a script
            self.assertTrue(via[5].startswith("Text=Begin "))
            self.assertNotIn("|", via[5])                                               # would end the parameter
            source = Path(self.output) / "double_click.pas"
            source.write_text("program double_click;\n{$mode delphiunicode}\n{$codepage utf8}\nuses altium_api;\nBegin\n" + via[5][len("Text="):] + "\nEnd.\n", encoding="utf-8")
            clicked = self.run_script(place, "", program=compile_pascal(source, self.output))
            self.assertEqual([call[0] for call in clicked], ["open", "show", "zoom"])
            self.assertEqual(clicked[0][1:], ["PCB", str(place.board)])
            left, low, right, high = map(int, clicked[2][2:])
            self.assertAlmostEqual((left + right) / 2, VIA[0], delta=0.01 * MILLIMETRE)
            self.assertAlmostEqual((low + high) / 2, VIA[1], delta=0.01 * MILLIMETRE)
            self.assertTrue(left < right and low < high)

            # shown again without a new review
            again = self.run_script(place, "ShowFindings", run=False)
            self.assertEqual([call for call in again if call[0] == "message"], [call for call in calls if call[0] == "message"])

    @unittest.skipUnless(WINDOWS, "the script's file names are those of Windows")
    def test_rules_and_failures(self):
        with Workplace(board="main.PcbDoc") as place:
            calls = self.run_script(place, "WriteRules")
            self.assertEqual([call[0] for call in calls], ["run", "info"])
            self.assertIn("main.RUL", calls[1][1])
            place.board.write_bytes(b"|RECORD=Board|")
            calls = self.run_script(place, "ReviewBoard")
            self.assertEqual([call[0] for call in calls], ["run", "error"])
            self.assertIn("ASCII", calls[1][1])

    @unittest.skipUnless(WINDOWS, "the script's file names are those of Windows")
    def test_what_the_user_is_told(self):
        with Workplace() as place:
            for board, procedure, words in (("-", "ReviewBoard", "Open a board"), ("", "ReviewBoard", "Open a board"), ("", "ShowFindings", "Open the board"),
                                            (str(place.root / "new.PcbDoc"), "WriteRules", "never saved"), (None, "ShowFindings", "no review"), (None, "OpenReport", "no report")):
                calls = self.run_script(place, procedure, board=board, run=False)
                self.assertEqual([call[0] for call in calls], ["error"], (board, procedure))
                self.assertIn(words, calls[0][1])
            other = place.request("review")
            (other / "messages.txt").write_bytes(b"PiPCB\t1\tReviewed\t\t\tC:\\other.PcbDoc\r\n")
            calls = self.run_script(place, "ShowFindings", run=False)
            self.assertEqual(([call[0] for call in calls], "another board" in calls[0][1]), (["error"], True))

    @unittest.skipUnless(WINDOWS, "the script's file names are those of Windows")
    def test_not_saved_on_request(self):
        with Workplace() as place:
            answers, over = place.request("review"), threading.Event()

            def answer_later():
                """Plays the program, which MOCK_RUN=no keeps from starting."""
                while not over.is_set():
                    if not (answers / "done.txt").exists() and "review" in (answers / "request.txt").read_text(encoding="ascii"):
                        (answers / "messages.txt").write_bytes(f"PiPCB\t1\tReviewed\tnothing\t\t{report.spelled_out(place.board)}\r\n".encode("ascii"))
                        run_review.answer(answers, 0)
                    time.sleep(0.05)

            helper = threading.Thread(target=answer_later)
            helper.start()
            try:
                calls = self.run_script(place, "ReviewBoard", modified=True, answers="n", run=False)
            finally:
                over.set()
                helper.join()
            self.assertEqual([call[0] for call in calls][:2], ["question", "run"])          # no "save"
            self.assertEqual(re.findall(r'"([^"]+)"', calls[1][1]), [str(FOLDER / "PiPCB.cmd"), str(place.answers)])
            self.assertEqual([call[1:3] for call in calls if call[0] == "message"], [["[Pi PCB]", "Reviewed: nothing"]])


if __name__ == "__main__":
    unittest.main()
