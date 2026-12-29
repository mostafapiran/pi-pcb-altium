"""Run the checks on a board and collect what they find.

Every check ends in one of four states, and "passed" is only ever said with a count of what was
looked at:

    fail   something breaks a limit
    open   a fact is missing (a current, a zone fill), so no verdict is possible
    pass   objects were examined and none broke the limit
    na     the board has nothing this check applies to
"""
from __future__ import annotations

import datetime
import hashlib
import importlib
import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import __version__, classify, knowledge

REGISTRY = {}
SEVERITIES = ("safety", "error", "warning", "info")
_MODULES = ("configuration", "circuit", "fabrication", "power", "signal", "emc", "assembly", "routing")
_FINDINGS_PER_CHECK = 60
_PLACEHOLDER = re.compile(r"{(\w+)}")


def register(identifier):
    def wrap(function):
        REGISTRY[identifier] = function
        return function
    return wrap


def _load_checks():
    for name in _MODULES:
        importlib.import_module(f"{__package__}.checks.{name}")


@dataclass
class Finding:
    check: str
    variant: str
    params: Dict[str, object]
    severity: str
    status: str = "fail"                                # fail | open
    at: Optional[Tuple[float, float]] = None
    layer: str = ""
    objects: List[str] = field(default_factory=list)    # references and pads
    nets: List[str] = field(default_factory=list)
    items: List[str] = field(default_factory=list)      # KiCad UUIDs, to select in the editor
    places: List[Tuple[float, float]] = field(default_factory=list)
    value: Optional[float] = None
    limit: Optional[float] = None
    unit: str = ""
    waived: str = ""
    editor: str = "kicad"                               # whose words the texts use

    @property
    def key(self):
        """Stays the same between runs while the same thing is wrong in the same place."""
        text = "|".join((self.check, self.variant, ",".join(self.objects[:6]), ",".join(self.nets[:4]), self.layer,
                         "" if self.objects or self.nets or not self.at else f"{self.at[0]:.1f},{self.at[1]:.1f}"))
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]

    def message(self, language="en"):
        return knowledge.checks(self.editor)[self.check]["messages"][self.variant][language].format(**_in_language(self.params, language))

    def fix(self, language="en"):
        return _format(knowledge.checks(self.editor)[self.check]["fix"][language], _in_language(self.params, language))


def _in_language(params, language):
    """A parameter may be one text, or {"en": ..., "fa": ...}."""
    return {key: value[language] if isinstance(value, dict) else value for key, value in params.items()}


class _Keep(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _format(text, params):
    return text.format_map(_Keep(params))


@dataclass
class CheckResult:
    id: str
    status: str = "na"
    examined: int = 0
    note: str = "nothing-to-check"
    note_values: Dict[str, str] = field(default_factory=dict)
    findings: List[Finding] = field(default_factory=list)
    hidden: int = 0                                     # findings beyond the per-check cap
    seconds: float = 0.0


def number(value, digits=2):
    """Format a figure for a message: 0.1524 -> "0.152", 12.0 -> "12", 0.0005 -> "<0.001"."""
    if value is None:
        return "?"
    if 0 < abs(value) < 0.001:
        return "<0.001" if value > 0 else ">-0.001"
    if abs(value) < 1 and digits == 2:
        digits = 3
    text = f"{value:.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def examples(names, count=4):
    """The first few distinct names, naturally sorted, with how many more there are."""
    from .board import natural_key
    unique = sorted(dict.fromkeys(name for name in names if name), key=natural_key)
    text = ", ".join(unique[:count])
    return text + (f" +{len(unique) - count}" if len(unique) > count else "")


class Context:
    """What a check may use: the board, the profile, the limits and the derived net table."""

    def __init__(self, board, profile, fab=None):
        self.board = board
        self.profile = profile
        self.fab, self.fab_declared = profile.fab_for(board)
        if fab is not None:
            self.fab = fab
        self.nets = classify.net_table(board, profile)
        self.grounds = frozenset(classify.grounds(board, profile))
        self.supplies = frozenset(classify.supplies(board, profile))
        self.reference_nets = self.grounds | self.supplies  # their filled zones can carry the return current of a signal
        self.pairs = classify.differential_pairs(board, profile)
        names = [footprint.reference for footprint in board.footprints]
        self.repeated = {name for name in names if not name or names.count(name) > 1}
        self.kinds = {}                                     # per footprint: several may share a reference such as REF**
        for footprint in board.footprints:
            self.kinds[id(footprint)] = classify.component_kind(footprint)
            for pad in footprint.pads:
                pad.part = footprint

    def info(self, net):
        return self.nets.get(net) or classify.NetInfo(net, "signal")

    def position(self, place):
        """{"x": ..., "y": ...} for a message, as the program the board was drawn in shows it."""
        x, y = self.board.shown_at(*place)
        return {"x": number(x), "y": number(y)}

    def kind(self, item):
        """The family of a part, asked of the footprint or of one of its pads."""
        return self.kinds.get(id(getattr(item, "part", item)), "other")

    def parts(self, *kinds):
        return [footprint for footprint in self.board.footprints if self.kinds[id(footprint)] in kinds]

    def name_of(self, item):
        """A part or pad as a message names it. Where several parts share a reference (REF**, a free pad) its position tells them apart."""
        part = getattr(item, "part", item)
        name = getattr(item, "identifier", None) or item.reference
        if part is not None and part.reference in self.repeated:
            place = self.position((item.x, item.y))
            return f"{name or 'part'} ({place['x']}, {place['y']})"
        return name

    @property
    def zones_ready(self):
        """False while the board has zones and none of them is filled."""
        zones = [zone for zone in self.board.zones if zone.kind == "zone" and zone.fill_enabled]
        return not zones or any(zone.fills for zone in zones)

    def reference_fill(self, layer):
        return self.board.fill_of(layer, self.reference_nets)

    def ground_fill(self, layer):
        return self.board.fill_of(layer, self.grounds)

    def reference_layers(self, layer):
        """The layers that carry the return current of a track: its neighbours, and in each direction the first layer that is
        mostly plane. In a stack with two signal layers over one plane the outer one refers to the plane beyond its neighbour."""
        def find():
            names = self.board.copper_layers
            index, found = names.index(layer), list(self.board.adjacent_layers(layer))
            for step in (-1, 1):
                other = index + step
                while 0 <= other < len(names):
                    if self.reference_fill(names[other]).area() >= 0.25 * self.board.area:
                        found.append(names[other])
                        break
                    other += step
            return tuple(dict.fromkeys(found))
        return self.board.cached_for(self.profile, ("reference_layers", layer), find) if layer in self.board.copper_layers else ()


class Run:
    """Collects the outcome of one check."""

    def __init__(self, context, result):
        self.context = context
        self.result = result
        self.definition = knowledge.checks(context.board.editor)[result.id]

    def option(self, name, default):
        return self.context.profile.option(self.result.id, name, default)

    def examined(self, count=1):
        self.result.examined += count

    def skip(self, note, **values):
        """Nothing to judge here, and why."""
        self.result.note, self.result.note_values = note, values

    def undecided(self, note, **values):
        """A verdict is not possible, and why."""
        self.result.status, self.result.note, self.result.note_values = "open", note, values

    def add(self, variant, severity=None, status="fail", at=None, layer="", objects=(), nets=(), items=(), places=(),
            value=None, limit=None, unit="mm", **params):
        params.setdefault("value", number(value))
        params.setdefault("limit", number(limit))
        params.setdefault("layer", self.context.board.layer_title(layer))
        missing = set(_PLACEHOLDER.findall(self.definition["messages"][variant]["en"])) - set(params)
        if missing:
            raise KeyError(f"{self.result.id}/{variant} lacks {', '.join(sorted(missing))}")
        self.result.findings.append(Finding(
            self.result.id, variant, {key: text if isinstance(text, dict) else str(text).replace("{slash}", "/") for key, text in params.items()},
            severity or self.definition["severity"], status,
            at or (places[0] if places else None), layer, [name for name in objects if name], [name for name in nets if name],
            [item for item in items if item][:200], list(places)[:200], value, limit, unit, editor=self.context.board.editor))


_MAKING = ("FAB-01", "FAB-02", "FAB-03", "FAB-05", "FAB-06", "FAB-08", "FAB-13")


def manufacturer_fit(board, profile):
    """Which listed manufacturers can make this board as drawn, the best match first."""
    _load_checks()
    layers = max(1, len(board.copper_layers))
    table = []
    for key, fab in knowledge.fabs().items():
        if fab.get("kind") != "manufacturer" or not fab["layers"][0] <= layers <= fab["layers"][1]:
            continue
        context = Context(board, profile, fab)
        problems, unknown = [], []
        for identifier in _MAKING:
            result = CheckResult(identifier)
            REGISTRY[identifier](context, Run(context, result))
            if any(finding.severity != "info" or (identifier == "FAB-08" and finding.variant == "web") for finding in result.findings):
                problems.append(identifier)
            elif result.note == "no-figure":
                unknown.append(identifier)      # not a pass: the manufacturer's page gives no figure to compare with
        table.append({"key": key, "name": fab["name"], "source": fab["source"], "read_on": fab.get("read_on", ""), "problems": problems, "unknown": unknown})
    weight = lambda names: sum(0.2 if name == "FAB-08" else 1.0 for name in names)
    return sorted(table, key=lambda entry: weight(entry["problems"]) + 0.5 * weight(entry["unknown"]))


@dataclass
class Review:
    board: object
    profile: object
    results: List[CheckResult]
    fab: dict
    fab_declared: bool
    fit: List[dict]
    started: str
    seconds: float

    @property
    def findings(self):
        return [finding for result in self.results for finding in result.findings]

    @property
    def active(self):
        return [finding for finding in self.findings if not finding.waived]

    def counts(self):
        table = {severity: 0 for severity in SEVERITIES}
        for finding in self.active:
            if finding.status == "fail":
                table[finding.severity] += 1
        table["open"] = sum(finding.status == "open" for finding in self.active) \
            + sum(result.status == "open" and not result.findings for result in self.results)
        table["waived"] = sum(bool(finding.waived) for finding in self.findings)
        return table

    @property
    def verdict(self):
        """hold: something must be fixed; open: a fact is missing; reviewed: nothing above a hint was found."""
        counts = self.counts()
        if counts["safety"] or counts["error"]:
            return "hold"
        if counts["warning"]:
            return "improve"
        return "open" if counts["open"] else "reviewed"


def run(board, profile, only=None, progress=None):
    """Review a board. ``only`` limits the run to some check ids (PWR-01), groups of ids (PWR) or categories (power)."""
    _load_checks()
    definitions = knowledge.checks()
    groups = {}
    for identifier in definitions:
        groups.setdefault(identifier.split("-")[0], set()).add(identifier)
    wanted = {name if name in knowledge.categories() else name.upper() for name in only or ()}
    unknown = sorted(wanted - set(definitions) - set(groups) - set(knowledge.categories()))
    if unknown:
        raise ValueError(f"Unknown check or category: {', '.join(unknown)}. Categories: {', '.join(knowledge.categories())}; groups: {', '.join(groups)}")
    for name in wanted & set(groups):
        wanted = wanted | groups[name]
    begin = time.perf_counter()
    fit = manufacturer_fit(board, profile)
    context = Context(board, profile, None if profile.fab or not fit else knowledge.fabs()[fit[0]["key"]])
    results = []
    for identifier, definition in definitions.items():
        if wanted and identifier not in wanted and definition["category"] not in wanted:
            continue
        result = CheckResult(identifier)
        results.append(result)
        if identifier in profile.disabled:
            result.note = "switched-off"
            continue
        function = REGISTRY.get(identifier)
        if function is None:
            raise RuntimeError(f"Check {identifier} is described but not implemented")
        if progress:
            progress(identifier, definition["title"]["en"])
        started = time.perf_counter()
        outcome = Run(context, result)
        try:
            function(context, outcome)
        except Exception as error:          # one broken check must not lose the others; it is reported as open
            result.findings = []
            outcome.undecided("failed-to-run", error=f"{type(error).__name__}: {error}")
            result.note_values["trace"] = traceback.format_exc(limit=4)
        result.seconds = time.perf_counter() - started
        _settle(result, profile)
    return Review(board, profile, results, context.fab, context.fab_declared, fit,
                  datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), time.perf_counter() - begin)


def _settle(result, profile):
    for finding in result.findings:
        for waiver in profile.waivers:
            if waiver.covers(finding):
                finding.waived = waiver.reason
    result.findings.sort(key=lambda finding: (SEVERITIES.index(finding.severity), finding.status != "fail"))
    if len(result.findings) > _FINDINGS_PER_CHECK:
        result.hidden = len(result.findings) - _FINDINGS_PER_CHECK
        result.findings = result.findings[:_FINDINGS_PER_CHECK]
    active = [finding for finding in result.findings if not finding.waived]
    if any(finding.status == "fail" for finding in active):
        result.status, result.note = "fail", ""
    elif active:
        result.status, result.note = "open", ""
    elif result.status != "open" and result.examined:
        result.status, result.note = "pass", ""


def versions():
    document = knowledge.check_document()
    return {"pi_pcb": __version__, "checks": len(document["checks"]), "limits": len(knowledge.limits())}
