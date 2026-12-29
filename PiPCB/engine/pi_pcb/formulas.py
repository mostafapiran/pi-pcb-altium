"""The formulas behind the checks, written from the documents named in data/limits.json."""
from __future__ import annotations

import math

from . import impedance, knowledge

MIL = 0.0254
SPEED_OF_LIGHT_MM_PS = 0.299792458
COPPER_RESISTIVITY = 1.724e-8       # ohm metre at 20 C


def _fit(copper_mm, internal):
    data = knowledge.limit("ipc2152.fit")
    if not internal:
        return data["external"]
    return min(data["internal"], key=lambda row: abs(row["copper_um"] - copper_mm * 1000))


def track_current(width_mm, copper_mm=0.035, rise_c=10.0, internal=False, model="ipc-2152"):
    """Current in A that heats a track by rise_c."""
    if min(width_mm, copper_mm, rise_c) <= 0:
        raise ValueError("width, copper thickness and temperature rise must be positive")
    if model == "ipc-2152":
        fit = _fit(copper_mm, internal)
        heat_per_amp = fit["K"] * (width_mm / MIL) ** fit["b"] * (copper_mm / MIL) ** fit["c"]
        return (rise_c / heat_per_amp) ** (1 / fit["a"])
    if model == "ipc-2152-vacuum":
        data = knowledge.limit("ipc2152.vacuum")
        return data["k0"] * rise_c ** data["k1"] * (1550.0 * width_mm * copper_mm) ** (data["m0"] * rise_c ** data["m1"])
    if model == "ipc-2221":
        data = knowledge.limit("ipc2221.current")
        area = width_mm * copper_mm / MIL ** 2
        return (data["internal_k"] if internal else data["external_k"]) * rise_c ** 0.44 * area ** 0.725
    raise ValueError(f"Unknown current model {model!r}")


def track_width(current_a, copper_mm=0.035, rise_c=10.0, internal=False, model="ipc-2152"):
    """Width in mm that carries a current with this temperature rise."""
    if current_a <= 0:
        raise ValueError("current must be positive")
    low, high = 1e-4, 1.0
    while track_current(high, copper_mm, rise_c, internal, model) < current_a:
        high *= 2
        if high > 1e4:
            raise ValueError("no practical width carries this current")
    for _ in range(80):
        middle = (low + high) / 2
        if track_current(middle, copper_mm, rise_c, internal, model) < current_a:
            low = middle
        else:
            high = middle
    return high


def via_current(drill_mm, plating_mm=0.02, rise_c=10.0, model="ipc-2152"):
    """A via is rated like a track with the same copper cross-section (ECSS 13.6.3f, IPC-2152 A.3.4)."""
    area = math.pi * plating_mm * (drill_mm + plating_mm)
    return track_current(area / 0.035, 0.035, rise_c, False, model)


def track_resistance(length_mm, width_mm, copper_mm=0.035, temperature_c=20.0):
    """Resistance in ohm."""
    resistivity = COPPER_RESISTIVITY * (1 + 0.00393 * (temperature_c - 20.0))
    return resistivity * (length_mm / 1000) / ((width_mm / 1000) * (copper_mm / 1000))


def spacing(voltage, column="B4"):
    """IPC-2221C conductor spacing in mm for a voltage (DC or AC peak)."""
    data = knowledge.limit("ipc2221c.spacing")
    if column not in data["columns"]:
        raise ValueError(f"column must be one of {', '.join(data['columns'])}")
    volts = abs(voltage)
    for row in data["rows"]:
        if volts <= row["up_to_v"]:
            return row[column]
    return data["rows"][-1][column] + (volts - 500.0) * data["per_volt_above_500"][column]


def creepage(voltage_rms, column="pcb_pd2"):
    """IEC 60664-1 creepage distance in mm: the row that covers the voltage, without interpolation."""
    data = knowledge.limit("iec60664.creepage")
    if column not in data["columns"]:
        raise ValueError(f"column must be one of {', '.join(data['columns'])}")
    for row in data["rows"]:
        if abs(voltage_rms) <= row["up_to_v"]:
            return row[column]
    raise ValueError("The table ends at 1000 V")


def effective_permittivity(width_mm, height_mm, epsilon_r):
    """Quasi-static microstrip (Hammerstad)."""
    ratio = width_mm / height_mm
    factor = (1 + 12 / ratio) ** -0.5
    if ratio < 1:
        factor += 0.04 * (1 - ratio) ** 2
    return (epsilon_r + 1) / 2 + (epsilon_r - 1) / 2 * factor


def microstrip_impedance(width_mm, height_mm, epsilon_r):
    """Impedance in ohm of a single outer track over a plane. A first estimate, not a field solution."""
    if min(width_mm, height_mm) <= 0 or epsilon_r < 1:
        raise ValueError("width and height must be positive and epsilon_r at least 1")
    ratio = width_mm / height_mm
    effective = effective_permittivity(width_mm, height_mm, epsilon_r)
    if ratio <= 1:
        return 60 / math.sqrt(effective) * math.log(8 / ratio + ratio / 4)
    return 120 * math.pi / (math.sqrt(effective) * (ratio + 1.393 + 0.667 * math.log(ratio + 1.444)))


def delay_ps_per_mm(epsilon_effective):
    return math.sqrt(epsilon_effective) / SPEED_OF_LIGHT_MM_PS


def critical_length_mm(rise_time_ns, epsilon_effective=3.2):
    """Length whose one-way delay is a sixth of the rise time: longer tracks behave as transmission lines."""
    return rise_time_ns * 1000 / 6 / delay_ps_per_mm(epsilon_effective)


CALCULATORS = {
    "track_width": (track_width, "Width for a current", {"current_a": 2.0, "copper_mm": 0.035, "rise_c": 10.0, "internal": False, "model": "ipc-2152"}, "mm"),
    "track_current": (track_current, "Current of a track", {"width_mm": 1.0, "copper_mm": 0.035, "rise_c": 10.0, "internal": False, "model": "ipc-2152"}, "A"),
    "via_current": (via_current, "Current of one via", {"drill_mm": 0.3, "plating_mm": 0.02, "rise_c": 10.0, "model": "ipc-2152"}, "A"),
    "track_resistance": (track_resistance, "Resistance of a track", {"length_mm": 50.0, "width_mm": 1.0, "copper_mm": 0.035, "temperature_c": 20.0}, "ohm"),
    "spacing": (spacing, "Conductor spacing for a voltage, IPC-2221C", {"voltage": 48.0, "column": "B4"}, "mm"),
    "creepage": (creepage, "Creepage for a working voltage, IEC 60664-1", {"voltage_rms": 230.0, "column": "pcb_pd2"}, "mm"),
    "microstrip_impedance": (microstrip_impedance, "Impedance of an outer track over a plane, by formula", {"width_mm": 0.3, "height_mm": 0.2, "epsilon_r": 4.2}, "ohm"),
    "track_impedance": (impedance.track_impedance, "Impedance of a track, by field solution; ground beside it and a second plane may be given",
                        {"width_mm": 0.35, "height_mm": 0.2, "epsilon_r": 4.3, "copper_mm": 0.035, "ground_gap_mm": 0.0, "height_above_mm": 0.0}, "ohm"),
    "pair_impedance": (impedance.pair_impedance, "Differential impedance of a pair, by field solution; ground beside it and a second plane may be given",
                       {"width_mm": 0.28, "gap_mm": 0.15, "height_mm": 0.21, "epsilon_r": 4.3, "copper_mm": 0.035, "ground_gap_mm": 0.0, "height_above_mm": 0.0}, "ohm"),
    "critical_length": (critical_length_mm, "Length from which a track is a transmission line", {"rise_time_ns": 1.0, "epsilon_effective": 3.2}, "mm"),
}


_SOURCES = {"spacing": "ipc2221c.spacing", "creepage": "iec60664.creepage"}
_MODEL_SOURCES = {"ipc-2152": "ipc2152.fit", "ipc-2152-vacuum": "ipc2152.vacuum", "ipc-2221": "ipc2221.current"}


def _source(name, values):
    """The document a result rests on; None for textbook formulas."""
    key = _SOURCES.get(name) or _MODEL_SOURCES.get(values.get("model"))
    if name in ("track_impedance", "pair_impedance"):
        return "two-dimensional field solution (method of moments), without solder mask; within about 2 % for the cross-section given"
    return knowledge.limit(key)["source"] if key else None


def calculate(name, inputs=None):
    """Run a calculator by name. Missing inputs take the example values, which the result names."""
    if name not in CALCULATORS:
        raise ValueError(f"Unknown calculator {name!r}. Known: {', '.join(CALCULATORS)}")
    function, title, example, unit = CALCULATORS[name]
    inputs = dict(inputs or {})
    unknown = sorted(set(inputs) - set(example))
    if unknown:
        raise ValueError(f"Unknown inputs: {', '.join(unknown)}. Accepted: {', '.join(example)}")
    values = {**example, **inputs}
    return {"calculator": name, "title": title, "result": function(**values), "unit": unit, "inputs": values,
            "defaults_used": sorted(set(example) - set(inputs)), "source": _source(name, values) or "textbook formula, a first estimate"}
