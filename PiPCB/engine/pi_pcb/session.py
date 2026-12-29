"""What one review session does, shared by the command line, the page and the KiCad plugin."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import altium_file, altium_project, engine, kicad_file, report
from . import profile as profile_module

BOARD_FILES = (".kicad_pcb", ".kicad_pro", ".pcbdoc", ".prjpcb")


def load_board(path, variant=None):
    """Read a board of either program: .kicad_pcb or .kicad_pro, .PcbDoc or .PrjPcb."""
    path = Path(path)
    if altium_file.is_altium_board(path) or altium_project.is_project(path):
        return altium_project.load(path, variant)
    if path.suffix.lower() not in BOARD_FILES:
        raise kicad_file.BoardReadError(f"{path.name} is not a board this program reads ({', '.join(BOARD_FILES)}). `pi-pcb import` converts EAGLE, PADS and others with KiCad.")
    if variant:
        raise kicad_file.BoardReadError("Only Altium projects have variants here; KiCad marks parts as not placed in the board itself.")
    return kicad_file.load_board(path)


def load_profile(board, given=None):
    """The profile named, else pi-pcb.json beside the board, else an empty one."""
    if given:
        return profile_module.load(given)
    beside = profile_module.beside(board.path)
    return profile_module.load(beside) if beside else profile_module.Profile()


def review_file(path, profile_path=None, only=None, progress=None):
    board = load_board(path)
    return engine.run(board, load_profile(board, profile_path), only, progress)


def save_profile(board, data):
    """Write the profile beside the board, keeping the previous one as pi-pcb.json.bak."""
    if not board.path:
        raise ValueError("The board was never saved, so there is no folder to keep the profile in.")
    profile_module.from_dict(data)                      # refuse what could not be read back
    target = Path(board.path).parent / profile_module.FILE_NAME
    if target.exists():
        shutil.copyfile(target, target.with_suffix(".json.bak"))
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def kicad_cli():
    """KiCad's command line program: on the PATH, else in its usual folders."""
    found = shutil.which("kicad-cli")
    if found:
        return found
    for base in (Path("C:/Program Files/KiCad"), Path("/Applications/KiCad/KiCad.app/Contents/MacOS")):
        if base.exists():
            candidates = [base / "kicad-cli"] + sorted(base.glob("*/bin/kicad-cli.exe"), reverse=True)
            for candidate in candidates:
                if candidate.exists():
                    return str(candidate)
    return None


def run_drc(board_path, cli=None):
    """KiCad's own design rules check of a saved board as {type: count} plus the unconnected count."""
    cli = cli or kicad_cli()
    if not cli:
        raise FileNotFoundError("kicad-cli was not found. Install KiCad or put kicad-cli on the PATH.")
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "drc.json"
        result = subprocess.run([cli, "pcb", "drc", "--format", "json", "--severity-all", "--output", str(output), str(board_path)],
                                capture_output=True, text=True, timeout=600)
        if not output.exists():
            raise RuntimeError(f"kicad-cli could not check the board: {(result.stderr or result.stdout).strip()[-400:]}")
        data = json.loads(output.read_text(encoding="utf-8"))
    counts = {}
    for violation in data.get("violations", []):
        key = f"{violation['severity']}: {violation['type']}"
        counts[key] = counts.get(key, 0) + 1
    return {"kicad_version": data.get("kicad_version", ""), "unconnected": len(data.get("unconnected_items", [])), "violations": counts}


def import_board(source, target, cli=None):
    """Convert a board of another program (Altium, EAGLE, PADS, ...) into a KiCad board with KiCad's importer."""
    cli = cli or kicad_cli()
    if not cli:
        raise FileNotFoundError("kicad-cli was not found. Install KiCad or put kicad-cli on the PATH.")
    result = subprocess.run([cli, "pcb", "import", "--output", str(target), str(source)], capture_output=True, text=True, timeout=600)
    if result.returncode or not Path(target).exists():
        raise RuntimeError(f"KiCad could not import {source}: {(result.stderr or result.stdout).strip()[-400:]}")
    return Path(target)


def write_outputs(review, html=None, json_path=None, markdown=None, language=None, altium=None):
    """Write the reports that were asked for; returns the paths written."""
    language = language or review.profile.language
    written = []
    page = os.path.abspath(html) if html else ""
    for path, text, encoding in ((html, lambda: report.page(review), "utf-8"), (json_path, lambda: report.to_json(review), "utf-8"),
                                 (markdown, lambda: report.to_markdown(review, language), "utf-8"), (altium, lambda: report.to_altium(review, page), "ascii")):
        if path:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text().encode(encoding))
            written.append(path)
    return written
