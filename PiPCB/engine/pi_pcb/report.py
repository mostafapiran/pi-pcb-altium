"""The review as JSON, Markdown and a single HTML page.

The JSON is the interface for other programs and agents; its shape is versioned by ``schema``.
"""
from __future__ import annotations

import html
import json
import math
import re
import unicodedata
from pathlib import Path

from . import __version__, classify, geometry, knowledge, metrics
from .board import natural_key

SCHEMA = "pi-pcb/review/1"
_ALTIUM_UNIT = 2.54e-6                  # mm in one unit of Altium's coordinates
_WEB = Path(__file__).resolve().parent / "web"
_VERDICTS = {
    "hold": {"en": "Fix before ordering", "fa": "پیش از سفارش اصلاح شود"},
    "improve": {"en": "Can be improved", "fa": "جای بهبود دارد"},
    "open": {"en": "Facts are missing", "fa": "اطلاعات ناقص است"},
    "reviewed": {"en": "Nothing above a hint", "fa": "مورد مهمی پیدا نشد"},
}
_SEVERITY = {"safety": {"en": "Safety", "fa": "ایمنی"}, "error": {"en": "Error", "fa": "خطا"}, "warning": {"en": "Warning", "fa": "هشدار"},
             "info": {"en": "Hint", "fa": "پیشنهاد"}}
_STATUS = {"fail": {"en": "found something", "fa": "مورد یافت شد"}, "open": {"en": "open", "fa": "باز"}, "pass": {"en": "passed", "fa": "سالم"},
           "na": {"en": "not applicable", "fa": "بی‌ارتباط"}}


def _point(place):
    return [round(place[0], 3), round(place[1], 3)] if place else None


def finding_dict(finding):
    return {
        "key": finding.key, "check": finding.check, "variant": finding.variant, "severity": finding.severity, "status": finding.status,
        "message": {language: finding.message(language) for language in ("en", "fa")},
        "fix": {language: finding.fix(language) for language in ("en", "fa")},
        "value": round(finding.value, 4) if finding.value is not None and math.isfinite(finding.value) else None,
        "limit": round(finding.limit, 4) if finding.limit is not None and math.isfinite(finding.limit) else None, "unit": finding.unit,
        "at": _point(finding.at), "layer": finding.layer, "objects": finding.objects[:80], "nets": finding.nets[:80], "items": finding.items,
        "places": [_point(place) for place in finding.places if place], "waived": finding.waived,
    }


def board_dict(board):
    x0, y0, x1, y1 = board.bounds
    return {
        "name": board.name, "source": board.source, "editor": board.editor, "file_version": board.file_version, "size_mm": [round(x1 - x0, 2), round(y1 - y0, 2)],
        "area_mm2": round(board.area, 1), "thickness_mm": board.thickness, "copper_layers": board.copper_layers, "footprints": len(board.footprints),
        "pads": len(board.pads), "tracks": len(board.tracks), "vias": len(board.vias), "zones": sum(zone.kind == "zone" for zone in board.zones), "nets": len(board.nets), "title": board.title, "has_project": board.has_project,
        "project": board.project, "layer_titles": {name: board.layer_title(name) for name in board.copper_layers},
        "origin_mm": [round(value, 4) for value in board.origin],       # places count Y downwards from this point of the editor's own coordinates
        "warnings": board.warnings,
    }


def remarks(board):
    """What the reader of the board could not find or understand, in both languages."""
    result = []
    for warning in board.warnings:
        key, _, names = warning.partition(": ")
        result.append({language: knowledge.note(key, language, names=names) for language in ("en", "fa")})
    return result


def review_dict(review, with_metrics=True):
    """The whole review as plain data."""
    definitions = knowledge.checks(review.board.editor)
    table = classify.net_table(review.board, review.profile)
    data = {
        "schema": SCHEMA, "tool": {"name": "Pi PCB", "version": __version__}, "made_at": review.started, "seconds": round(review.seconds, 2),
        "board": board_dict(review.board), "remarks": remarks(review.board), "verdict": review.verdict, "counts": review.counts(),
        "manufacturer": {"name": review.fab["name"], "declared": review.fab_declared, "source": review.fab["source"], "read_on": review.fab.get("read_on", "")},
        "manufacturer_fit": review.fit,
        "profile": {"file": review.profile.source, "temperature_rise_c": review.profile.temperature_rise_c, "current_model": review.profile.current_model,
                    "nets": review.profile.nets, "unmatched_nets": review.profile.unmatched_nets(review.board.nets)},
        "checks": [{
            "id": result.id, "category": definitions[result.id]["category"], "title": definitions[result.id]["title"], "status": result.status,
            "examined": result.examined, "hidden_findings": result.hidden,
            "note": {language: knowledge.note(result.note, language, **{key: value for key, value in result.note_values.items() if key != "trace"})
                     for language in ("en", "fa")} if result.note else None,
        } for result in review.results],
        "findings": [finding_dict(finding) for finding in review.findings],
        "supplies": [{"net": name, "voltage": info.voltage, "voltage_from": info.voltage_from, "current": info.current}
                     for name, info in sorted(table.items(), key=lambda pair: natural_key(pair[0])) if info.role == "supply"],
        "critical_nets": [{"net": name, "reason": info.reason} for name, info in sorted(table.items()) if info.critical],
        "limits_of_this_review": [
            "It reads geometry and names. It does not simulate, does not read datasheets and does not replace KiCad's own design rules check.",
            "Roles and voltages not declared in the profile are inferred from pin types and net names.",
            "A passed check is a screening result, not proof of compliance with a standard.",
        ],
    }
    if with_metrics:
        data["metrics"] = review.board.cached_for(review.profile, "summary", lambda: metrics.summary(review.board, review.profile))
    return data


def to_json(review, with_metrics=True, indent=1):
    return json.dumps(review_dict(review, with_metrics), ensure_ascii=False, indent=indent)


_LATIN = re.compile(r"\([^()\u0600-\u060b\u060d-\u06ff\u200c]*[0-9A-Za-z][^()\u0600-\u060b\u060d-\u06ff\u200c]*\)|[A-Za-z+/~][^\u0600-\u06ff\u200c]*|[<>]\d[\d.]*")


def isolate(text):
    """Wrap Latin runs in a Persian sentence in direction isolates, so "Board Setup" does not read "Setup Board"."""
    def wrap(match):
        run, tail = match.group(0), ""
        if not run.startswith("("):
            kept = run.rstrip(" .,:;-\u2013")
            while kept.count(")") > kept.count("("):
                kept = kept[:kept.rindex(")")].rstrip()
            while kept.count("(") > kept.count(")"):
                kept = kept[:kept.rindex("(")].rstrip()
            run, tail = kept, run[len(kept):]
        return f"\u2066{run}\u2069{tail}" if run else tail
    return _LATIN.sub(wrap, text)


def to_markdown(review, language="en"):
    """A report to read, to commit beside the design or to paste into an issue."""
    definitions, fa = knowledge.checks(review.board.editor), language == "fa"
    data = board_dict(review.board)
    counts = review.counts()
    words = {
        "title": "بررسی برد" if fa else "Board review", "size": "ابعاد" if fa else "Size", "layers": "لایهٔ مسی" if fa else "copper layers",
        "against": "مقایسه با" if fa else "Judged against", "chosen": "" if review.fab_declared else (" (اعلام نشده؛ نزدیک‌ترین سازندهٔ فهرست)" if fa else " (not declared; the closest listed manufacturer)"),
        "do": "اصلاح" if fa else "Fix", "why": "علت" if fa else "Why", "basis": "مبنا" if fa else "Basis", "rest": "بررسی‌های دیگر" if fa else "Other checks",
        "waived": "پذیرفته‌شده" if fa else "Accepted", "more": "مورد دیگر" if fa else "more",
    }
    lines = [f"# {words['title']}: {data['name']}", "",
             f"**{_VERDICTS[review.verdict][language]}** · " + " · ".join(f"{_SEVERITY[key][language]}: {counts[key]}" for key in _SEVERITY)
             + f" · {_STATUS['open'][language]}: {counts['open']}", "",
             f"{words['size']}: {data['size_mm'][0]} × {data['size_mm'][1]} mm, {len(data['copper_layers'])} {words['layers']}. "
             f"{words['against']}: {review.fab['name']}{words['chosen']}.", ""]
    for remark in remarks(review.board):
        lines += [f"> {isolate(remark[language]) if fa else remark[language]}", ""]
    for severity in _SEVERITY:
        group = [finding for finding in review.active if finding.severity == severity]
        if not group:
            continue
        lines += [f"## {_SEVERITY[severity][language]}", ""]
        for identifier in dict.fromkeys(finding.check for finding in group):
            definition = definitions[identifier]
            lines += [f"### {identifier} · {definition['title'][language]}", ""]
            same = [finding for finding in group if finding.check == identifier]
            say = isolate if fa else str
            lines += [f"- {say(finding.message(language))}" for finding in same]
            hidden = next(result.hidden for result in review.results if result.id == identifier)
            if hidden:
                lines.append(f"- +{hidden} {words['more']}")
            sources = [knowledge.limit(key)["source"] for key in definition["limits"]]
            basis = "; ".join(f"{source['document']}, {source['locator']}" for source in sources)
            lines += ["", f"**{words['why']}:** {say(definition['why'][language])}  ", f"**{words['do']}:** {say(same[0].fix(language))}"]
            if basis:
                lines.append(f"  \n**{words['basis']}:** {say(basis)}")
            lines.append("")
    waived = [finding for finding in review.findings if finding.waived]
    if waived:
        lines += [f"## {words['waived']}", ""] + [f"- {finding.check}: {finding.message(language)} ({finding.waived})" for finding in waived] + [""]
    lines += [f"## {words['rest']}", ""]
    for result in review.results:
        if result.status in ("pass", "na") or (result.status == "open" and not result.findings):
            note = knowledge.note(result.note, language, **{key: value for key, value in result.note_values.items() if key != "trace"}) if result.note else f"{result.examined}"
            lines.append(f"- {result.id} {definitions[result.id]['title'][language]}: {_STATUS[result.status][language]} ({note})")
    return "\n".join(lines) + "\n"


# ---- Altium's Messages panel --------------------------------------------------------------------

_SPELLED = {"\u03a9": "ohm", "\u2126": "ohm", "\u00b5": "u", "\u03bc": "u", "\u00b0": " deg", "\u00b1": "+/-", "\u00d7": "x"}


def one_line(text):
    """Plain ASCII on one line, which Altium's script engine reads alike on every Windows, whatever its code page."""
    text = unicodedata.normalize("NFKD", "".join(_SPELLED.get(letter, letter) for letter in str(text)))
    text = "".join(letter if letter < "\x7f" else "?" for letter in text if not unicodedata.combining(letter))
    return re.sub(r"\s+", " ", text).strip()


def spelled_out(text):
    """A file name in plain ASCII without losing a letter: the others become %number; as the script writes them itself."""
    units = str(text).encode("utf-16-le", errors="surrogatepass")
    codes = (units[index] | units[index + 1] << 8 for index in range(0, len(units), 2))
    return "".join(chr(code) if 32 <= code <= 126 and code != 37 else f"%{code};" for code in codes)


def read_out(text):
    """The file name that spelled_out() wrote."""
    codes = [int(number) if number else ord(letter) for number, letter in re.findall(r"%(\d+);|(.)", text, re.S)]
    return b"".join(code.to_bytes(2, "little") for code in codes).decode("utf-16-le", errors="surrogatepass")


def to_altium(review, page=""):
    """The findings for the script that fills Altium's Messages panel, in fields separated by tabs. A head line

        PiPCB, 1, verdict, counts, file of the page, file of the board          (files as spelled_out() writes them)

    and one line per finding, the worst first:

        severity, check, x1, y1, x2, y2, text

    The rectangle is what to show on a double click, in Altium's own units and absolute coordinates; zeros mean
    the finding has no place. English and plain ASCII.
    """
    board, counts = review.board, review.counts()
    summary = ", ".join(f"{_SEVERITY[key]['en'].lower()} {counts[key]}" for key in _SEVERITY) + f", open {counts['open']}"
    lines = ["\t".join(("PiPCB", "1", _VERDICTS[review.verdict]["en"], summary, spelled_out(page), spelled_out(board.path)))]
    for finding in sorted(review.active, key=lambda item: (item.status == "open", list(_SEVERITY).index(item.severity))):
        label = "Open" if finding.status == "open" else _SEVERITY[finding.severity]["en"]
        box = (0, 0, 0, 0)
        places = [place for place in finding.places if place] or ([finding.at] if finding.at else [])
        if places:
            x0, y0, x1, y1 = geometry.bounds_of(places)
            if max(x1 - x0, y1 - y0) > 25.0:            # spread over the board: show the first, the worst one
                x0, y0, x1, y1 = geometry.bounds_of(places[:1])
            left, right = (round((value + board.origin[0]) / _ALTIUM_UNIT) for value in (x0 - 3.0, x1 + 3.0))
            low, high = (round((board.origin[1] - value) / _ALTIUM_UNIT) for value in (y1 + 3.0, y0 - 3.0))
            box = (left, low, right, high)
        lines.append("\t".join((label, finding.check, *map(str, box), one_line(finding.message("en")))))
    return "\r\n".join(lines) + "\r\n"


# ---- drawing data for the page ----------------------------------------------------------------

def _simplify(points, tolerance):
    """Drop points that lie within the tolerance of the line between the points kept (Douglas-Peucker, iterative)."""
    if len(points) < 4:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        worst, index = tolerance, None
        ax, ay = points[first]
        bx, by = points[last]
        for middle in range(first + 1, last):
            gap = geometry.point_segment_distance(points[middle][0], points[middle][1], ax, ay, bx, by)
            if gap > worst:
                worst, index = gap, middle
        if index is not None:
            keep[index] = True
            stack += [(first, index), (index, last)]
    return [point for point, kept in zip(points, keep) if kept]


def _thin(values, step):
    """A filled outline [x0, y0, x1, y1, ...] in mm as whole micrometres, leaving out every corner nearer than step (mm)
    to the last one kept. Linear time, for boards whose fills have too many corners for _simplify."""
    limit = step * 1000.0
    kept = []
    append = kept.append
    last_x = last_y = None
    for index in range(0, len(values) - 1, 2):
        x, y = values[index] * 1000.0, values[index + 1] * 1000.0
        if last_x is None or abs(x - last_x) >= limit or abs(y - last_y) >= limit:
            append(int(round(x)))
            append(int(round(y)))
            last_x, last_y = x, y
    return kept


def drawing(board, most_points=250000):
    """Board geometry for the canvas: flat arrays in micrometres, one set per copper layer."""
    um = lambda value: int(round(value * 1000))
    flat = lambda points: [um(value) for point in points for value in point]
    total = sum(len(piece.points) // 2 for zone in board.zones for piece in zone.fills)
    tolerance = 0.02 if total < 60000 else 0.05 if total < most_points else 0.15
    layers = {name: {"tracks": [], "pads": [], "zones": []} for name in board.copper_layers}
    for track in board.tracks:
        if track.layer in layers:
            for a, b in track.segments:
                layers[track.layer]["tracks"].append([um(a[0]), um(a[1]), um(b[0]), um(b[1]), um(track.width)])
    for zone in board.zones:
        for piece in zone.fills:
            if piece.layer in layers:
                if total < 60000:                   # few corners: the slower simplification keeps the shape best
                    points = list(zip(piece.points[0::2], piece.points[1::2]))
                    layers[piece.layer]["zones"].append(flat(_simplify(points, tolerance)))
                else:
                    layers[piece.layer]["zones"].append(_thin(piece.points, tolerance))
    through = []
    for pad in board.pads:
        shapes = [flat(shape) for shape in pad.shapes]
        if pad.kind in ("thru_hole", "np_thru_hole"):
            through.append([shapes[0], um(pad.x), um(pad.y), um(min(pad.drill)) if pad.drill else 0])
        else:
            for layer in pad.layers:
                if layer in layers:
                    layers[layer]["pads"].extend(shapes)
    parts = [[footprint.reference, um(footprint.x), um(footprint.y), footprint.side, [um(value) for value in footprint.bounds]]
             for footprint in board.footprints if footprint.reference and footprint.pads and not footprint.library_id.startswith("Free:")]
    return {"bounds": [um(value) for value in board.bounds], "edges": [flat(edge) for edge in board.edges], "layers": layers, "through": through,
            "titles": {name: board.layer_title(name) for name in layers},
            "vias": [[um(via.x), um(via.y), um(via.diameter), um(via.drill)] for via in board.vias], "parts": parts}


def page(review, live=None):
    """The HTML page with everything inside: it opens without a network. ``live`` adds the address of a running session."""
    data = {"review": review_dict(review), "drawing": drawing(review.board), "definitions": knowledge.check_document(review.board.editor), "limits": knowledge.limits(),
            "fabs": {key: {"name": fab["name"], "kind": fab["kind"]} for key, fab in knowledge.fabs().items()},
            "words": {"verdicts": _VERDICTS, "severity": _SEVERITY, "status": _STATUS}, "live": live, "language": review.profile.language,
            "library": knowledge.library_path() is not None}
    # "</" would end the script element early, whatever the board's names contain
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    text = (_WEB / "page.html").read_text(encoding="utf-8")
    return (text.replace("/*STYLE*/", (_WEB / "page.css").read_text(encoding="utf-8"))
            .replace("/*SCRIPT*/", (_WEB / "page.js").read_text(encoding="utf-8"))
            .replace("__TITLE__", html.escape(f"Pi PCB · {review.board.name}"))
            .replace('"__DATA__"', payload))
