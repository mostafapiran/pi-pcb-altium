"""Hand the limits to KiCad's own checker.

For a KiCad board there are two outputs, because KiCad keeps them in two places:

* The manufacturer's minima belong in Board Setup, Constraints (the .kicad_pro). They are floors
  there. As custom rules they would *replace* the net classes, so a rule "clearance 0.1 mm" for all
  copper would silently loosen a class that asks for 0.2 mm.
* What depends on the net (spacing by voltage, creepage of mains, skew of a pair) becomes a custom
  rule in a .kicad_dru file. A voltage rule is never written looser than the net's own class.

For an Altium board everything is a design rule: one .RUL file, the format of Altium's Export Rules.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import __version__, classify, formulas, knowledge
from .engine import Context, number

_CONSTRAINTS = (("min_through_hole_diameter", "via_drill"), ("min_via_diameter", "via_diameter"), ("min_via_annular_width", "via_ring"),
                ("min_hole_to_hole", "hole_to_hole_via"), ("min_copper_edge_clearance", "copper_to_edge"),
                ("min_text_height", "silk_height"), ("min_text_thickness", "silk_line"))


def board_constraints(board, fab):
    """{constraint: (value now, value for this manufacturer)} for the entries that have to be raised."""
    track, space, _ = knowledge.fab_copper(fab, board.copper_thickness("F.Cu"))
    wanted = {"min_track_width": track, "min_clearance": space}
    wanted.update({key: fab.get(source) for key, source in _CONSTRAINTS})
    return {key: (board.rules.get(key), value) for key, value in wanted.items()
            if value is not None and (board.rules.get(key) is None or board.rules[key] < value - 0.0005)}


def patched_project(project_text, constraints):
    """The .kicad_pro text with the constraints raised; everything else stays as it was."""
    project = json.loads(project_text)
    rules = project.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})
    for key, (_, value) in constraints.items():
        rules[key] = value
    return json.dumps(project, indent=2, ensure_ascii=False) + "\n"


def _quote(name):
    return name.replace("\\", "\\\\").replace("'", "\\'")


def _rule(name, constraint, condition="", layer="", comment=""):
    lines = [f"# {comment}"] if comment else []
    lines.append(f'(rule "{name}"')
    if layer:
        lines.append(f"\t(layer {layer})")
    if condition:
        lines.append(f'\t(condition "{condition}")')
    lines.append(f"\t(constraint {constraint}))")
    return "\n".join(lines)


def custom_rules(board, profile):
    """The text of a .kicad_dru file for this board, or "" when nothing on it needs one."""
    from .checks.power import _volts, peak_voltage, spacing_column
    context = Context(board, profile)
    rules = []
    for net, info in sorted(context.nets.items(), key=lambda pair: (peak_voltage(pair[1]), pair[0])):      # KiCad obeys the last rule that fits: highest voltage last
        volts = peak_voltage(info)
        if info.role == "ground" or volts <= 30:
            continue
        own = board.clearance_of(net)
        condition = f"A.NetName == '{_quote(net)}'"
        for layer, copper in (("outer", "F.Cu"), ("inner", "In1.Cu")):
            if layer == "inner" and len(board.copper_layers) < 3:
                continue
            limit = max(own, formulas.spacing(volts, spacing_column(context, copper)))
            rules.append(_rule(f"Pi PCB {_volts(volts)} V {classify.leaf(net)} {layer}", f"clearance (min {number(limit)}mm)", condition, layer,
                               f"IPC-2221C table 6-1 for {_volts(volts)} V{' peak' if info.mains else ''}; not under the net class ({number(own)} mm)"))
        if info.mains and abs(info.voltage) <= 1000:
            column = "pcb_pd1" if profile.pollution_degree == 1 else "pcb_pd2" if profile.pollution_degree == 2 else "pd3_iiia"
            rules.append(_rule(f"Pi PCB creepage {classify.leaf(net)}", f"creepage (min {number(formulas.creepage(info.voltage, column))}mm)", condition, "",
                               "IEC 60664-1, functional insulation only. Safety insulation follows the product standard and is larger"))
    table = knowledge.limit("pair.skew")["interfaces"]
    for pair in context.pairs:
        key = pair.interface.key if pair.interface else None
        base = _pair_base(pair)
        if key in table and base:
            rules.append(_rule(f"Pi PCB skew {base[1]}", f"skew (max {number(table[key]['max'])}mm)", f"A.inDiffPair('{_quote(base[0])}')", "",
                               f"{table[key]['basis']}"))
    if not rules:
        return ""
    head = ["(version 1)", f"# Written by Pi PCB {__version__} for {board.name}. Read before use; later rules win over earlier ones."]
    return "\n".join(head) + "\n\n" + "\n\n".join(rules) + "\n"


def _pair_base(pair):
    """(name for inDiffPair, short name) when KiCad itself recognises the two nets as a pair: +/- or P/N endings."""
    match = re.match(r"^(.*?)(\+|_?P)$", pair.positive)
    if not match or pair.negative not in (match.group(1) + "-", match.group(1) + "N", match.group(1) + "_N"):
        return None
    return match.group(1), classify.leaf(match.group(1)) or match.group(1)


# ---- Altium -----------------------------------------------------------------------------------

_ALTIUM_NAMES = {"min_track_width": "Width", "min_clearance": "Clearance", "min_through_hole_diameter": "Hole Size", "min_via_diameter": "Routing Via Style",
                 "min_via_annular_width": "Minimum Annular Ring", "min_hole_to_hole": "Hole To Hole Clearance", "min_copper_edge_clearance": "Board Outline Clearance"}


def altium_constraints(board, fab):
    """{rule in Altium's words: (value now, value for this manufacturer)} for the rules that are looser than the manufacturer."""
    return {_ALTIUM_NAMES[key]: values for key, values in board_constraints(board, fab).items() if key in _ALTIUM_NAMES}


_RECORD_END = "\u00b6\r\n"                             # Altium ends every rule with a pilcrow, a rule may run over lines


def _mil(value):
    return f"{value / 0.0254:.4f}".rstrip("0").rstrip(".") + "mil"


def _altium_rule(kind, name, first="All", second="All", priority=1, comment="", **fields):
    """One design rule as Altium exports it. Lengths are given in mm and written in mil."""
    letters = hashlib.sha1(f"{kind}|{name}|{first}".encode("utf-8")).digest()
    unique = "".join(chr(65 + letter % 26) for letter in letters[:8])
    head = {"SELECTION": "FALSE", "LAYER": "TOP", "LOCKED": "FALSE", "POLYGONOUTLINE": "FALSE", "USERROUTED": "TRUE", "KEEPOUT": "FALSE", "UNIONINDEX": "0",
            "RULEKIND": kind, "NETSCOPE": "DifferentNets" if kind.endswith("Clearance") and kind != "HoleToHoleClearance" else "AnyNet", "LAYERKIND": "SameLayer",
            "SCOPE1EXPRESSION": first, "SCOPE2EXPRESSION": second, "NAME": name, "ENABLED": "TRUE", "PRIORITY": str(priority), "COMMENT": comment or " ",
            "UNIQUEID": unique, "DEFINEDBYLOGICALDOCUMENT": "FALSE"}
    head.update({key: _mil(value) if isinstance(value, float) else str(value) for key, value in fields.items()})
    return "|".join(f"{key}={value}" for key, value in head.items()) + _RECORD_END


def altium_rules(board, profile):
    """The text of a .RUL file: the manufacturer's minimums, spacing by voltage and pair skew. Import it with Design > Rules, Import Rules."""
    from .checks.power import _volts, peak_voltage, spacing_column
    context = Context(board, profile)
    fab, rules = context.fab, []
    source = f"Pi PCB {__version__}, {fab['name']}"
    default = board.net_classes["Default"]
    high = sorted(((peak_voltage(info), net, info) for net, info in context.nets.items() if info.role != "ground" and peak_voltage(info) > 30), key=lambda item: (-item[0], item[1]))
    for order, (volts, net, info) in enumerate(high, 1):                # Altium obeys the first rule that fits: highest voltage first
        column = spacing_column(context, "F.Cu")
        gap = max(board.clearance_of(net), formulas.spacing(volts, column))
        rules.append(_altium_rule("Clearance", f"PiPCB_{_safe(_volts(volts))}V_{_safe(classify.leaf(net))}", f"InNet('{net}')", "All", order,
                                  f"IPC-2221C table 6-1 for {_volts(volts)} V{' peak' if info.mains else ''}, outer copper", GAP=float(gap), GENERICCLEARANCE=float(gap),
                                  IGNOREPADTOPADCLEARANCEINFOOTPRINT="TRUE", OBJECTCLEARANCES=" "))
    table = knowledge.limit("pair.skew")["interfaces"]
    names = {(positive, negative): name for name, positive, negative in board.declared_pairs}
    for pair in context.pairs:
        key, name = pair.interface.key if pair.interface else None, names.get((pair.positive, pair.negative))
        if key in table and name:
            rules.append(_altium_rule("MatchedLengths", f"PiPCB_skew_{_safe(name)}", f"InDifferentialPair('{name}')", "All", 1, table[key]["basis"],
                                      TOLERANCE=float(table[key]["max"]), CHECKNETSINDIFFPAIR="TRUE", CHECKDIFFPAIRVSDIFFPAIR="FALSE", CHECKOTHERS="FALSE"))
    track, space, _known = knowledge.fab_copper(fab, board.copper_thickness("F.Cu"))
    last = 50                                                           # after the rules of the project: a floor for whatever they leave open
    rules.append(_altium_rule("Clearance", "PiPCB_maker_clearance", priority=last, comment=source, GAP=float(space), GENERICCLEARANCE=float(space),
                              IGNOREPADTOPADCLEARANCEINFOOTPRINT="FALSE", OBJECTCLEARANCES=" "))
    preferred = max(track, default.track_width or 0.0)
    rules.append(_altium_rule("Width", "PiPCB_maker_width", priority=last, comment=source, MAXLIMIT=25.4, MINLIMIT=float(track), PREFEREDWIDTH=float(preferred)))
    drill, diameter, ring = fab.get("via_drill"), fab.get("via_diameter"), fab.get("via_ring")
    if drill and diameter:
        rules.append(_altium_rule("RoutingVias", "PiPCB_maker_vias", priority=last, comment=source, HOLEWIDTH=float(max(drill, default.via_drill or 0.0)),
                                  WIDTH=float(max(diameter, default.via_diameter or 0.0)), VIASTYLE="Through Hole", MINHOLEWIDTH=float(drill), MINWIDTH=float(diameter),
                                  MAXHOLEWIDTH=6.3, MAXWIDTH=6.55))
    if drill:
        rules.append(_altium_rule("HoleSize", "PiPCB_maker_hole", priority=last, comment=source, ABSOLUTEVALUES="TRUE", MAXLIMIT=6.3, MINLIMIT=float(drill), MAXPERCENT="80.000", MINPERCENT="20.000"))
    if ring:
        rules.append(_altium_rule("MinimumAnnularRing", "PiPCB_maker_ring", priority=last, comment=source, MINIMUMRING=float(ring)))
    if fab.get("hole_to_hole_via"):
        rules.append(_altium_rule("HoleToHoleClearance", "PiPCB_maker_holes", priority=last, comment=source, GAP=float(fab["hole_to_hole_via"]), ALLOWSTACKEDMICROVIAS="TRUE"))
    if fab.get("copper_to_edge"):
        rules.append(_altium_rule("BoardOutlineClearance", "PiPCB_maker_edge", priority=last, comment=source, GAP=float(fab["copper_to_edge"]), GENERICCLEARANCE=float(fab["copper_to_edge"]),
                                  IGNOREPADTOPADCLEARANCEINFOOTPRINT="FALSE", OBJECTCLEARANCES=" "))
    if fab.get("mask_web"):
        rules.append(_altium_rule("MinimumSolderMaskSliver", "PiPCB_maker_mask", priority=last, comment=source, MINSOLDERMASKWIDTH=float(fab["mask_web"])))
    return "".join(rules)


def _safe(text):
    """A rule's name may hold letters, digits and underscores."""
    return re.sub(r"\W+", "_", text.replace("+", "P").replace("-", "N")).strip("_") or "net"
