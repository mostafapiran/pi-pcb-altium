"""Copy the review engine from a checkout of Pi PCB into PiPCB/engine.

    python tools/update_engine.py ../pi-pcb      copy src/pi_pcb of that folder and note where it came from
    python tools/update_engine.py --check        compare the copy with its note (exit code 1 when it was changed here)

The engine is developed in https://github.com/mostafapiran/pi-pcb. This repository keeps an unchanged copy, so that
the folder PiPCB works as it is downloaded. Mend faults there, then copy again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

ENGINE = Path(__file__).resolve().parent.parent / "PiPCB" / "engine"
NOTE = ENGINE / "ENGINE.json"
SOURCE = "https://github.com/mostafapiran/pi-pcb"


def files_of(folder):
    return {path.relative_to(folder).as_posix(): path for path in sorted(folder.rglob("*")) if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"}


def digests(folder):
    return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files_of(folder).items()}


def git(folder, *arguments):
    return subprocess.run(["git", "-C", str(folder), *arguments], capture_output=True, text=True, check=True).stdout.strip()


def update(checkout):
    source = checkout / "src" / "pi_pcb"
    version = re.search(r'__version__ = "([^"]+)"', (source / "__init__.py").read_text(encoding="utf-8")).group(1)
    try:
        commit = git(checkout, "rev-parse", "HEAD")
        if git(checkout, "status", "--porcelain", "--", "src/pi_pcb"):
            commit += " with changes that are not committed"
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    if ENGINE.exists():
        shutil.rmtree(ENGINE)
    for name, path in files_of(source).items():
        target = ENGINE / "pi_pcb" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    note = {"about": "An unchanged copy of the engine; see tools/update_engine.py.", "source": SOURCE, "version": version, "commit": commit, "files": digests(ENGINE / "pi_pcb")}
    NOTE.write_bytes((json.dumps(note, indent=1) + "\n").encode("utf-8"))
    print(f"engine {version} ({commit}), {len(note['files'])} files")


def changed():
    """The files that differ from the note."""
    noted, here = json.loads(NOTE.read_text(encoding="utf-8"))["files"], digests(ENGINE / "pi_pcb")
    return sorted(name for name in set(noted) | set(here) if noted.get(name) != here.get(name))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("checkout", nargs="?", help="folder of a Pi PCB checkout")
    parser.add_argument("--check", action="store_true", help="only compare the copy with its note")
    args = parser.parse_args(argv)
    if args.checkout and not args.check:
        update(Path(args.checkout).resolve())
        return 0
    if not args.check:
        parser.error("name the folder of a Pi PCB checkout, or add --check")
    found = changed()
    print("\n".join(["The engine was changed here:", *found]) if found else "The engine is as it was copied.")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
