"""Fast reader for KiCad S-expression files.

A node is a list whose first item is its name: ``["segment", ["start", "1", "2"], ...]``.
Atoms and quoted strings are both returned as ``str``. A run of ``(xy a b)`` points, which
makes up most of a board file with filled zones, is returned as one flat ``Points`` list
``[x0, y0, x1, y1, ...]`` of floats instead of one node per point.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')
_XY_RUN = re.compile(r"(?:\s*\(\s*xy\s+[-+.\deE]+\s+[-+.\deE]+\s*\))+")
_NUMBER = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")
_NAME = re.compile(r"\s*([^\s()\"]+)")
_ESCAPE = re.compile(r"\\(.)")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}

# Sub-trees that no check reads. They are skipped without building nodes.
SKIPPED = frozenset({
    "model", "embedded_files", "embedded_fonts", "image", "render_cache", "teardrops",
    "pcbplotparams", "dimension", "target", "component_classes",
})


class Points(list):
    """A flat list of coordinates: x0, y0, x1, y1, ..."""

    def pairs(self):
        return list(zip(self[0::2], self[1::2]))


class SexprError(ValueError):
    """The text is not a complete S-expression."""


def _unescape(text):
    return _ESCAPE.sub(lambda match: _ESCAPES.get(match.group(1), match.group(1)), text)


def _skip(text, position):
    """Return the position after the closing parenthesis of a list whose name was just read."""
    depth = 1
    match_token = _TOKEN.match
    while depth:
        token = match_token(text, position)
        if token is None:
            raise SexprError(f"unclosed list at {position}")
        position = token.end()
        if token.group(1):
            depth += 1
        elif token.group(2):
            depth -= 1
    return position


def parse(text, skipped=SKIPPED):
    """Parse one S-expression and return its root node."""
    stack = [[]]
    position = 0
    length = len(text)
    match_token = _TOKEN.match
    match_name = _NAME.match
    match_run = _XY_RUN.match
    while position < length:
        token = match_token(text, position)
        if token is None:
            if text[position:].strip():
                raise SexprError(f"unexpected text at {position}: {text[position:position + 40]!r}")
            break
        position = token.end()
        if token.group(1):
            name = match_name(text, position)
            if name is None:
                stack.append([])
                continue
            word = name.group(1)
            if word in skipped:
                position = _skip(text, name.end())
                continue
            node = [word]
            position = name.end()
            if word == "pts" or word == "polyline":
                run = match_run(text, position)
                if run is not None:
                    numbers = _NUMBER.findall(text, position, run.end())
                    node.append(Points(map(float, numbers)))
                    position = run.end()
            stack.append(node)
        elif token.group(2):
            if len(stack) < 2:
                raise SexprError(f"unbalanced parenthesis at {position}")
            node = stack.pop()
            stack[-1].append(node)
        elif token.group(3) is not None:
            value = token.group(3)
            stack[-1].append(_unescape(value) if "\\" in value else value)
        else:
            stack[-1].append(token.group(4))
    if len(stack) != 1 or not stack[0]:
        raise SexprError("incomplete S-expression")
    return stack[0][0]


def children(node, name):
    """All direct child nodes with this name."""
    return [child for child in node if type(child) is list and child and child[0] == name]


def child(node, name):
    """The first direct child node with this name, or None."""
    for item in node:
        if type(item) is list and item and item[0] == name:
            return item
    return None


def value(node, name, default=None):
    """The first atom of a child node: ``value(["via", ["size", "0.6"]], "size") == "0.6"``."""
    found = child(node, name)
    if found is None or len(found) < 2 or type(found[1]) is not str:
        return default
    return found[1]


def number(node, name, default=None):
    """The first atom of a child node as a float."""
    text = value(node, name)
    if text is None:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def point(node, name):
    """The first two atoms of a child node as (x, y), or None."""
    found = child(node, name)
    if found is None or len(found) < 3:
        return None
    return float(found[1]), float(found[2])


def flag(node, name, default=False):
    """A boolean written as ``(name yes)``, ``(name no)``, ``(name)`` or the bare atom ``name``."""
    found = child(node, name)
    if found is None:
        return True if name in node[1:] else default
    if len(found) < 2:
        return True
    return found[1] not in ("no", "false", "none")
