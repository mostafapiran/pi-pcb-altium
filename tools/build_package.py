"""Build the archive for the releases page: the folder PiPCB with a Python of its own, ready to use.

    python tools/build_package.py                       dist/PiPCB-Altium-<version>.zip
    python tools/build_package.py --without-python      the same without Python, for people who have one

Python is the embeddable package for 64-bit Windows from python.org, unchanged and with its licence; the download is
compared with the SHA-256 that python.org publishes for it. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import update_engine  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "PiPCB"
STAMP = (2026, 1, 1, 0, 0, 0)                           # one date for every file, so the same sources give the same archive
PYTHON = "3.14.11"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"      # from python-3.14.11-embed-amd64.zip.spdx.json
WINDOWS_LINES = (".pas", ".PrjScr", ".cmd", ".txt")


def version():
    return re.search(r'^VERSION = "([^"]+)"', (FOLDER / "run_review.py").read_text(encoding="utf-8"), re.M).group(1)


def python_files():
    """{name: bytes} of the embeddable Python; the archive is kept in build/ for the next time."""
    kept = ROOT / "build" / PYTHON_URL.rsplit("/", 1)[-1]
    if not kept.exists():
        with urllib.request.urlopen(urllib.request.Request(PYTHON_URL, headers={"User-Agent": "pi-pcb-build"}), timeout=300) as response:
            data = response.read()
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_bytes(data)
    data = kept.read_bytes()
    if hashlib.sha256(data).hexdigest() != PYTHON_SHA256:
        raise SystemExit(f"{kept} is not the file that python.org published; delete it and try again")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {entry.filename: archive.read(entry) for entry in archive.infolist() if not entry.is_dir()}


def content(path):
    data = path.read_bytes().replace(b"\r\n", b"\n") if path.suffix not in (".png",) else path.read_bytes()
    return data.replace(b"\n", b"\r\n") if path.suffix in WINDOWS_LINES else data


def package_files(with_python):
    files = {f"PiPCB/{path.relative_to(FOLDER).as_posix()}": content(path) for path in sorted(FOLDER.rglob("*"))
             if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc" and path.relative_to(FOLDER).parts[0] != "python"}
    files["PiPCB/LICENSE.txt"] = content(ROOT / "LICENSE").replace(b"\n", b"\r\n")
    if with_python:
        files.update({f"PiPCB/python/{name}": data for name, data in python_files().items()})
    return files


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--without-python", action="store_true", help="leave the embedded Python out")
    parser.add_argument("--output", default=str(ROOT / "dist"), help="folder for the archive (default dist/)")
    args = parser.parse_args(argv)
    changed = update_engine.changed()
    if changed:
        raise SystemExit(f"The engine differs from ENGINE.json: {', '.join(changed[:5])}. Run tools/update_engine.py.")
    files = package_files(not args.without_python)
    target = Path(args.output) / f"PiPCB-Altium-{version()}{'-without-python' if args.without_python else ''}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(files):
            entry = zipfile.ZipInfo(name, STAMP)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.create_system, entry.external_attr = 3, 0o644 << 16
            archive.writestr(entry, files[name])
    print(f"wrote {target} ({target.stat().st_size / 1e6:.1f} MB, {len(files)} files, SHA-256 {hashlib.sha256(target.read_bytes()).hexdigest()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
