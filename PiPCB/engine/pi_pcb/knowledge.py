"""The published knowledge of the assistant: checks, limits with their sources, manufacturers.

These files ship with the plugin. The large local library built from the two source repositories
(see database/README.md) is optional; when it is present, search() also looks there.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
LIBRARY_NAME = "pcb_knowledge.sqlite"


@lru_cache(maxsize=None)
def _read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def checks(editor="kicad"):
    """{check id: definition}, in the words of the program the board was drawn in."""
    return {item["id"]: _worded(item, editor) for item in _read("checks.json")["checks"]}


def _worded(item, editor):
    other = item.get(editor)
    if not other:
        return item
    return {**item, **other, "messages": {**item["messages"], **other.get("messages", {})}}


def check_document(editor="kicad"):
    document = _read("checks.json")
    return {**document, "checks": [{key: value for key, value in item.items() if key != "altium"} for item in checks(editor).values()]}


def categories():
    return _read("checks.json")["categories"]


def note(key, language="en", **values):
    entry = _read("checks.json")["notes"].get(key)
    return entry[language].format(**values) if entry else key


def limits():
    return _read("limits.json")["limits"]


def limit(key):
    return limits()[key]


def fabs():
    """{key: manufacturer profile}; entries of a user file named in PI_PCB_FABS are added on top."""
    table = dict(_read("fabs.json")["fabs"])
    extra = os.environ.get("PI_PCB_FABS")
    if extra and Path(extra).exists():
        table.update(json.loads(Path(extra).read_text(encoding="utf-8-sig")).get("fabs", {}))
    return table


def fab_copper(fab, thickness_mm):
    """(track, space, known) in mm for a copper thickness; the thickest listed row when it is beyond the table."""
    micrometres = thickness_mm * 1000
    for row in fab["copper"]:
        if micrometres <= row["up_to_um"]:
            return row["track"], row["space"], True
    last = fab["copper"][-1]
    return last["track"], last["space"], False


# ---- the local library ------------------------------------------------------------------------

def library_path():
    """The full library built on this computer, or None. PI_PCB_LIBRARY overrides the search."""
    named = os.environ.get("PI_PCB_LIBRARY")
    if named:
        return Path(named) if Path(named).exists() else None
    for folder in (Path.cwd(), *Path(__file__).resolve().parents):
        candidate = folder / "database" / LIBRARY_NAME
        if candidate.exists():
            return candidate
    return None


def _connect():
    path = library_path()
    if path is None:
        return None
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


_STOP = set("a an and are at by do does for from how in into is it its my of on or that the this to under what when where which with".split()
            + "از است اگر این آن با برای بر به تا چه در را رو روی زیر که کنم کنیم می و هم یا یک چطور چگونه".split())
_WEIGHT = {"check": 1.4, "rule": 1.2, "guide": 1.1, "failure_case": 0.9, "clause": 0.9, "metric": 1.1, "standard": 1.0, "source": 0.5}


def normal(text):
    """Arabic letter forms typed for Persian ones, and half spaces, made equal."""
    return text.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9").replace("\u200c", " ")


def _terms(query):
    """[(word, match its beginning only)]. Persian plurals are cut to the stem and matched by their beginning."""
    terms = []
    for word in re.findall(r"[\w\-+.]{2,}", normal(query).lower(), re.UNICODE):
        word = word.strip(".-+")
        if len(word) < 2 or word in _STOP:
            continue
        if re.search(r"[\u0600-\u06ff]", word):
            stem = re.sub(r"(?:هایی|های|ها)$", "", word)
            word = stem if len(stem) >= 2 else word
            terms.append((word, len(word) >= 3))
        else:
            terms.append((word, False))
    return terms


def _check_entry(item):
    return {"kind": "check", "id": item["id"], "title": item["title"], "summary": item["why"]["en"], "related_rules": item["rules"]}


def _search_checks(terms):
    """[(score, entry)] from the published checks alone."""
    found = []
    for item in checks().values():
        text = normal(json.dumps(item, ensure_ascii=False)).lower()
        title = normal(item["title"]["en"] + " " + item["title"]["fa"]).lower()
        hits = sum(word in text for word, _ in terms) + 2 * sum(word in title for word, _ in terms)
        if hits:
            found.append((1.5 * hits + (5 if all(word in text for word, _ in terms) else 0), _check_entry(item)))
    return found


def _search_library(connection, terms, query, kind, limit):
    """[(score, entry)] from the full-text index; entries with every word come before entries with some."""
    words = ['"' + word.replace('"', "") + '"' + ("*" if beginning else "") for word, beginning in terms]
    phrase = '"' + " ".join(re.findall(r"\w+", normal(query).lower())) + '"'
    sql = ("SELECT kind, ref, title, snippet(library_search, 3, '', '', ' ... ', 28) AS part, bm25(library_search, 0, 0, 6.0, 1.0) AS rank "
           "FROM library_search WHERE library_search MATCH ?" + (" AND kind = ?" if kind else "") + " ORDER BY rank LIMIT ?")
    best = {}
    for row in connection.execute("SELECT kind, ref, title, substr(body, 1, 240) AS part FROM library_search WHERE ref = ? COLLATE NOCASE", (query.strip(),)):
        if kind in (None, row["kind"]):
            best[(row["kind"], str(row["ref"]))] = (300, {"kind": row["kind"], "id": str(row["ref"]), "title": row["title"], "summary": row["part"]})
    for expression, bonus in ((phrase, 12), (" AND ".join(words), 6), (" OR ".join(words), 0)):
        try:
            rows = connection.execute(sql, [expression] + ([kind] if kind else []) + [limit * 4]).fetchall()
        except sqlite3.OperationalError:
            continue
        for row in rows:
            key = (row["kind"], str(row["ref"]))
            score = (bonus - float(row["rank"])) * _WEIGHT.get(row["kind"], 1.0)
            if key not in best or score > best[key][0]:
                best[key] = (score, {"kind": row["kind"], "id": str(row["ref"]), "title": row["title"], "summary": row["part"]})
    table = checks()
    return [(score, _check_entry(table[entry["id"]]) if entry["kind"] == "check" and entry["id"] in table else entry) for score, entry in best.values()]


def search(query, limit=10, kind=None):
    """Find checks, rules, tasks, failure cases, standards and clauses. Works in English and Persian; an identifier finds its own entry."""
    terms = _terms(query)
    if not terms:
        return []
    connection = _connect()
    if connection is None:
        found = _search_checks(terms) if kind in (None, "check") else []
    else:
        try:
            found = _search_library(connection, terms, query, kind, limit)
        finally:
            connection.close()
        named = standard(query) if kind in (None, "standard") and re.search(r"\d", query) and len(query.split()) <= 4 else None
        if named:
            found.append((200, {"kind": "standard", "id": named["code"], "title": named["title"],
                                "summary": f"{named['publisher']}, edition {named['edition'] or 'not looked up'}, {named['published']}: {named['status']}"
                                           + (f"; replaced by {named['replaced_by']}" if named["replaced_by"] else "")}))
    wanted = query.strip().lower()
    unique = {}
    for score, entry in sorted(found, key=lambda pair: -pair[0]):
        unique.setdefault((entry["kind"], entry["id"]), (score + (300 if entry["id"].lower() == wanted else 0), entry))
    return [entry for _, entry in sorted(unique.values(), key=lambda pair: -pair[0])[:limit]]


def _all(connection, sql, *values):
    return [dict(row) for row in connection.execute(sql, values)]


def rule(identifier):
    """One rule of the local library with its task, sources, standards and failure cases; None when unknown."""
    connection = _connect()
    if connection is None:
        return None
    try:
        row = connection.execute("SELECT * FROM v_rule WHERE id = ?", (identifier.strip().upper(),)).fetchone()
        if row is None:
            return None
        result = dict(row)
        name = result["id"]
        result["sources"] = _all(connection, "SELECT s.publisher, s.title, s.url, r.locator FROM rule_source r JOIN source s ON s.id = r.source_id WHERE r.rule_id = ?", name)
        result["standards"] = _all(connection, "SELECT s.code, s.title, s.edition, s.published, s.status, s.replaced_by, r.basis, r.cited_edition, r.edition_state "
                                               "FROM v_rule_standard r JOIN standard s ON s.code = r.standard_code WHERE r.rule_id = ? ORDER BY r.basis = 'applies to the task', s.code", name)
        result["compared_with_standard"] = _all(connection, "SELECT standard_code, edition, clause, collection_says, standard_says, result, access, note_en AS note, url "
                                                            "FROM alignment WHERE subject = ?", name)
        result["failure_cases"] = _all(connection, "SELECT id, risk, reason, challenge, acceptance FROM failure_case WHERE rule_id = ?", name)
        result["values"] = _all(connection, "SELECT quantity, bound, low, high, base_unit, value_text, status, reference FROM rule_value WHERE rule_id = ? ORDER BY position", name)
        result["checks"] = [item["check_id"] for item in _all(connection, "SELECT check_id FROM check_rule WHERE rule_id = ?", name)]
        return result
    finally:
        connection.close()


def clause(identifier):
    """A numbered requirement of a free standard, for example ECSS-Q-ST-70-12_1200041; None when unknown."""
    connection = _connect()
    if connection is None:
        return None
    try:
        found = _all(connection, "SELECT c.*, s.edition, s.url FROM standard_clause c JOIN standard s ON s.code = c.standard_code WHERE c.id = ?", identifier.strip())
        return found[0] if found else None
    finally:
        connection.close()


def standard(code):
    """Edition, status and use of a standard in the local library, for example 'IPC-2221' or 'IPC-2221B'; None when unknown."""
    connection = _connect()
    if connection is None:
        return None
    wanted = re.sub(r"\s+", " ", code.strip()).upper()
    try:
        rows = _all(connection, "SELECT * FROM standard")
        found = next((row for row in rows if row["code"].upper() == wanted), None) or \
            next((row for row in sorted(rows, key=lambda row: -len(row["code"])) if wanted.startswith(row["code"].upper())), None)
        if found is None:
            return None
        found["rules"] = [row["rule_id"] for row in _all(connection, "SELECT DISTINCT rule_id FROM rule_standard WHERE standard_code = ? ORDER BY rule_id", found["code"])]
        found["guides"] = _all(connection, "SELECT DISTINCT g.id, g.title FROM guide_standard s JOIN guide g ON g.id = s.guide_id WHERE s.standard_code = ? ORDER BY g.id", found["code"])
        return found
    finally:
        connection.close()
