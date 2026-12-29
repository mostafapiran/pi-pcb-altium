"""The design rules of an Altium board: who a rule is for, and what it asks.

Altium says who a rule is for with a query such as ``InNetClass('PWR') And Not IsVia``. Only the part of
that language that names nets, classes, pads, vias and components is understood here. A query with
anything else has no answer (None), and its rule is left out rather than applied to the wrong objects.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

_TOKEN = re.compile(r"\s*(?:'((?:[^']|'')*)'|\"([^\"]*)\"|([A-Za-z_][\w.]*)|(-?\d+(?:\.\d+)?)|(<>|<=|>=|[()=<>,|&+\-*]))")
_LENGTH = re.compile(r"\s*([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*(mil|mm|in|cm|um)?\s*$", re.I)
_TO_MM = {"mil": 0.0254, "mm": 1.0, "in": 25.4, "cm": 10.0, "um": 0.001}


def millimetres(text) -> Optional[float]:
    """ "12.6mil", "0.2mm" as mm; a bare number is in mil. None when it is not a length."""
    match = _LENGTH.match(text or "")
    if not match:
        return None
    return float(match.group(1)) * _TO_MM[(match.group(2) or "mil").lower()]


def number(text, default=None) -> Optional[float]:
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def overbar(name):
    """Altium draws a bar over a letter that a backslash follows: ``R\\E\\S\\E\\T\\`` is written ``~{RESET}`` here, as KiCad does."""
    return re.sub(r"(?:[^\\]\\)+", lambda match: "~{" + match.group(0)[0::2] + "}", name) if "\\" in name else name


# ---- queries ----------------------------------------------------------------------------------

_SIDES = {"ontoplayer": ("F.Cu",), "ontop": ("F.Cu",), "onbottomlayer": ("B.Cu",), "onbottom": ("B.Cu",), "onoutside": ("F.Cu", "B.Cu"), "onmultilayer": ()}
_ABOUT_OBJECTS = {"ispad", "isvia", "istrack", "isarc", "isregion", "isfill", "ispolygon", "inpolygon", "inpoly", "innamedpolygon", "inpolygonclass", "isteardrop",
                  "inanycomponent", "incomponent", "inpadclass", *_SIDES}

@dataclass
class Subject:
    """What a query is asked about: a net, or a pad or via on it."""
    net: str = ""
    kind: str = ""                      # "" for the net itself, else pad | via | track
    component: str = ""
    footprint: str = ""
    layer: str = ""                     # the copper layer in question: F.Cu, In1.Cu, ...
    title: str = ""                     # what Altium calls it
    pad: str = ""


@dataclass
class Scopes:
    """The names queries refer to."""
    net_classes: Dict[str, set] = field(default_factory=dict)           # lower-case class name -> nets
    pair_classes: Dict[str, set] = field(default_factory=dict)          # lower-case class name -> nets of its pairs
    component_classes: Dict[str, set] = field(default_factory=dict)
    pad_classes: Dict[str, set] = field(default_factory=dict)           # lower-case class name -> pads such as "U1-3"
    pairs: Dict[str, Tuple[str, str]] = field(default_factory=dict)     # lower-case pair name -> its two nets


class _Unknown(Exception):
    pass


def matches(expression, subject, scopes) -> Optional[bool]:
    """Is the subject in the scope of this query? None when the query asks for something not understood."""
    text = (expression or "").strip()
    if not text or text.lower() in ("all", "true"):
        return True
    try:
        tokens, at = [], 0
        while at < len(text):
            match = _TOKEN.match(text, at)
            if not match or match.end() == at:
                if text[at:].strip():
                    raise _Unknown
                break
            at = match.end()
            quoted = match.group(1) if match.group(1) is not None else match.group(2)
            tokens.append(("text", quoted.replace("''", "'")) if quoted is not None else ("name", match.group(3)) if match.group(3) else
                          ("number", match.group(4)) if match.group(4) else ("sign", match.group(5)))
        reader = _Query(tokens, subject, scopes)
        answer = reader.either()
        return answer if reader.at == len(tokens) else None
    except (_Unknown, IndexError):
        return None


class _Query:
    """A query read from left to right. Unknown parts are None and stay so through And, Or and Not where they matter."""

    def __init__(self, tokens, subject, scopes):
        self.tokens, self.at, self.subject, self.scopes = tokens, 0, subject, scopes

    def peek(self, *words):
        if self.at < len(self.tokens):
            kind, text = self.tokens[self.at]
            return kind in ("name", "sign") and text.lower() in words
        return False

    def either(self):
        value = self.both()
        while self.peek("or", "||", "|", "xor"):
            self.at += 1
            other = self.both()
            value = True if True in (value, other) else None if None in (value, other) else False
        return value

    def both(self):
        value = self.single()
        while self.peek("and", "&&", "&"):
            self.at += 1
            other = self.single()
            value = False if False in (value, other) else None if None in (value, other) else True
        return value

    def single(self):
        if self.peek("not"):
            self.at += 1
            value = self.single()
            return None if value is None else not value
        if self.peek("("):
            self.at += 1
            value = self.either()
            self.expect(")")
            return value
        kind, name = self.tokens[self.at]
        if kind != "name":
            raise _Unknown
        self.at += 1
        arguments = []
        if self.peek("("):
            self.at += 1
            while not self.peek(")"):
                if self.peek(","):
                    self.at += 1
                    continue
                argument_kind, argument = self.tokens[self.at]
                if argument_kind == "sign":
                    raise _Unknown
                arguments.append(argument)
                self.at += 1
            self.expect(")")
        if self.peek("=", "<>", "<", ">", "<=", ">="):
            sign = self.tokens[self.at][1]
            _kind, value = self.tokens[self.at + 1]
            self.at += 2
            return self.compare(name.lower(), sign, value)
        return self.ask(name.lower(), arguments)

    def expect(self, sign):
        if not self.peek(sign):
            raise _Unknown
        self.at += 1

    def compare(self, name, sign, value):
        held = {"net": self.subject.net, "netname": self.subject.net, "layer": self.subject.title, "objectkind": self.subject.kind,
                "component": self.subject.component, "footprint": self.subject.footprint}.get(name)
        if name == "netclass":
            held_in = self.ask("innetclass", [value])
            return None if held_in is None or sign not in ("=", "<>") else held_in == (sign == "=")
        if not held or sign not in ("=", "<>"):
            return None
        return (held.lower() == overbar(value).lower()) == (sign == "=")

    def ask(self, name, arguments):
        subject, scopes = self.subject, self.scopes
        if name == "all":
            return True
        if name in _ABOUT_OBJECTS and not subject.kind:
            return None                     # asked about a whole net: it depends on the object
        if name in ("ispad", "isvia", "istrack"):
            return subject.kind == name[2:]
        if name in ("isarc", "isregion", "isfill", "ispolygon", "inpolygon", "inpoly", "innamedpolygon", "inpolygonclass", "isteardrop"):
            return False                    # subjects are pads, vias and routed tracks
        if name in _SIDES:
            if name == "onmultilayer":
                return subject.kind in ("pad", "via") and not subject.layer
            return subject.layer in _SIDES[name] if subject.layer else None
        if name == "inanycomponent":
            return bool(subject.component)
        if name == "inanynet":
            return bool(subject.net)
        if not arguments:
            return None
        wanted = arguments[0].strip().lower()
        if name == "innet":
            return fnmatch.fnmatchcase(subject.net.lower(), overbar(arguments[0].strip()).lower())
        if name == "inpadclass":
            pad = f"{subject.component}-{subject.pad}"
            return any(pad in members for key, members in scopes.pad_classes.items() if fnmatch.fnmatchcase(key, wanted))
        if name in ("innetclass", "indifferentialpairclass", "incomponentclass"):
            table, member = {"innetclass": (scopes.net_classes, subject.net), "indifferentialpairclass": (scopes.pair_classes, subject.net),
                             "incomponentclass": (scopes.component_classes, subject.component)}[name]
            found = [members for key, members in table.items() if fnmatch.fnmatchcase(key, wanted)]
            return any(member in members for members in found)
        if name == "indifferentialpair":
            return any(subject.net in nets for key, nets in scopes.pairs.items() if fnmatch.fnmatchcase(key, wanted))
        if name == "incomponent":
            return bool(subject.component) and fnmatch.fnmatchcase(subject.component.lower(), wanted)
        if name in ("hasfootprint", "withinfootprint"):
            return bool(subject.footprint) and fnmatch.fnmatchcase(subject.footprint.lower(), wanted)
        if name == "onlayer" and subject.title:
            return subject.title.lower() == wanted
        return None


# ---- rules ------------------------------------------------------------------------------------

@dataclass
class Rule:
    kind: str
    name: str
    first: str                          # the query for the first object
    second: str
    priority: int
    fields: Dict[str, str]

    def length(self, *keys) -> Optional[float]:
        """The first of these fields that holds a length, in mm."""
        for key in keys:
            value = millimetres(self.fields.get(key))
            if value is not None:
                return value
        return None


class Rules:
    """All enabled rules of a board, the most important first, as Altium applies them."""

    def __init__(self, records, scopes):
        self.scopes = scopes
        self.rules: List[Rule] = []
        for fields in records:
            if fields.get("ENABLED", "TRUE").upper() == "FALSE":
                continue
            self.rules.append(Rule(fields.get("RULEKIND", ""), fields.get("NAME", ""), fields.get("SCOPE1EXPRESSION", "All"),
                                   fields.get("SCOPE2EXPRESSION", "All"), int(number(fields.get("PRIORITY"), 999)), fields))
        self.rules.sort(key=lambda rule: rule.priority)

    def of(self, kind) -> List[Rule]:
        return [rule for rule in self.rules if rule.kind.lower() == kind.lower()]

    def for_subject(self, kind, subject) -> Optional[Rule]:
        """The rule of a kind that Altium applies to one object: the first whose query fits."""
        for rule in self.of(kind):
            if matches(rule.first, subject, self.scopes):
                return rule
        return None

    def general(self, kind) -> Optional[Rule]:
        """The rule for everything of a kind: the least important one for All."""
        found = [rule for rule in self.of(kind) if matches(rule.first, Subject(), Scopes()) is True and matches(rule.second, Subject(), Scopes()) is True]
        return found[-1] if found else None

    def not_understood(self) -> List[str]:
        """Names of the rules that bear on a check and whose scope could not be read."""
        probe = Subject("net", "pad", "U1", "footprint", "F.Cu", "Top Layer", "1")
        return [rule.name for rule in self.rules if rule.kind in ("Clearance", "Width", "RoutingVias", "PolygonConnect", "PlaneConnect", "PlaneClearance")
                and matches(rule.first, probe, self.scopes) is None]

    def floors(self) -> Dict[str, float]:
        """The least each rule kind allows anywhere on the board, under the names KiCad gives such constraints."""
        table = {
            "min_clearance": ("Clearance", ("GENERICCLEARANCE", "GAP")), "min_track_width": ("Width", ("MINLIMIT",)),
            "min_through_hole_diameter": ("HoleSize", ("MINLIMIT",)), "min_via_diameter": ("RoutingVias", ("MINWIDTH", "WIDTH")),
            "min_via_annular_width": ("MinimumAnnularRing", ("MINIMUMRING",)), "min_hole_to_hole": ("HoleToHoleClearance", ("GAP",)),
            "min_copper_edge_clearance": ("BoardOutlineClearance", ("GENERICCLEARANCE", "GAP")),
        }
        found = {}
        for name, (kind, keys) in table.items():
            values = [value for value in (rule.length(*keys) for rule in self.of(kind)) if value is not None]
            if kind == "HoleSize":          # its limits are percentages of the pad unless ABSOLUTEVALUES is set
                values = [rule.length("MINLIMIT") for rule in self.of(kind) if rule.fields.get("ABSOLUTEVALUES", "TRUE").upper() == "TRUE" and rule.length("MINLIMIT") is not None]
            if values:
                found[name] = min(values)
        return found

    def for_net(self, net) -> Dict[str, float]:
        """What the rules ask of the tracks of one net: {clearance, track_width, via_diameter, via_drill, diff_pair_gap, diff_pair_width}."""
        found = {}
        for kind, values in (("Clearance", {"clearance": ("GENERICCLEARANCE", "GAP")}),
                             ("Width", {"track_width": ("PREFEREDWIDTH", "MINLIMIT")}),
                             ("RoutingVias", {"via_diameter": ("WIDTH",), "via_drill": ("HOLEWIDTH",)}),
                             ("DiffPairsRouting", {"diff_pair_gap": ("MOSTFREQGAP", "MINLIMIT"), "diff_pair_width": ("TOPLAYER_PREFWIDTH",)})):
            for rule in self.of(kind):
                if kind == "Clearance" and matches(rule.second, Subject(), Scopes()) is not True:
                    continue                # a clearance to something particular says nothing about the net in general
                if matches(rule.first, Subject(net, "via" if kind == "RoutingVias" else "track", layer="F.Cu"), self.scopes):
                    for name, keys in values.items():
                        value = rule.length(*keys)
                        if value is not None:
                            found[name] = value
                    break
        return found
