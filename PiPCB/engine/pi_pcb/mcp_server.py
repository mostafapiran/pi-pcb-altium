"""Pi PCB as a Model Context Protocol server on stdio, for any agent that speaks MCP.

It answers both eras of the protocol: the stateless revision 2026-07-28 (``server/discover``,
version in ``_meta`` of every request) and the earlier revisions that open with ``initialize``.
Standard library only; one JSON-RPC message per line on stdin and stdout, logs on stderr.
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from . import __version__, classify, engine, formulas, kicad_file, knowledge, metrics, report, rules_export, session
from . import profile as profile_module

MODERN = ["2026-07-28"]
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
INSTRUCTIONS = (
    "Pi PCB reviews KiCad boards (.kicad_pcb) and Altium Designer boards and projects (.PcbDoc, .PrjPcb) for manufacturability, power, signal integrity, EMC and assembly. "
    "Start with review_board on a file path. Findings carry a status: 'fail' breaks a limit, 'open' lacks a fact such as a current. "
    "Supply missing currents and voltages through the 'profile' argument (see profile_template) and review again. "
    "Every limit names its source; explain_check shows it. Results are screening results, not certification."
)


class ToolError(Exception):
    """Reported to the agent as a tool result with isError, so it can correct its call."""


def _board(path, variant=None):
    if not path:
        raise ToolError("Give 'path', the absolute path of a .kicad_pcb, .PcbDoc or .PrjPcb file.")
    target = Path(path).expanduser()
    if target.suffix.lower() not in session.BOARD_FILES:
        raise ToolError(f"{target} is neither a KiCad nor an Altium board. Convert other formats first with import_board.")
    if not target.exists():
        raise ToolError(f"No such file: {target}")
    try:
        return session.load_board(target, variant)
    except kicad_file.BoardReadError as error:
        raise ToolError(str(error)) from error


def _profile(board, arguments):
    try:
        if arguments.get("profile") is not None:
            data = dict(arguments["profile"])
            data.setdefault("schema", profile_module.SCHEMA)
            profile = profile_module.from_dict(data)
        else:
            profile = session.load_profile(board)
    except profile_module.ProfileError as error:
        raise ToolError(f"The profile is not valid: {error}") from error
    if arguments.get("fab"):
        profile.fab = arguments["fab"]
    if arguments.get("language"):
        profile.language = arguments["language"]
    return profile


def _compact(review, language, most):
    """The review in a size an agent can read: every check's status, the worst findings in full."""
    data = report.review_dict(review, with_metrics=False)
    findings = data["findings"]
    for finding in findings:
        finding["message"] = finding["message"][language]
        finding["fix"] = finding["fix"][language]
        finding["items"] = finding["items"][:10]
        finding["places"] = finding["places"][:10]
    data["findings"] = findings[:most]
    data["findings_not_listed"] = max(0, len(findings) - most)
    data["checks"] = [{"id": check["id"], "status": check["status"], "examined": check["examined"],
                       **({"note": check["note"][language]} if check["note"] else {})} for check in data["checks"]]
    return data


# ---- tools ------------------------------------------------------------------------------------

def review_board(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    profile = _profile(board, arguments)
    only = arguments.get("only") or None
    try:
        review = engine.run(board, profile, only)
    except (profile_module.ProfileError, ValueError) as error:
        raise ToolError(str(error)) from error
    return _compact(review, profile.language, int(arguments.get("max_findings", 60)))


def review_open_board(arguments):
    from .kicad_live import LiveBoard, LiveError
    try:
        live = LiveBoard()
        board = live.read()
    except LiveError as error:
        raise ToolError(str(error)) from error
    profile = _profile(board, arguments)
    try:
        review = engine.run(board, profile, arguments.get("only") or None)
    except (profile_module.ProfileError, ValueError) as error:
        raise ToolError(str(error)) from error
    result = _compact(review, profile.language, int(arguments.get("max_findings", 60)))
    if arguments.get("add_markers"):
        result["markers_added"] = live.mark([finding for finding in review.active if finding.status == "fail"])
    return result


def select_in_kicad(arguments):
    from .kicad_live import LiveBoard, LiveError
    try:
        return {"selected": LiveBoard().select(arguments.get("items") or [])}
    except LiveError as error:
        raise ToolError(str(error)) from error


def board_metrics(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    return metrics.summary(board, _profile(board, arguments))


def manufacturer_fit(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    return {"layers": len(board.copper_layers), "manufacturers": engine.manufacturer_fit(board, _profile(board, arguments))}


def profile_template(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    return profile_module.template(board, classify.net_table(board, profile_module.Profile()))


def altium_rules(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    if board.editor != "altium":
        raise ToolError("This is a KiCad board; use kicad_rules.")
    profile = _profile(board, arguments)
    fab, _ = profile.fab_for(board)
    return {"manufacturer": fab["name"],
            "looser_than_the_manufacturer": {key: {"now": now, "set_to": value} for key, (now, value) in rules_export.altium_constraints(board, fab).items()},
            "rul": rules_export.altium_rules(board, profile),
            "how_to_use": "Save the text as <board>.RUL in the Windows-1252 encoding. In Altium: Design > Rules, right-click in the tree, Import Rules. "
                          "Rules of the project's own classes must stay before PiPCB_maker_* in priority."}


def kicad_rules(arguments):
    board = _board(arguments.get("path"), arguments.get("variant"))
    if board.editor != "kicad":
        raise ToolError("This is an Altium board; use altium_rules.")
    profile = _profile(board, arguments)
    fab, _ = profile.fab_for(board)
    return {"manufacturer": fab["name"],
            "board_setup_constraints": {key: {"now": now, "set_to": value} for key, (now, value) in rules_export.board_constraints(board, fab).items()},
            "kicad_dru": rules_export.custom_rules(board, profile),
            "how_to_use": "Raise the constraints in Board Setup > Constraints. Save the rules text as <board>.kicad_dru beside the board, "
                          "or paste it into Board Setup > Custom Rules. KiCad must have the project closed when files are replaced."}


def list_checks(arguments):
    language = arguments.get("language", "en")
    return [{"id": item["id"], "category": item["category"], "severity": item["severity"], "title": item["title"][language],
             "related_rules": item["rules"]} for item in knowledge.checks().values()]


def explain_check(arguments):
    identifier = str(arguments.get("id", "")).upper()
    definition = knowledge.checks().get(identifier)
    if definition is None:
        raise ToolError(f"Unknown check {identifier!r}. list_checks gives the known ones.")
    result = {key: definition[key] for key in ("id", "category", "severity", "title", "why", "fix")}
    result["limits"] = {key: knowledge.limit(key) for key in definition["limits"]}
    result["related_rules"] = []
    for code in definition["rules"]:
        record = knowledge.rule(code) or {"id": code}
        result["related_rules"].append({key: record[key] for key in ("id", "title", "body_plain", "compared_with_standard") if record.get(key)})
    return result


def search_knowledge(arguments):
    query = str(arguments.get("query", "")).strip()
    if not query:
        raise ToolError("Give a 'query', in English or Persian.")
    return {"results": knowledge.search(query, int(arguments.get("limit", 10)), arguments.get("kind")),
            "full_library": knowledge.library_path() is not None}


def get_rule(arguments):
    record = knowledge.rule(str(arguments.get("id", "")))
    if record is None:
        raise ToolError("Unknown rule, or the local library is not built (tools/build_database.py).")
    record.pop("body_plain", None)
    return record


def get_standard(arguments):
    identifier = str(arguments.get("id", ""))
    record = knowledge.clause(identifier) if "_" in identifier else knowledge.standard(identifier)
    if record is None:
        raise ToolError("Unknown standard or clause, or the local library is not built (tools/build_database.py).")
    return record


def calculate(arguments):
    try:
        return formulas.calculate(arguments.get("name"), arguments.get("inputs") or {})
    except (ValueError, TypeError) as error:
        raise ToolError(str(error)) from error


def list_calculators(arguments):
    return [{"name": name, "title": title, "unit": unit, "inputs": example} for name, (_, title, example, unit) in formulas.CALCULATORS.items()]


def list_manufacturers(arguments):
    return [{"key": key, "name": fab["name"], "kind": fab["kind"], "layers": fab["layers"], "source": fab["source"], "read_on": fab.get("read_on")}
            for key, fab in knowledge.fabs().items()]


def run_kicad_drc(arguments):
    board = _board(arguments.get("path"))
    if board.editor != "kicad":
        raise ToolError("KiCad's design rules check needs a KiCad board; import_board converts an Altium one.")
    try:
        return session.run_drc(board.path)
    except (FileNotFoundError, RuntimeError) as error:
        raise ToolError(str(error)) from error


def import_board(arguments):
    try:
        return {"written": str(session.import_board(arguments["source"], arguments["target"]))}
    except KeyError as error:
        raise ToolError("Give 'source' and 'target'.") from error
    except (FileNotFoundError, RuntimeError) as error:
        raise ToolError(str(error)) from error


_PATH = {"type": "string", "description": "Absolute path of a .kicad_pcb, .PcbDoc or .PrjPcb file"}
_VARIANT = {"type": "string", "description": "Variant of an Altium project: parts it does not fit are left out"}
_PROFILE = {"type": "object", "description": "Facts the board file lacks, same keys as pi-pcb.json: fab, temperature_rise_c, "
                                              "nets {name: {current, voltage, critical, mains}}, waivers. Replaces pi-pcb.json beside the board."}
_FAB = {"type": "string", "description": "Manufacturer key, see list_manufacturers"}
_LANGUAGE = {"type": "string", "enum": ["en", "fa"]}
_ONLY = {"type": "array", "items": {"type": "string"}, "description": "Check ids (PWR-01), groups (PWR) or categories (power) to run; all when absent"}
_READ = {"readOnlyHint": True, "openWorldHint": False}

TOOLS = {
    "review_board": (review_board, "Review a saved KiCad board or Altium project: fabrication limits, power, signals, EMC, assembly and routing.",
                     {"path": _PATH, "variant": _VARIANT, "profile": _PROFILE, "fab": _FAB, "language": _LANGUAGE, "only": _ONLY,
                      "max_findings": {"type": "integer", "minimum": 1, "maximum": 500}}, ["path"], _READ),
    "review_open_board": (review_open_board, "Review the board open in KiCad's PCB editor, unsaved changes included. Needs KiCad with its API on.",
                          {"profile": _PROFILE, "fab": _FAB, "language": _LANGUAGE, "only": _ONLY, "add_markers": {"type": "boolean", "description": "add DRC markers in KiCad"},
                           "max_findings": {"type": "integer", "minimum": 1, "maximum": 500}}, [], {"readOnlyHint": False, "destructiveHint": False}),
    "select_in_kicad": (select_in_kicad, "Select board items in the open KiCad editor by the 'items' of a finding.",
                        {"items": {"type": "array", "items": {"type": "string"}}}, ["items"], {"readOnlyHint": False, "destructiveHint": False}),
    "board_metrics": (board_metrics, "Routing figures: open connections, crossings, detours, buses, congestion.", {"path": _PATH}, ["path"], _READ),
    "manufacturer_fit": (manufacturer_fit, "Which listed manufacturers can make the board as drawn.", {"path": _PATH}, ["path"], _READ),
    "profile_template": (profile_template, "A profile to fill in for a board: its supply nets with the facts still missing.", {"path": _PATH}, ["path"], _READ),
    "kicad_rules": (kicad_rules, "Constraints and custom rules (.kicad_dru text) that make KiCad's own checker enforce the limits.",
                    {"path": _PATH, "profile": _PROFILE, "fab": _FAB}, ["path"], _READ),
    "altium_rules": (altium_rules, "Design rules for an Altium board as a .RUL file: the manufacturer's minimums, spacing by voltage, pair skew.",
                     {"path": _PATH, "profile": _PROFILE, "fab": _FAB}, ["path"], _READ),
    "run_kicad_drc": (run_kicad_drc, "Run KiCad's design rules check on a saved board and count the violations.", {"path": _PATH}, ["path"], _READ),
    "import_board": (import_board, "Convert a board of another program (Altium, EAGLE, PADS, CADSTAR, Fabmaster) into a KiCad board.",
                     {"source": {"type": "string"}, "target": {"type": "string", "description": "a new .kicad_pcb path"}}, ["source", "target"],
                     {"readOnlyHint": False, "destructiveHint": False}),
    "list_checks": (list_checks, "The checks of the review.", {"language": _LANGUAGE}, [], _READ),
    "explain_check": (explain_check, "One check in full: why, how to fix, its limits with their sources, related rules.", {"id": {"type": "string"}}, ["id"], _READ),
    "search_knowledge": (search_knowledge, "Search checks, design rules, failure cases and standards, in English or Persian.",
                         {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                          "kind": {"type": "string", "enum": ["check", "rule", "guide", "failure_case", "standard", "clause", "metric", "source"]}}, ["query"], _READ),
    "get_rule": (get_rule, "A design rule of the local library (e.g. S04) with its sources, standards and failure cases.", {"id": {"type": "string"}}, ["id"], _READ),
    "get_standard": (get_standard, "Edition, status and replacement of a standard (e.g. IPC-2221), or the text of a numbered clause of a free one (e.g. ECSS-Q-ST-70-12_1200041).",
                     {"id": {"type": "string"}}, ["id"], _READ),
    "calculate": (calculate, "Run a calculator: track_width, track_current, via_current, spacing, creepage, track_impedance, pair_impedance, ...",
                  {"name": {"type": "string"}, "inputs": {"type": "object"}}, ["name"], _READ),
    "list_calculators": (list_calculators, "The calculators with their inputs and units.", {}, [], _READ),
    "list_manufacturers": (list_manufacturers, "Manufacturer profiles and where their numbers come from.", {}, [], _READ),
}


def tool_list():
    return [{"name": name, "title": name.replace("_", " ").capitalize(), "description": description,
             "inputSchema": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
             "annotations": annotations}
            for name, (_, description, properties, required, annotations) in TOOLS.items()]


def call_tool(name, arguments):
    if name not in TOOLS:
        raise KeyError(name)
    try:
        result = TOOLS[name][0](arguments or {})
        text = json.dumps(result, ensure_ascii=False)
        structured = result if isinstance(result, dict) else {"items": result}
        return {"content": [{"type": "text", "text": text}], "structuredContent": structured, "isError": False}
    except ToolError as error:
        return {"content": [{"type": "text", "text": str(error)}], "isError": True}


# ---- protocol ---------------------------------------------------------------------------------

def _error(identifier, code, message, data=None):
    body = {"code": code, "message": message}
    if data is not None:
        body["data"] = data
    return {"jsonrpc": "2.0", "id": identifier, "error": body}


def _result(identifier, result, modern):
    if modern:
        result = {"resultType": "complete", **result}
    return {"jsonrpc": "2.0", "id": identifier, "result": result}


def handle(message):
    """One JSON-RPC message in, the reply out (None for notifications)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request")
    identifier, method, params = message.get("id"), message["method"], message.get("params") or {}
    if identifier is None:
        return None                                 # notifications: initialized, cancelled
    meta = params.get("_meta") or {}
    requested = meta.get(VERSION_KEY)
    modern = requested is not None
    if modern and requested not in MODERN + LEGACY:
        return _error(identifier, -32022, "Unsupported protocol version", {"supported": MODERN + LEGACY, "requested": requested})
    info = {"name": "pi-pcb", "version": __version__}
    capabilities = {"tools": {"listChanged": False}}
    try:
        if method == "server/discover":
            return _result(identifier, {"supportedVersions": MODERN + LEGACY, "capabilities": capabilities,
                                        "_meta": {"io.modelcontextprotocol/serverInfo": info}, "instructions": INSTRUCTIONS}, True)
        if method == "initialize":
            wanted = params.get("protocolVersion")
            version = wanted if wanted in LEGACY else LEGACY[0]
            return _result(identifier, {"protocolVersion": version, "capabilities": capabilities, "serverInfo": info,
                                        "instructions": INSTRUCTIONS}, False)
        if method == "ping":
            return _result(identifier, {}, modern)
        if method == "tools/list":
            return _result(identifier, {"tools": tool_list()}, modern)
        if method == "tools/call":
            try:
                return _result(identifier, call_tool(params.get("name"), params.get("arguments") or {}), modern)
            except KeyError:
                return _error(identifier, -32602, f"Unknown tool: {params.get('name')}")
        return _error(identifier, -32601, f"Method not found: {method}")
    except Exception as error:                      # an unexpected failure stays a JSON-RPC error; the server keeps running
        traceback.print_exc(file=sys.stderr)
        return _error(identifier, -32603, f"Internal error: {type(error).__name__}: {error}")


def main():
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    print(f"pi-pcb MCP server {__version__} ready", file=sys.stderr, flush=True)
    for raw in stdin:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            reply = _error(None, -32700, "Parse error")
        else:
            reply = [item for item in (handle(entry) for entry in message) if item] if isinstance(message, list) else handle(message)
        if reply:
            stdout.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
            stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
