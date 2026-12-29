"""Read OLE compound files (MS-CFB), the container of Altium's .PcbDoc and .SchDoc.

A compound file is a small file system in one file: sectors chained through an allocation table, a
directory, and a second, finer table for short streams. Only reading is needed here, standard library
only, so the reader also runs where no other package can be installed.
"""
from __future__ import annotations

import struct

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_LAST_REGULAR = 0xFFFFFFFA                      # larger numbers mark free sectors, table sectors and chain ends
_STREAM, _STORAGE, _ROOT = 2, 1, 5
_NOTHING = 0xFFFFFFFF


class CompoundFileError(ValueError):
    """The file is not a compound file, or its tables are damaged."""


class CompoundFile:
    """The streams of a compound file by path, for example ``read("Nets6/Data")``. Names ignore case."""

    def __init__(self, data):
        if data[:8] != SIGNATURE:
            raise CompoundFileError("not a compound file")
        if len(data) < 512:
            raise CompoundFileError("the header is cut off")
        self.data = data
        major, _order, shift, mini_shift = struct.unpack_from("<HHHH", data, 26)
        if major not in (3, 4) or shift not in (9, 12) or mini_shift != 6:
            raise CompoundFileError(f"unknown layout: version {major}, sector shift {shift}")
        self.version, self.sector_size, self.mini_size = major, 1 << shift, 1 << mini_shift
        (_table_sectors, first_directory, _signature, self.cutoff, first_mini, _mini_sectors, first_extra,
         _extra_sectors) = struct.unpack_from("<IIIIIIII", data, 44)
        self.table = self._allocation_table(first_extra)
        self.mini_table = self._numbers(self._chain(first_mini))
        self.entries = {}                       # lower-case path -> (path, first sector, size)
        self.storages = []
        self._mini_stream = b""
        self._read_directory(b"".join(self._sector(number) for number in self._chain(first_directory)))

    # ---- sectors ------------------------------------------------------------------------------

    def _sector(self, number):
        start = (number + 1) * self.sector_size
        piece = self.data[start:start + self.sector_size]
        if not piece:
            raise CompoundFileError(f"sector {number} lies behind the end of the file")
        return piece

    def _numbers(self, sectors):
        joined = b"".join(self._sector(number) for number in sectors)
        return struct.unpack(f"<{len(joined) // 4}I", joined[:len(joined) // 4 * 4])

    def _allocation_table(self, extra):
        """The table's own sectors: 109 are named in the header, more in a chain of extra sectors."""
        sectors = [number for number in struct.unpack_from("<109I", self.data, 76) if number <= _LAST_REGULAR]
        per_sector, seen = self.sector_size // 4, set()
        while extra <= _LAST_REGULAR and extra not in seen:
            seen.add(extra)
            numbers = struct.unpack(f"<{per_sector}I", self._sector(extra).ljust(self.sector_size, b"\xff"))
            sectors += [number for number in numbers[:-1] if number <= _LAST_REGULAR]
            extra = numbers[-1]
        return self._numbers(sectors)

    def _chain(self, first, table=None):
        table = self.table if table is None else table
        chain, number, seen = [], first, set()
        while number <= _LAST_REGULAR:
            if number in seen or number >= len(table):
                raise CompoundFileError("a chain of sectors is broken")
            seen.add(number)
            chain.append(number)
            number = table[number]
        return chain

    # ---- directory ----------------------------------------------------------------------------

    def _read_directory(self, directory):
        records = []
        for start in range(0, len(directory) - 127, 128):
            length, kind = struct.unpack_from("<HB", directory, start + 64)
            left, right, child = struct.unpack_from("<III", directory, start + 68)
            first, size = struct.unpack_from("<IQ", directory, start + 116)
            name = directory[start:start + max(0, min(length, 64) - 2)].decode("utf-16-le", errors="replace")
            records.append((name, kind, left, right, child, first, size if self.version == 4 else size & 0xFFFFFFFF))
        if not records or records[0][1] != _ROOT:
            raise CompoundFileError("the directory has no root")
        root = records[0]
        if root[5] <= _LAST_REGULAR:
            self._mini_stream = b"".join(self._sector(number) for number in self._chain(root[5]))[:root[6]]
        waiting, seen = [(root[4], "")], set()
        while waiting:                          # each storage keeps its members in a binary tree
            number, folder = waiting.pop()
            if number == _NOTHING or number in seen or number >= len(records):
                continue
            seen.add(number)
            name, kind, left, right, child, first, size = records[number]
            waiting += [(left, folder), (right, folder)]
            path = f"{folder}{name}"
            if kind == _STREAM:
                self.entries[path.lower()] = (path, first, size)
            elif kind == _STORAGE:
                self.storages.append(path)
                waiting.append((child, path + "/"))

    # ---- questions ----------------------------------------------------------------------------

    def __contains__(self, path):
        return path.lower() in self.entries

    @property
    def paths(self):
        return sorted(path for path, _first, _size in self.entries.values())

    def read(self, path, default=None):
        """The bytes of a stream; ``default`` when there is none of that name, or an error without a default."""
        entry = self.entries.get(path.lower())
        if entry is None:
            if default is not None:
                return default
            raise CompoundFileError(f"no stream {path}")
        _name, first, size = entry
        if not size:
            return b""
        if size < self.cutoff:
            mini, step = self._mini_stream, self.mini_size
            return b"".join(mini[number * step:(number + 1) * step] for number in self._chain(first, self.mini_table))[:size]
        return b"".join(self._sector(number) for number in self._chain(first))[:size]
