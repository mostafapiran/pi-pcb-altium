"""Faults of the circuit that show in the board's netlist: missing resistors, capacitors and connections."""
from __future__ import annotations

import re

from .. import classify, knowledge
from ..engine import examples, number, register

_USB_C = re.compile(r"USB[_\- ]?C(?![A-Z])|USB[_\- ]?TYPE[_\- ]?C|TYPE[_\- ]?C(?![A-Z])|USB4?[_\- ]?C[_\- ]?REC", re.I)
_PLUG = re.compile(r"PLUG|MALE(?<!FEMALE)", re.I)
_I2C = re.compile(r"(?:^|[_.\-/ ])(?:SDA|SCL)\d*(?:$|[_.\-/ ])|I2C\w*(?:SDA|SCL)|(?:SDA|SCL)_?I2C", re.I)
_LED_DRIVER = re.compile(r"LED|TLC59|TLC60|PCA96|PCA995|IS31|AW9523|AW210|MAX72|HT16|LP5[05]|WS28|SK68|MBI5|SCT2|KTD20|CAT41|AL88|BCR4|CONSTANT.?CURRENT", re.I)


def others_on(context, net, part):
    """Pads of other parts on a net."""
    return [pad for pad in context.board.pads_by_net.get(net, ()) if pad.part is not part] if net else []


def resistors(context, net, targets):
    """[(ohms or None, part)] of the resistors between a net and any net of a group."""
    found = {}
    for pad in context.board.pads_by_net.get(net, ()):
        if context.kind(pad) == "resistor" and not pad.part.dnp and any(other.net in targets for other in pad.part.pads if other.net != net):
            found[id(pad.part)] = (classify.ohms(pad.part.value), pad.part)
    return list(found.values())


def through_series(context, net, most=1000.0):
    """The nets behind small series resistors and ferrites, where a pull-up or a capacitor may stand as well."""
    behind = set()
    for pad in context.board.pads_by_net.get(net, ()):
        kind = context.kind(pad)
        if kind not in ("resistor", "ferrite") or len(pad.part.pads) != 2 or pad.part.dnp:
            continue
        value = classify.ohms(pad.part.value) if kind == "resistor" else 0.0
        if value is not None and value <= most:
            behind.update(other.net for other in pad.part.pads if other.net and other.net != net and other.net not in context.supplies | context.grounds)
    return behind


def parallel(values):
    """The resistance of resistors side by side; None when one of them cannot be read."""
    if not values or any(value is None or value <= 0 for value in values):
        return None
    return 1.0 / sum(1.0 / value for value in values)


@register("CIR-01")
def usb_c_resistors(context, run):
    limit = knowledge.limit("usbc.rd")
    for connector in context.parts("connector"):
        text = f"{connector.library_id} {connector.value} {connector.description}"
        if not _USB_C.search(text) or _PLUG.search(text):
            continue
        pins = {}
        for pad in connector.pads:
            name = pad.pin_name.upper()
            if name in ("CC1", "CC2") or not pad.pin_name and pad.number.upper() in ("A5", "B5"):
                pins.setdefault(name if name.startswith("CC") else {"A5": "CC1", "B5": "CC2"}[pad.number.upper()], pad)
        if len(pins) != 2:
            continue
        run.examined()
        first, second = pins["CC1"], pins["CC2"]
        common = dict(objects=[connector.reference], items=[first.uuid, second.uuid], places=[(connector.x, connector.y)], connector=connector.reference)
        if first.net and first.net == second.net:
            run.add("tied", nets=[first.net], net=first.net, **common)
            continue
        bare, wrong = [], []
        for name, pad in sorted(pins.items()):
            others = others_on(context, pad.net, connector)
            if any(context.kind(other) in ("ic", "module", "transistor") and not classify.ESD_PART.search(f"{other.part.value} {other.part.library_id}") for other in others):
                continue                            # a port controller or the processor looks after it
            if resistors(context, pad.net, context.supplies):
                continue                            # Rp: the board is a source
            to_ground = resistors(context, pad.net, context.grounds)
            if not to_ground:
                bare.append((name, pad))
                continue
            value = parallel([ohms for ohms, _ in to_ground])
            if value is not None and not limit["min"] <= value / 1000 <= limit["max"]:
                wrong.append((name, value / 1000))
        if bare:
            run.add("bare", nets=[pad.net for _, pad in bare], pins=" / ".join(name for name, _ in bare), **common)
        if wrong:
            run.add("value", pins=" / ".join(name for name, _ in wrong), value=wrong[0][1], limit=limit["nominal"], unit="kohm", **common)


@register("CIR-02")
def i2c_pullups(context, run):
    limits = knowledge.limit("i2c.pullup")
    bare, joined = [], False
    for net in sorted(context.board.pads_by_net):
        if not _I2C.search(classify.leaf(net)) or context.info(net).role != "signal":
            continue
        pads = context.board.pads_by_net[net]
        chips = {id(pad.part) for pad in pads if context.kind(pad) in ("ic", "module")}
        outside = [pad for pad in pads if context.kind(pad) == "connector"]
        if not chips or len(chips) + len(outside) < 2:
            continue
        run.examined()
        pulls = resistors(context, net, context.supplies)
        for behind in through_series(context, net):
            pulls += resistors(context, behind, context.supplies)
        if not pulls:
            bare.append(net)
            joined = joined or bool(outside)
            continue
        value = parallel([ohms for ohms, _ in pulls])
        volts = [context.info(pad.net).voltage for _, part in pulls for pad in part.pads if pad.net in context.supplies and context.info(pad.net).voltage]
        if value is None or not volts:
            continue
        least = (max(volts) - limits["low_level_v"]) / limits["sink_a"]
        if value < 0.95 * least:
            run.add("strong", nets=[net], objects=[part.reference for _, part in pulls], items=[part.uuid for _, part in pulls], places=[(part.x, part.y) for _, part in pulls],
                    value=value / 1000, limit=least / 1000, unit="kohm", net=net, voltage=number(max(volts)))
    if bare:
        places = [(context.board.pads_by_net[net][0].x, context.board.pads_by_net[net][0].y) for net in bare]
        run.add("missing", severity="info" if joined else None, nets=bare, items=[pad.uuid for net in bare for pad in context.board.pads_by_net[net]], places=places,
                examples=examples(bare))


@register("CIR-03")
def crystal_capacitors(context, run):
    from .power import bypass_capacitors
    for crystal in context.parts("crystal"):
        nets = sorted({pad.net for pad in crystal.pads if pad.net and pad.net not in context.grounds and pad.net not in context.supplies})
        if len(nets) != 2 or any(pad.net in context.supplies for pad in crystal.pads) or re.search(r"RESONATOR|CSTCE|CSTNE", f"{crystal.library_id} {crystal.value}", re.I):
            continue                                # an oscillator, or a resonator that has its capacitors inside
        if not any(context.kind(pad) in ("ic", "module") for net in nets for pad in others_on(context, net, crystal)):
            continue
        run.examined()
        values, bare = [], []
        for net in nets:
            found = bypass_capacitors(context, net, None)
            for behind in () if found else through_series(context, net, 1e5):
                found = found or bypass_capacitors(context, behind, None)
            if found:
                values.append(sum(filter(None, (classify.farads(pad.part.value) for pad in found))))
            else:
                bare.append(net)
        common = dict(objects=[crystal.reference], nets=nets, items=[crystal.uuid], places=[(crystal.x, crystal.y)], crystal=crystal.reference)
        if bare:
            run.add("missing", examples=examples(bare), **common)
        elif min(values) > 0 and max(values) > 1.3 * min(values):
            run.add("uneven", value=max(values) * 1e12, limit=min(values) * 1e12, unit="pF", **common)


@register("CIR-04")
def led_current(context, run):
    rails = context.supplies | context.grounds
    for led in context.parts("led"):
        nets = {pad.net for pad in led.pads if pad.net}
        if len(nets) != 2 or len(led.pads) > 4 or led.dnp:
            continue
        run.examined()
        common = dict(objects=[led.reference], nets=sorted(nets), items=[led.uuid], places=[(led.x, led.y)], led=led.reference)
        if nets & context.supplies and nets & context.grounds:
            run.add("rails", severity="error", a=min(nets & context.supplies), b=min(nets & context.grounds), **common)
            continue
        if not nets & rails:
            continue                                # driven from both ends, as in a matrix
        others = others_on(context, next(iter(nets - rails)), led)
        if others and all(context.kind(pad) in ("ic", "module", "testpoint") for pad in others):
            chips = [pad for pad in others if context.kind(pad) != "testpoint"]
            if chips and not any(_LED_DRIVER.search(f"{pad.part.value} {pad.part.library_id} {pad.part.description} {pad.pin_name}") for pad in chips):
                run.add("pin", part=f"{chips[0].identifier}", **common)


@register("CIR-05")
def supply_pins_open(context, run):
    for part in context.parts("ic", "module"):
        supplies = [pad for pad in part.pads if pad.pin_type in ("power_in", "power_in+by_name")]      # a pin marked as unused on purpose reads power_in+no_connect
        if not supplies or part.dnp:
            continue
        run.examined(len(supplies))
        loose = [pad for pad in supplies if not pad.net or len(context.board.pads_by_net.get(pad.net, ())) < 2]
        if loose and len(loose) < len(part.pads):
            run.add("open", severity=None if classify.supply_pins_known(part) else "warning", objects=[part.reference] + [pad.identifier for pad in loose], items=[pad.uuid for pad in loose], places=[(pad.x, pad.y) for pad in loose],
                    part=part.reference, count=len(loose), pins=", ".join(f"{pad.number} {pad.pin_name}".strip() for pad in loose[:6]) + (f" +{len(loose) - 6}" if len(loose) > 6 else ""))


@register("CIR-06")
def bus_termination(context, run):
    limit = knowledge.limit("bus.termination")["ohm"]
    for pair in context.pairs:
        if pair.interface is None or pair.interface.key not in ("can", "rs485"):
            continue
        pads = context.board.pads_by_net.get(pair.positive, []) + context.board.pads_by_net.get(pair.negative, [])
        if not any(context.kind(pad) == "connector" for pad in pads) or not any(context.kind(pad) in ("ic", "module") for pad in pads):
            continue                                # the side of the pair that leads to the bus
        run.examined()
        joined = resistors(context, pair.positive, {pair.negative})
        middle = {pad.net for net in (pair.positive, pair.negative) for source in context.board.pads_by_net.get(net, ()) if context.kind(source) in ("resistor", "jumper")
                  for pad in source.part.pads if pad.net and pad.net != net and pad.net not in context.supplies | context.grounds}
        if joined or any(resistors(context, net, middle) for net in (pair.positive, pair.negative)):
            continue                                # one resistor, or two halves with a point between them
        run.add("none", nets=[pair.positive, pair.negative], items=[pad.uuid for pad in pads], places=[(pads[0].x, pads[0].y)], limit=limit, unit="ohm",
                pair=pair.name, interface={"can": "CAN", "rs485": "RS-485"}[pair.interface.key])
