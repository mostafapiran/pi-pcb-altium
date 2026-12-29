"""The pi-pcb command.

    pi-pcb review board.kicad_pcb --html report.html --lang fa
    pi-pcb review project.PrjPcb                                          (an Altium project; a .PcbDoc works as well)
    pi-pcb review board.kicad_pcb --fab jlcpcb-2layer --fail-on error     (exit code 1 when something is found)
    pi-pcb profile board.kicad_pcb                                        (a pi-pcb.json to fill in)
    pi-pcb metrics board.kicad_pcb
    pi-pcb rules board.kicad_pcb                                          (rules for KiCad, or a .RUL file for Altium)
    pi-pcb import board.brd converted.kicad_pcb                           (EAGLE, PADS, Altium, ... through KiCad)
    pi-pcb search "return path"                                           (knowledge, English or Persian)
    pi-pcb calc track_width --set current_a=3
    pi-pcb fabs
    pi-pcb serve board.kicad_pcb                                          (the page with "Review again")
    pi-pcb mcp                                                            (server for agents, stdio)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, classify, engine, formulas, kicad_file, knowledge, metrics, report, rules_export, session
from . import profile as profile_module

_EXIT = {"none": (), "safety": ("safety",), "error": ("safety", "error"), "warning": ("safety", "error", "warning")}


def _print(text):
    try:
        print(text)
    except UnicodeEncodeError:                  # an old Windows console without UTF-8
        sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))


def _profile(args, board):
    profile = session.load_profile(board, getattr(args, "profile", None))
    if getattr(args, "fab", None):
        profile.fab = args.fab
    if getattr(args, "lang", None):
        profile.language = args.lang
    return profile


def _review(args):
    board = session.load_board(args.board, args.variant)
    profile = _profile(args, board)
    only = [name.strip() for name in args.only.split(",")] if args.only else None
    review = engine.run(board, profile, only)
    written = session.write_outputs(review, args.html, args.json, args.markdown, profile.language, args.altium)
    if not args.quiet:
        _print(report.to_markdown(review, profile.language))
        if args.drc and board.editor == "kicad":
            _print("KiCad DRC: " + json.dumps(session.run_drc(args.board), ensure_ascii=False))
    for path in written:
        print(f"wrote {path}", file=sys.stderr)
    counts = review.counts()
    return 1 if any(counts[key] for key in _EXIT[args.fail_on]) else 0


def _metrics(args):
    board = session.load_board(args.board, args.variant)
    _print(json.dumps(metrics.summary(board, _profile(args, board)), ensure_ascii=False, indent=1))
    return 0


def _profile_template(args):
    board = session.load_board(args.board, args.variant)
    template = profile_module.template(board, classify.net_table(board, profile_module.Profile()))
    text = json.dumps(template, indent=2, ensure_ascii=False)
    if args.output:
        path = Path(args.output)
        if path.exists() and not args.force:
            raise SystemExit(f"{path} exists; use --force to replace it")
        path.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {path}")
    else:
        _print(text)
    return 0


def _rules(args):
    board = session.load_board(args.board, args.variant)
    profile = _profile(args, board)
    fab, _ = profile.fab_for(board)
    folder = Path(args.output or f"{board.editor}-rules")
    folder.mkdir(parents=True, exist_ok=True)
    if board.editor == "altium":
        for name, (now, value) in rules_export.altium_constraints(board, fab).items():
            _print(f"Design > Rules: {name} {'not set' if now is None else engine.number(now)} -> {engine.number(value)} mm ({fab['name']})")
        path = folder / f"{board.name}.RUL"
        path.write_bytes(rules_export.altium_rules(board, profile).encode("cp1252", errors="replace"))
        print(f"wrote {path}")
        _print("In Altium: Design > Rules, right-click in the tree, Import Rules. Then check the priorities: rules of your own classes come before PiPCB_maker_*.")
        return 0
    rules = rules_export.custom_rules(board, profile)
    constraints = rules_export.board_constraints(board, fab)
    written = []
    if rules:
        path = folder / f"{board.name}.kicad_dru"
        path.write_text(rules, encoding="utf-8")
        written.append(path)
    project = Path(args.board).with_suffix(".kicad_pro")
    if constraints and project.exists():
        path = folder / f"{board.name}.kicad_pro"
        path.write_text(rules_export.patched_project(project.read_text(encoding="utf-8"), constraints), encoding="utf-8")
        written.append(path)
    for key, (now, value) in constraints.items():
        _print(f"Board Setup > Constraints: {key} {now} -> {value} mm ({fab['name']})")
    for path in written:
        print(f"wrote {path}")
    if written:
        _print("Copy them over the project's files while KiCad has the project closed, after a backup.")
    return 0


def _calc(args):
    inputs = {}
    for pair in args.set or ():
        key, _, value = pair.partition("=")
        try:
            inputs[key] = json.loads(value)
        except json.JSONDecodeError:
            inputs[key] = value
    if args.name is None:
        for name, (_, title, example, unit) in formulas.CALCULATORS.items():
            _print(f"{name:22s} {title} [{unit}]  inputs: {json.dumps(example)}")
        return 0
    _print(json.dumps(formulas.calculate(args.name, inputs), ensure_ascii=False, indent=1))
    return 0


def _search(args):
    for entry in knowledge.search(args.query, args.limit):
        title = entry["title"]["en"] if isinstance(entry["title"], dict) else entry["title"]
        _print(f"[{entry['kind']}] {entry['id']}: {title}\n    {entry['summary']}")
    if knowledge.library_path() is None:
        print("(only the built-in knowledge was searched; build the local library with tools/build_database.py for the full set)", file=sys.stderr)
    return 0


def _fabs(args):
    for key, fab in knowledge.fabs().items():
        _print(f"{key:24s} {fab['name']} ({fab['kind']}) {fab['source']}")
    return 0


def _import(args):
    path = session.import_board(args.source, args.target)
    print(f"wrote {path}")
    return 0


def _serve(args):
    from .server import serve_file
    profile = _profile(args, session.load_board(args.board, args.variant))
    return serve_file(args.board, profile, open_browser=not args.no_browser, variant=args.variant)


def _mcp(args):
    from .mcp_server import main as serve
    return serve()


def build_parser():
    parser = argparse.ArgumentParser(prog="pi-pcb", description="Review and improve printed circuit boards.", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"pi-pcb {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    def board_command(name, function, help_text):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("board", help="a .kicad_pcb, .PcbDoc or .PrjPcb file")
        command.add_argument("--variant", help="variant of an Altium project whose parts are placed")
        command.add_argument("--profile", help="profile to use instead of pi-pcb.json beside the board")
        command.add_argument("--fab", help="manufacturer profile, see pi-pcb fabs")
        command.add_argument("--lang", choices=("en", "fa"), help="language of the report")
        command.set_defaults(run=function)
        return command

    review = board_command("review", _review, "review a board")
    review.add_argument("--html", help="write the interactive page")
    review.add_argument("--json", help="write the review as JSON for other programs")
    review.add_argument("--markdown", help="write the report as Markdown")
    review.add_argument("--altium", metavar="FILE", help="write the findings for the script that fills Altium's Messages panel")
    review.add_argument("--only", help="check ids, groups or categories, comma separated: PWR-01, PWR, power")
    review.add_argument("--fail-on", choices=tuple(_EXIT), default="none", help="exit with 1 when findings of this severity or worse remain")
    review.add_argument("--drc", action="store_true", help="also run KiCad's design rules check")
    review.add_argument("--quiet", action="store_true", help="print no report")
    board_command("metrics", _metrics, "routing figures as JSON")
    template = board_command("profile", _profile_template, "print a profile to fill in")
    template.add_argument("--output", help="write it to a file, usually pi-pcb.json beside the board")
    template.add_argument("--force", action="store_true")
    rules = board_command("rules", _rules, "write the limits as design rules for KiCad or Altium")
    rules.add_argument("--output", help="folder for the files (default kicad-rules or altium-rules)")
    serve = board_command("serve", _serve, "open the page in the browser")
    serve.add_argument("--no-browser", action="store_true")
    calc = commands.add_parser("calc", help="calculators")
    calc.add_argument("name", nargs="?")
    calc.add_argument("--set", action="append", metavar="NAME=VALUE")
    calc.set_defaults(run=_calc)
    search = commands.add_parser("search", help="search checks, rules and standards")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.set_defaults(run=_search)
    fabs = commands.add_parser("fabs", help="list manufacturer profiles")
    fabs.set_defaults(run=_fabs)
    importer = commands.add_parser("import", help="convert another program's board with KiCad")
    importer.add_argument("source")
    importer.add_argument("target")
    importer.set_defaults(run=_import)
    mcp = commands.add_parser("mcp", help="run the MCP server on stdio")
    mcp.set_defaults(run=_mcp)
    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except (kicad_file.BoardReadError, profile_module.ProfileError, ValueError, OSError, RuntimeError) as error:
        print(f"pi-pcb: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
