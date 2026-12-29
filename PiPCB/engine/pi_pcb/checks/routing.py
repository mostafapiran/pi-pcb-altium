"""Quality of the routing: open connections, detours and needless vias."""
from __future__ import annotations

from .. import metrics, netgraph
from ..engine import examples, number, register


@register("RTE-01")
def open_connections(context, run):
    lines = netgraph.open_connections(context.board)
    run.examined(len([net for net, pads in context.board.pads_by_net.items() if net and len(pads) > 1]))
    if not lines:
        return
    figures = metrics.ratsnest(context.board)
    parts = ", ".join(f"{reference} ({count})" for reference, count in figures["parts_with_most_crossings"][:4])
    run.add("open" if parts else "few", severity="warning" if len(lines) <= 0.1 * run.result.examined else "info", nets=sorted({net for net, _, _ in lines}),
            items=[pad.uuid for _, a, b in lines for pad in (a, b)], places=[((a.x + b.x) / 2, (a.y + b.y) / 2) for _, a, b in lines],
            count=len(lines), crossings=figures["crossings"], examples=parts or examples([net for net, _, _ in lines]))


def _is_finished(context, net):
    return len(netgraph.graph_of(context.board, net).clusters()) == 1


@register("RTE-02")
def detours(context, run):
    ratio_limit, extra_limit = run.option("ratio", 2.0), run.option("extra_mm", 25.0)
    found = []
    for row in metrics.net_table(context.board, context.nets):
        if not row["detour"] or row["pads"] > 8:
            continue
        info = context.info(row["net"])
        if info.critical and info.reason in ("ddr", "usb3", "pcie", "hdmi", "mipi", "sata", "displayport", "serdes"):
            continue                                # their extra length may be deliberate tuning
        run.examined()
        extra = row["length_mm"] - row["shortest_mm"]
        if row["detour"] > ratio_limit and extra > extra_limit and _is_finished(context, row["net"]):
            found.append((extra, row))
    for extra, row in sorted(found, key=lambda pair: -pair[0])[:run.option("most", 10)]:
        tracks = context.board.tracks_by_net[row["net"]]
        run.add("detour", nets=[row["net"]], items=[track.uuid for track in tracks], places=[tracks[0].start], value=row["length_mm"], limit=row["shortest_mm"],
                net=row["net"], ratio=number(row["detour"], 1))


@register("RTE-03")
def many_vias(context, run):
    limit = run.option("max", 4)
    for net, vias in sorted(context.board.vias_by_net.items()):
        pads = [pad for pad in context.board.pads_by_net.get(net, ()) if pad.layers]
        if not net or context.info(net).role != "signal" or len(pads) != 2:
            continue
        run.examined()
        if len(vias) > limit:
            run.add("many", nets=[net], items=[via.uuid for via in vias], places=[via.at for via in vias], value=len(vias), limit=limit, unit="", net=net)
