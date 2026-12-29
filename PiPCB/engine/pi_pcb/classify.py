"""What is this net, and what is this part?

KiCad stores the electrical type of every pin on the board, which is the best evidence there is
("power_in" is a supply pin whatever the net is called). Names are used where it is missing.
Everything guessed here can be overridden in the project profile (see profile.py), and the report
says which facts were declared and which were inferred.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

GROUND = re.compile(r"^(?:[ADPSCEHLI]|SIG|SYS|USB|PWR|ISO|MOT)?_?GND(?:[ADPSC]|IO|REF|ISO|PWR|\d+)?$|^GND[_.\- ]\w{1,8}$|^VSS\w{0,4}$|^0V\d?$|^COM_GND$", re.I)
CHASSIS = re.compile(r"^(?:EARTH|PE|CHASSIS|SHIELD|SHLD|CASE|FGND|EGND|CGND)\w*$", re.I)
NOT_A_SUPPLY = re.compile(r"(?:^|[_.\-/])(?:N?EN|ENABLE|PG|PGOOD|PWRGD|SENSE|SNS|FB|DET|DETECT|ALERT|FAULT|FLT|ADJ|SW|STAT|CTRL|ON|OFF|MON|ISENSE|OK|RST|RESET|(?:PWR_?)?(?:BUT|BTN|BUTTON|KEY))\d?(?:$|[_.\-)])", re.I)
SUPPLY = re.compile(
    r"^[+\-]?\d+(?:[.,]\d+)?V\d*\w{0,6}$|^[+\-]\d+(?:[.,]\d+)?$|^V[_\-]?(?:CC|DD|BUS|BAT|BATT|IN|OUT|SYS|PP|EE|M|MOT|AA|IO|CORE|USB|REG|TT|DDQ|CAP|SUP|SUPPLY|PWR|LOGIC|RAW|EXT|DC|PERI|MEM|PLL|ANA|DIG)\w{0,8}$"
    r"|^[+\-]?V?(?:BAT|BATT|BATTERY)[+]?$|^(?:PWR|POWER|AVDD|AVCC|DVDD|DVCC|IOVDD|VREG)\w*$|^[+]V\w*$|^[+]?(?:DC|HV)[_\-]?(?:BUS|LINK|DC)\w{0,4}[+]?$", re.I)
SUPPLY_PIN = re.compile(                                # what a chip calls its supply and ground pins
    r"^(?:[ADGPS]?V(?:CC|DD|BAT|SYS|BUS|SS|EE|M|S)|[ADPS]?GND|V?(?:BAT|SYS)|VCAP|EPAD|VS?[+])(?:[_ (/\-]*(?:\d{1,2}(?!\d)|[ABDPQS]|IO|SPI|PLL|USB|CORE|IN|INT|EXT|ANA|DIG|LV|HV|PWR|LOGIC|EP|PAD|POWER ?PAD))*\)?$"
    r"|^[AP]?VIN(?:_?(?:\d{1,2}|[AB]|LV|HV|PWR))?$", re.I)
VOLTAGE = re.compile(r"(?<![A-Z0-9.])([+\-]?)(\d{1,4})(?:V(\d{1,2})(?!\d)|[.,](\d{1,2})V|V(?![A-Z0-9]*\d))", re.I)
MAINS = re.compile(r"(?:^|[_.\-/])(?:MAINS|VAC|AC[_\-]?(?:L|N|IN|LINE|HOT)|LINE|NEUTRAL|LIVE|PHASE[_\-]?[LUVW]?)\d?(?:$|[_.\-/])", re.I)

CLOCK = re.compile(r"(?:^|[^A-Z])(?:[A-Z]{0,5}CLK|CLOCK|CK|REFCLK|[MBPHX]CLK|SCK|TCK|[X]?TAL\d?|EXTAL|OSC|XIN|XOUT|XI|XO|XC[12]|XL[12])(?:_?(?:IN|OUT|P|N|\d+))?(?:$|[^A-Z])", re.I)
SLOW_CLOCK = re.compile(r"(?:SWD?CLK|TCK|TCLK|DSCLK|SCL$|LRCK|32K|XL[12]|RTC)", re.I)
RADIO = re.compile(r"(?:^|[/_.\-])(?:RF|ANT|ANTENNA|LNA|RFIO)(?:$|[/_.\-\d])", re.I)

ESD_PART = re.compile(r"ESD|TVS|USBLC|PESD|PUSB3|RCLAMP|SRV05|SRV25|SP05\d|SP30\d|SP40\d|TPD\d|ESDA|PRTR|IP42|CDSOT|SMF\d|SMAJ|SMBJ|SMCJ|P6KE|1\.5KE|NUP2|CM1213|SM712|LESD|GSOT|TRANSIL|TRANSZORB|SURGE", re.I)
RADIO_MODULE = re.compile(r"ESP32|ESP8266|ESP-(?:0\d|1\d)|WROOM|WROVER|BM15|BL65\d|BL654|RN4\d|HC-0[56]|MDBT|RAK\d|RFM\d|ATWINC|BGM\d|PAN\d{4}|ANNA-|NINA-|NORA-|MKW|CC2640.*MODULE|E73-|E22-|NRF\d+.*(?:MODULE|MOD)", re.I)
EXTERNAL_ANTENNA = re.compile(r"WROOM-32U|WROOM-1U|WROVER-I|-U\b|U\.?FL|IPEX", re.I)

_PREFIX = {
    "R": "resistor", "RN": "resistor", "RV": "resistor", "RT": "resistor", "NTC": "resistor", "PTC": "fuse", "RP": "resistor",
    "C": "capacitor", "CP": "capacitor", "CE": "capacitor", "L": "inductor", "FB": "ferrite", "BLM": "ferrite",
    "D": "diode", "LED": "led", "Z": "diode", "ZD": "diode", "TVS": "diode", "DZ": "diode",
    "Q": "transistor", "U": "ic", "IC": "ic", "VR": "ic", "REG": "ic",
    "J": "connector", "P": "connector", "CN": "connector", "CON": "connector", "CONN": "connector", "USB": "connector", "DC": "connector", "XS": "connector", "SK": "connector",
    "Y": "crystal", "XTAL": "crystal", "XT": "crystal", "OSC": "crystal", "SW": "switch", "S": "switch", "BTN": "switch", "KEY": "switch",
    "F": "fuse", "K": "relay", "RL": "relay", "RLY": "relay", "T": "transformer", "TR": "transformer",
    "TP": "testpoint", "FID": "fiducial", "H": "mounting_hole", "MH": "mounting_hole", "HOLE": "mounting_hole",
    "VT": "transistor", "VD": "diode", "DA": "ic", "DD": "ic", "XP": "connector", "HL": "led", "ZQ": "crystal", "SB": "switch",
    "JP": "jumper", "SJ": "jumper", "NT": "jumper", "BT": "battery", "BAT": "battery", "MK": "audio", "MIC": "audio", "LS": "audio", "BZ": "audio",
}


_SOCKET = re.compile(r"(?:^|[:_\- ])(?:CONN|CONNECTOR|CON(?=-)|JST|HDR|PINHEADER|PINSOCKET|TERMINALBLOCK|FPC|FFC|RJ45|SIM+\d|SIMM|SODIMM|DIMM|SIM4X\d|M\.2|MOLEX|HIROSE)", re.I)
REGULATOR = re.compile(r"REGULATOR|BUCK|BOOST|CONVERTER|DC-?DC|STEP-?(?:UP|DOWN)|SWITCHING|PMIC|CHARGER|TPS\d|TLV6\d|LMR?\d{4,}|LT\d{4}|LTC\d{4}|MP\d{4}|AP6\d|XL\d{4}|MT\d{4}|SY\d{4}|NCP\d|MCP16\d|ADP\d|BQ\d|NPM\d|AOZ\d", re.I)


_UNNAMED = re.compile(r"^Net-\(|^unconnected-\(|^Net[A-Z]{1,4}\$?\d+[A-Z]?(?:_[A-Z]\d*)?_[\w$]{1,6}$")


def is_unnamed(net):
    """A name the program made up from a pin: KiCad's "Net-(U1-Pad3)" and "unconnected-(...)", Altium's "NetU1_3"."""
    return _UNNAMED.match(net) is not None


_WORDS = [(family, re.compile(pattern, re.I)) for family, pattern in (
    ("ferrite", r"\bFERRITE|\bBEAD\b"), ("capacitor", r"\bCAPACITOR|\bCAP\b"), ("resistor", r"\bRESISTOR|\bRES\b"), ("inductor", r"\bINDUCTOR|\bCHOKE"),
    ("transformer", r"\bTRANSFORMER|\bBALUN"), ("crystal", r"\bCRYSTAL"), ("connector", r"\bCONN(?:ECTOR)?\b|\bHEADER\b|\bRECEPTACLE|\bSOCKET\b"),
    ("transistor", r"\bTRANSISTOR|\bMOSFET"), ("diode", r"\bDIODE|\bTVS\b"))]


# How distributors begin a description, which Altium libraries often keep: "MOSFET 2P-CH 20V 2.9A CHIPFET", "CONN RCPT 20POS 0.4MM SMD"
_LEADING = {"MOSFET": "transistor", "TRANS": "transistor", "CONN": "connector", "DIODE": "diode", "TVS": "diode", "CAP": "capacitor", "RES": "resistor", "IND": "inductor",
            "FERRITE": "ferrite", "CRYSTAL": "crystal", "LED": "led", "FUSE": "fuse", "RELAY": "relay", "SWITCH": "switch"}
_CONTROLS = re.compile(r"DRIVER|DRVR|DVR|GATE|CTRL|CONTROL|PROTECT", re.I)


def leaf(net):
    """The part of a net name after its sheet path."""
    return net.rsplit("/", 1)[-1] if not net.startswith("Net-(") else net


def is_ground(net):
    name = leaf(net)
    return bool(name) and (GROUND.match(name) is not None or CHASSIS.match(name) is not None) and not NOT_A_SUPPLY.search(name)


def is_chassis(net):
    return CHASSIS.match(leaf(net)) is not None


def is_supply_name(net):
    name = leaf(net)
    return bool(name) and SUPPLY.match(name) is not None and not NOT_A_SUPPLY.search(name) and not is_ground(net)


def supply_pins_known(footprint):
    """Does the library say which pins are supplies? A type that was read from the pin's name does not count."""
    return any(pad.pin_type.startswith("power") and not pad.pin_type.endswith("+by_name") for pad in footprint.pads)


def voltage_from_name(net):
    """(volts, source) read from a net name: "+3V3" -> 3.3, "VBUS" -> 5. None when the name does not say."""
    name = leaf(net)
    if NOT_A_SUPPLY.search(name):
        return None
    if re.fullmatch(r"[+]?(?:VBUS|USB_?5V|VUSB|5VUSB|\+5VUSB)\w{0,6}", name, re.I) and not VOLTAGE.search(name):
        return 5.0
    match = VOLTAGE.search(name)
    if not match:
        return None
    sign, whole, after, decimal = match.groups()
    volts = float(f"{whole}.{after or decimal or 0}")
    return -volts if sign == "-" else volts


def is_mains(net):
    return MAINS.search(leaf(net)) is not None


def component_kind(footprint):
    """A coarse part family from the library name, the reference prefix and the pads."""
    library = footprint.library_id
    if not footprint.pads:
        return "graphic"
    if re.search(r"MountingHole|Mounting_Hole", library, re.I):
        return "mounting_hole"
    if re.search(r"Fiducial", library, re.I):
        return "fiducial"
    if re.search(r"TestPoint|Test_Point", library, re.I):
        return "testpoint"
    if re.search(r"NetTie|SolderJumper", library, re.I):
        return "jumper"
    prefix = re.match(r"[A-Za-z]*", footprint.reference).group(0).upper()
    text = f"{library} {footprint.value}"
    if _SOCKET.search(text) and prefix not in ("R", "C", "L", "D", "Q", "SW", "TP"):
        return "connector"
    if RADIO_MODULE.search(text) and len(footprint.pads) >= 8:
        return "module"
    if re.search(r"(?:^|[:_])(?:Crystal|Resonator|Oscillator)", library, re.I):
        return "crystal"
    if prefix in ("D", "LED") and re.search(r"LED", text, re.I):
        return "led"
    kind = _PREFIX.get(prefix)
    if kind == "ic" and not _CONTROLS.search(footprint.description):       # some designers call everything with many pins U
        kind = _LEADING.get(re.match(r"\w*", footprint.description).group(0).upper(), kind)
    if prefix == "X" and re.search(r"MHz|kHz|XTAL|crystal", text, re.I):
        return "crystal"
    if kind is None:
        words = f"{footprint.fields.get('Library Ref', '')} {footprint.value} {footprint.description}"
        kind = next((family for family, pattern in _WORDS if pattern.search(words)), None)
    if kind is None:
        kind = "ic" if len(footprint.pads) >= 6 and footprint.is_smd else "other"
    return kind


_CHIP = re.compile(r"(?:^|[_:\W]|(?<=[A-Za-z]))(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")
_IPC_CHIP = re.compile(r"(?:CAPC|RESC|INDC|BEADC|LEDC|FUSC|DIOC)(\d{4})(?:X\d{2,3})?[LMN]?\b|(?:CAPC|RESC|INDC|BEADC|LEDC|FUSC|DIOC)(\d{2,3})X(\d{2,3})X", re.I)
_METRIC = {"0402": "01005", "0603": "0201", "1005": "0402", "1608": "0603", "2012": "0805", "2013": "0805", "3216": "1206", "3225": "1210", "4532": "1812",
           "5025": "2010", "6332": "2512"}


def chip_size(library_id):
    """The size code of a chip part in inches ("0603") from its footprint's name, or None.

    KiCad writes R_0603_1608Metric; names after IPC-7351, common in Altium libraries, give millimetres:
    RESC1608X50N, or in hundredths CAPC100X50X56L25N.
    """
    name = library_id.rsplit(":", 1)[-1]
    match = _IPC_CHIP.search(name)
    if match:
        if match.group(1):
            return _METRIC.get(match.group(1))
        return _METRIC.get(f"{round(int(match.group(2)) / 10):02d}{round(int(match.group(3)) / 10):02d}")
    match = _CHIP.search(name)
    return match.group(1) if match else None


def farads(value):
    """"100nF", "0.1uF", "4u7", "10u/25V" as farads; None when it cannot be read."""
    text = value.replace("\u00b5", "u").replace("\u03bc", "u").replace(",", ".")
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s*([pnum])(\d*)", text, re.I)
    if not match:
        return None
    scale = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}[match.group(2).lower()]
    return float(match.group(1) + ("." + match.group(3) if match.group(3) else "")) * scale


def ohms(value):
    """"4k7", "0R", "R010", "10mR", "0.01", "10 kOhm" as ohms; None when it cannot be read."""
    text = value.replace("\u03a9", "R").replace("\u2126", "R").replace(",", ".").strip()
    match = re.match(r"(\d*)([RkKMm])(\d+)|(\d+(?:\.\d+)?)\s*([mkKMR]?)", text)
    if not match:
        return None
    whole, letter, part, number, unit = match.groups()
    scale = {"R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "m": 1e-3, "": 1.0}
    if letter:
        return float(f"{whole or 0}.{part}") * scale[letter]
    return float(number) * scale[unit]


# ---- interfaces -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Interface:
    key: str
    pattern: "re.Pattern"
    fast: bool                      # does its return path and length matching matter?


_INTERFACES = [Interface(key, re.compile(pattern, re.I), fast) for key, pattern, fast in (
    ("ddr", r"DQS|DDR|LPDDR|SDRAM", True),
    ("usb3", r"USB3|USB_?SS|SS(?:TX|RX)|USB\d?.*[_.\-](?:SS)?(?:TX|RX)", True),
    ("hdmi", r"HDMI|TMDS|DVI", True),
    ("pcie", r"PCI_?E|PCIEX|(?:^|[/_.])PE[TR]\d?", True),
    ("sata", r"SATA", True),
    ("displayport", r"DISPLAYPORT|(?:^|[/_.])E?DP[_.\-]?(?:TX|ML|LANE|AUX)", True),
    ("mipi", r"MIPI|D-?PHY|C-?PHY|(?:^|[/_.])(?:DSI|CSI|CAM)\d?", True),
    ("serdes", r"SGMII|SERDES|XAUI|SFP|(?:^|[/_.])(?:GTX|GTP|GTH|MGT)", True),
    ("ethernet", r"(?:^|[/_.])(?:ETH|MDI|TRD|TRX|BI_D|GBE|LAN|PHY)|RJ45|(?:^|[/_.])[TR]D[_]?\d?[+\-_]", True),
    ("lvds", r"LVDS", True),
    ("can", r"(?:^|[/_.\-])CAN(?:FD)?\d?(?:[_\-]?[HL])?(?:$|[/_.\-])|CAN[HL]", False),
    ("rs485", r"RS-?485|RS-?422|(?:^|[/_.])485", False),
    ("usb2", r"USB|(?:^|[/_.(\-])U?\d*D(?:[+\-]|_?[PMN])\)?$|HSD|FSD", True),
)]


def interface_of(net):
    """The interface family a net name points to, or None."""
    for interface in _INTERFACES:
        if interface.pattern.search(net):
            return interface
    return None


_PAIR_ENDS = (
    (re.compile(r"^(.*[_.\-/ ])P(\d*\)?)$", re.I), "N"),
    (re.compile(r"^(.*)\+(\d*\)?)$"), "-"),
    (re.compile(r"^(.*D)P(\d*\)?)$", re.I), "M"),
    (re.compile(r"^(.*(?:TX|RX|CLK|CK|DQS\d*|TD|RD|TRD\d?|LANE\d?|D\d+|TX\d+|RX\d+|HSI|HSO))P(\d*\)?)$", re.I), "N"),
    (re.compile(r"^(.*CAN\d?_?)H(\)?)$", re.I), "L"),
)


def pair_partner(net):
    """The name the negative half would have if this net is the positive half of a pair."""
    for pattern, negative in _PAIR_ENDS:
        match = pattern.match(net)
        if match:
            head, tail = match.groups()
            letter = net[len(head)]
            yield head + (negative.lower() if letter.islower() else negative) + tail


@dataclass
class Pair:
    name: str
    positive: str
    negative: str
    interface: Optional[Interface]


def differential_pairs(board, profile=None):
    """Pairs whose two halves both exist on the board. Supplies and grounds never form a pair."""
    def build():
        names = set(board.nets)
        pairs, used = [], set()
        for _name, positive, negative in board.declared_pairs:          # Altium keeps a list of pairs, whatever they are called
            if positive in names and negative in names and positive != negative and not {positive, negative} & used:
                pairs.append(Pair(f"{leaf(positive)} / {leaf(negative)}", positive, negative, interface_of(positive)))
                used.update((positive, negative))
        for net in sorted(names):
            if net in used or is_ground(net) or is_supply_name(net):
                continue
            for partner in pair_partner(net):
                if partner in names and partner not in used and partner != net:
                    if is_ground(partner) or is_supply_name(partner):
                        continue
                    pairs.append(Pair(f"{leaf(net)} / {leaf(partner)}", net, partner, interface_of(net)))
                    used.update((net, partner))
                    break
        return pairs
    return board.cached("pairs", build)


# ---- net roles --------------------------------------------------------------------------------

@dataclass
class NetInfo:
    name: str
    role: str                       # ground | supply | signal
    voltage: Optional[float] = None
    voltage_from: str = ""          # declared | name
    current: Optional[float] = None
    critical: bool = False
    reason: str = ""                # why it is critical: clock, usb2, rf, declared, ...
    mains: bool = False
    pair: Optional[str] = None      # the other half of its differential pair


def net_table(board, profile):
    """NetInfo for every net, with the declarations of the profile applied on top of the guesses."""
    def build():
        table = {}
        power_pins, driven = {}, {}
        for pad in board.pads:
            kind = pad.pin_type.split("+")[0]
            if kind in ("power_in", "power_out") and pad.net and not is_ground(pad.pin_name):
                power_pins[pad.net] = power_pins.get(pad.net, 0) + 1
                if kind == "power_out":
                    driven[pad.net] = True
        for net in board.nets:
            info = NetInfo(net, "signal")
            if is_ground(net):
                info.role = "ground"
            elif is_supply_name(net) or (power_pins.get(net, 0) >= 1 and len(board.pads_by_net.get(net, ())) >= 2
                                         and not NOT_A_SUPPLY.search(leaf(net))):
                info.role = "supply"
            volts = voltage_from_name(net) if info.role == "supply" else None
            if volts is not None:
                info.voltage, info.voltage_from = volts, "name"
            info.mains = is_mains(net)
            table[net] = info
        for pair in differential_pairs(board, profile):
            for net, other in ((pair.positive, pair.negative), (pair.negative, pair.positive)):
                info = table[net]
                info.pair = other
                if pair.interface is not None and pair.interface.fast:
                    info.critical, info.reason = True, pair.interface.key
        for net, info in table.items():
            if info.role != "signal" or info.critical:
                continue
            name = leaf(net)
            if RADIO.search(net):
                info.critical, info.reason = True, "rf"
            elif CLOCK.search(name) and not SLOW_CLOCK.search(name):
                info.critical, info.reason = True, "clock"
            elif re.search(r"\d+\s*OHM|DIFF|RF|CLK|HIGH.?SPEED", board.net_class_of.get(net, ""), re.I):
                info.critical, info.reason = True, "net-class"
        for net, declared in profile.match_nets(board.nets).items():
            info = table[net]
            if declared.get("role") in ("ground", "supply", "signal"):
                info.role = declared["role"]
            if declared.get("voltage") is not None:
                info.voltage, info.voltage_from = float(declared["voltage"]), "declared"
                if info.role == "signal" and "role" not in declared:
                    info.role = "supply"
            if declared.get("current") is not None:
                info.current = float(declared["current"])
            if "critical" in declared:
                info.critical, info.reason = bool(declared["critical"]), "declared"
            if "mains" in declared:
                info.mains = bool(declared["mains"])
        return table
    return board.cached_for(profile, "net_table", build)


def grounds(board, profile):
    return {name for name, info in net_table(board, profile).items() if info.role == "ground" and not is_chassis(name)} \
        or {name for name, info in net_table(board, profile).items() if info.role == "ground"}


def supplies(board, profile):
    return {name for name, info in net_table(board, profile).items() if info.role == "supply"}
