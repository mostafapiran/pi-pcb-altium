"""Project settings: does KiCad's own checker protect this board?"""
from __future__ import annotations

from .. import classify, knowledge
from ..engine import examples, number, register

_NAMES = {
    "track": {"en": "track", "fa": "ترک"}, "clearance": {"en": "clearance", "fa": "فاصله"}, "ring": {"en": "ring", "fa": "حلقه"},
    "drill": {"en": "drill", "fa": "سوراخ"}, "via": {"en": "via", "fa": "ویا"}, "holes": {"en": "hole to hole", "fa": "سوراخ تا سوراخ"},
    "edge": {"en": "copper to edge", "fa": "مس تا لبه"},
}


@register("CFG-01")
def project_rules(context, run):
    board, fab = context.board, context.fab
    if not board.has_project:
        run.undecided("no-project")
        return
    outer = board.copper_thickness("F.Cu")
    track, space, _ = knowledge.fab_copper(fab, outer)
    used = {board.net_class_of.get(net, "Default") for net in board.tracks_by_net if net}
    clearances = [board.net_classes[name].clearance for name in used
                  if name in board.net_classes and board.net_classes[name].clearance is not None]
    floor = board.rules.get("min_clearance", 0.0)
    clearance = max(floor, min(clearances)) if clearances else floor
    wanted = [
        ("track", board.rules.get("min_track_width"), track),
        ("clearance", clearance if board.rules or clearances else None, space),
        ("ring", board.rules.get("min_via_annular_width"), fab.get("via_ring")),
        ("drill", board.rules.get("min_through_hole_diameter"), fab.get("via_drill")),
        ("via", board.rules.get("min_via_diameter"), fab.get("via_diameter")),
        ("holes", board.rules.get("min_hole_to_hole"), fab.get("hole_to_hole_via")),
        ("edge", board.rules.get("min_copper_edge_clearance"), fab.get("copper_to_edge")),
    ]
    loose = []
    for name, value, limit in wanted:
        if value is None or limit is None:
            continue
        run.examined()
        if value < limit - 0.0005:
            loose.append((name, value, limit))
    if loose:
        table = {language: separator.join(f"{_NAMES[name][language]} {number(value)} < {number(limit)} mm" for name, value, limit in loose)
                 for language, separator in (("en", ", "), ("fa", "، "))}
        run.add("loose", severity=None if context.fab_declared else "info", table=table, fab=fab["name"])


@register("CFG-02")
def zone_fill(context, run):
    zones = [zone for zone in context.board.zones if zone.kind == "zone" and zone.fill_enabled]
    run.examined(len(zones))
    unfilled = context.board.has_unfilled_zones
    if unfilled:
        places = [zone.outline[0] for zone in unfilled if zone.outline]
        run.add("unfilled", severity="warning" if len(unfilled) == len(zones) else "info", nets=[zone.net for zone in unfilled],
                items=[zone.uuid for zone in unfilled], places=places, count=len(unfilled),
                examples=examples([zone.net or zone.name or "-" for zone in unfilled]))


@register("CFG-03")
def outline(context, run):
    board = context.board
    run.examined(len(board.edges) or 1)
    if not board.edges:
        run.add("missing")
        return
    loose = board.open_edges
    if loose or not board.outlines:
        end = loose[0][0] if loose else board.edges[0][0]
        run.add("open", count=len(loose), at=end, **context.position(end), places=[piece[0] for piece in loose])


@register("CFG-04")
def supply_class(context, run):
    board = context.board
    if not board.has_project:
        run.undecided("no-project")
        return
    routed = [net for net in sorted(context.supplies) if board.tracks_by_net.get(net) and not classify.is_unnamed(net)]
    run.examined(len(routed))
    default = [net for net in routed if board.net_class_of.get(net, "Default") == "Default"]
    width = board.net_classes["Default"].track_width
    if len(default) >= 2 and width is not None and width < 0.4:
        run.add("default", nets=default, count=len(default), width=number(width), examples=examples(default))
