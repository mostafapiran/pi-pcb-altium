"""The board open in a running KiCad, through its official IPC API (package kicad-python).

KiCad hands the plugin its address in KICAD_API_SOCKET and KICAD_API_TOKEN; started from a
terminal, kicad-python finds the default socket of the one KiCad that runs.

Only reading and marking happen here. Nothing on the board is changed.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import kicad_file


class LiveError(RuntimeError):
    """KiCad cannot be reached or does not answer; the message says what to do."""


def marker_kind(severity):
    """How a finding shows in KiCad's design rules window: "error" or "warning".

    KiCad 10 files every injected marker that is not a warning under errors, hints included,
    so only errors and safety findings go in as errors.
    """
    return "error" if severity in ("safety", "error") else "warning"


def marker_message(finding):
    """The text of a marker; hints say so, since KiCad has no class of its own for them."""
    label = " (hint)" if finding.severity == "info" else ""
    return f"Pi PCB {finding.check}{label}: {finding.message('en')}"


def _connect():
    try:
        from kipy import KiCad
    except ImportError as error:
        raise LiveError("The package kicad-python is missing. In KiCad it is installed with the plugin; elsewhere run: pip install kicad-python") from error
    try:
        kicad = KiCad(client_name="pi-pcb", timeout_ms=60000)     # a large board takes seconds to hand over
        kicad.get_version()
        return kicad
    except Exception as error:
        raise LiveError("KiCad does not answer. Open the board in the PCB editor and switch on Preferences > Plugins > Enable KiCad API. "
                        f"({type(error).__name__}: {error})") from error


class LiveBoard:
    """One open board: read it, select items in it, put markers on it."""

    def __init__(self):
        self.kicad = _connect()
        try:
            self.board = self.kicad.get_board()
        except Exception as error:
            raise LiveError(f"No board is open in KiCad's PCB editor. ({type(error).__name__}: {error})") from error
        self._items = None

    @property
    def path(self):
        """Where the board file is on disk, or None when it was never saved."""
        try:
            project = self.board.get_project()
            candidate = Path(project.path) / self.board.document.board_filename
            return candidate if candidate.exists() else None
        except Exception:
            return None

    def read(self):
        """The board as it is in the editor, unsaved changes included."""
        text = self.board.get_as_string()
        path = self.path
        project_text = None
        if path is not None:
            project = path.with_suffix(".kicad_pro")
            project_text = project.read_text(encoding="utf-8", errors="replace") if project.exists() else None
        board = kicad_file.board_from_text(text, project_text, source=f"live: {path.name if path else self.board.document.board_filename}")
        board.name = path.stem if path else Path(self.board.document.board_filename).stem or "untitled"
        board.path = str(path) if path else ""
        self._items = None
        return board

    def _find(self, identifiers):
        """Board items by KiCad's identifier. KiCad 10 looks them up directly; KiCad 9 is searched once."""
        try:
            from kipy.proto.common.types import base_types_pb2
            wanted = []
            for identifier in identifiers:
                kiid = base_types_pb2.KIID()
                kiid.value = identifier
                wanted.append(kiid)
            return list(self.board.get_items_by_id(wanted))
        except Exception:
            pass
        if self._items is None:
            table = {}
            for read in ("get_tracks", "get_vias", "get_pads", "get_zones", "get_footprints", "get_shapes", "get_text"):
                try:
                    for item in getattr(self.board, read)():
                        table[str(item.id.value)] = item
                except Exception:
                    continue
            self._items = table
        return [self._items[identifier] for identifier in identifiers if identifier in self._items]

    def select(self, identifiers, zoom=True):
        """Select items in the editor and bring them into view. Returns how many were found."""
        items = self._find([identifier for identifier in identifiers if identifier])
        self.board.clear_selection()
        if items:
            self.board.add_to_selection(items)
            if zoom:
                try:
                    self.board.focus_on_items(items)    # KiCad 11
                except Exception:
                    try:                                # an action of the editor, not part of the stable API
                        self.kicad.run_action("common.Control.zoomFitSelection")
                    except Exception:
                        pass
        return len(items)

    def mark(self, findings, most=200):
        """Add one marker per finding to KiCad's design rules window. Returns how many were added.

        Markers are not part of the board's copper, but KiCad counts adding them as a change to the
        board. Running this again adds them again; Delete All Markers in that window clears them.
        """
        from kipy.proto.board import board_commands_pb2
        severities = {"error": board_commands_pb2.DRS_ERROR, "warning": board_commands_pb2.DRS_WARNING}
        added = 0
        for finding in findings[:most]:
            command = board_commands_pb2.InjectDrcError()
            command.board.CopyFrom(self.board.document)
            command.severity = severities[marker_kind(finding.severity)]
            command.message = marker_message(finding)
            if finding.at:
                command.position.x_nm = int(finding.at[0] * 1e6)
                command.position.y_nm = int(finding.at[1] * 1e6)
            for identifier in finding.items[:20]:
                command.items.add().value = identifier
            try:
                self.board.client.send(command, board_commands_pb2.InjectDrcErrorResponse)
                added += 1
            except Exception as error:
                if not added:
                    raise LiveError(f"This KiCad does not take markers from plugins. ({type(error).__name__}: {error})") from error
        return added


def running_inside_kicad():
    return bool(os.environ.get("KICAD_API_SOCKET"))
