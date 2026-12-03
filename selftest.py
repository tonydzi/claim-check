#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selftest.py -- every check here is proven by breaking it first.

Each case builds a tiny repository in a temp dir, runs the gate, and asserts on
the exit code and the report. A check that cannot fail is not a check, so for
every "it passes" case there is a mutant that makes it fail.

Run:  python3 selftest.py          (no dependencies, no network)
"""
import io
import json
import os
import shutil
import sys
import tempfile
import contextlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# A runner has no PyYAML, this laptop does -- so the whole suite runs twice, and
# the second pass forces the built-in parser. CI found two divergences that the
# single local pass could not see; this is how they stay found.
NO_YAML = os.environ.get("CLAIM_CHECK_SELFTEST_NO_YAML") == "1"
if NO_YAML:
    sys.modules["yaml"] = None            # makes `import yaml` raise ImportError

import claim_check as cc  # noqa: E402

print("config parser under test: %s" % ("built-in (PyYAML blocked)" if NO_YAML
                                        else "PyYAML if installed"))

PASSED, FAILED = [], []


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    print("  %-6s %s%s" % ("ok" if condition else "FAIL", name,
                           "" if condition else "  <- " + str(detail)))


@contextlib.contextmanager
def repo(files):
    root = tempfile.mkdtemp(prefix="claim-check-selftest-")
    try:
        for rel, body in files.items():
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(body)
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def run(root, config="claims.yml", **kw):
    """Run the gate quietly; return (exit_code, stdout, report_dict)."""
    buf = io.StringIO()
    kw.setdefault("annotations", False)
    kw.setdefault("report_path", "report.json")
    with contextlib.redirect_stdout(buf):
        code = cc.run(config, root=root, **kw)
    report_path = os.path.join(root, "report.json")
    report = {}
    if os.path.isfile(report_path):
        with open(report_path, encoding="utf-8") as fh:
            report = json.load(fh)
    return code, buf.getvalue(), report


def status_of(report, cid):
    for row in report.get("claims", []):
        if row["id"] == cid:
            return row["status"]
    return "<absent>"


BASE_METRICS = json.dumps({"a": {"b": 12345}, "rate": 0.6197,
                           "rows": [{"n": 7}], "name": "nightly"})
BASE_CONFIG = """
defaults:
  doc: DOC.md
  json: metrics.json
claims:
  - id: total
    path: a.b
    format: comma
  - id: rate
    path: rate
    format: percent:1
    pattern: "rate is {value}% today"
"""
BASE_DOC = "Total: <!--claim:total-->12,345<!--/claim-->\n\nThe rate is 62.0% today.\n"


def base_files(doc=BASE_DOC, config=BASE_CONFIG, metrics=BASE_METRICS):
    return {"DOC.md": doc, "claims.yml": config, "metrics.json": metrics}


# --------------------------------------------------------------------------- #
print("\n1. the happy path, and the mutants that must break it")

with repo(base_files()) as root:
    code, out, report = run(root)
    check("clean repo exits 0", code == 0, out)
    check("both claims reported ok", report["ok"] == 2 and report["drift"] == 0, report)
    check("verdict line is last", out.strip().splitlines()[-1].startswith("CLAIM-CHECK:"), out)

with repo(base_files(doc=BASE_DOC.replace("12,345", "12,000"))) as root:
    code, out, report = run(root)
    check("MUTANT stale marker -> exit 1", code == 1, out)
    check("MUTANT stale marker -> DRIFT row", status_of(report, "total") == cc.DRIFT, report)
    check("MUTANT stale marker names both sides", "12,000" in out and "12,345" in out, out)

with repo(base_files(doc=BASE_DOC.replace("62.0%", "61.0%"))) as root:
    code, out, report = run(root)
    check("MUTANT stale sentence -> exit 1", code == 1, out)
    check("MUTANT stale sentence -> DRIFT row", status_of(report, "rate") == cc.DRIFT, report)

with repo(base_files(doc="nothing here\n")) as root:
    code, out, report = run(root)
    check("MUTANT deleted claim -> exit 1", code == 1, out)
    check("MUTANT deleted claim -> MISSING", status_of(report, "total") == cc.MISSING, report)

with repo(base_files(metrics=json.dumps({"a": {"b": 99999}, "rate": 0.6197,
                                         "rows": [{"n": 7}]}))) as root:
    code, out, report = run(root)
    check("MUTANT source moved on -> exit 1", code == 1, out)


print("\n2. a broken checker must not look like a clean result")

with repo({"DOC.md": BASE_DOC, "claims.yml": BASE_CONFIG}) as root:
    code, out, report = run(root)
    check("missing source file -> exit 2", code == 2, out)
    check("missing source file -> ERROR row", status_of(report, "total") == cc.ERROR, report)
    check("missing source file is named", "metrics.json" in out, out)

with repo(base_files(config=BASE_CONFIG.replace("path: a.b", "path: a.nope"))) as root:
    code, out, report = run(root)
    check("bad json path -> exit 2", code == 2, out)
    check("bad json path names the key", "nope" in out, out)

with repo(base_files(metrics="{not json")) as root:
    code, out, report = run(root)
    check("unparsable source -> exit 2", code == 2, out)

with repo({"DOC.md": BASE_DOC}) as root:
    code, out, report = run(root)
    check("no config file -> exit 2", code == 2, out)

with repo(base_files(config="defaults:\n  doc: DOC.md\n")) as root:
    code, out, report = run(root)
    check("config without claims: -> exit 2", code == 2, out)

with repo(base_files(config=BASE_CONFIG.replace("json: metrics.json",
                                                "json: metrics.json\n  value: 1"))) as root:
    code, out, report = run(root)
    check("two sources on one claim -> exit 2", code == 2, out)

with repo(base_files(doc=BASE_DOC.replace("12,345", "12,000"))) as root:
    code, out, report = run(root, fail_on_drift=False)
    check("--no-fail-on-drift turns DRIFT into exit 0", code == 0, out)
    check("--no-fail-on-drift still reports the drift", report["drift"] == 1, report)

with repo({"DOC.md": BASE_DOC, "claims.yml": BASE_CONFIG}) as root:
    code, out, report = run(root, fail_on_drift=False)
    check("--no-fail-on-drift cannot hide an ERROR", code == 2, out)

# A null metric under a Python format spec, or a non-numeric tolerance:, must
# name the faulty claim as ERROR and leave its neighbours reported — never a
# traceback that aborts the whole run (issue #5).
NULL_FORMAT_CONFIG = """
claims:
  - id: b
    doc: DOC.md
    json: metrics.json
    path: b
  - id: a
    doc: DOC.md
    json: metrics.json
    path: a
    format: "{:.2f}"
"""
with repo({"DOC.md": "<!--claim:b-->5<!--/claim--> <!--claim:a-->1.00<!--/claim-->",
           "claims.yml": NULL_FORMAT_CONFIG,
           "metrics.json": json.dumps({"a": None, "b": 5})}) as root:
    code, out, report = run(root)
    check("null + format spec -> ERROR row not traceback",
          code == 2
          and status_of(report, "b") == cc.OK
          and status_of(report, "a") == cc.ERROR
          and "Traceback" not in out
          and "format" in "".join(
              r.get("note", "") for r in report.get("claims", []) if r["id"] == "a"),
          out)

BAD_TOL_CONFIG = """
claims:
  - id: b
    doc: DOC.md
    json: metrics.json
    path: b
  - id: b2
    doc: DOC.md
    json: metrics.json
    path: b
    tolerance: about 1
"""
with repo({"DOC.md": "<!--claim:b-->5<!--/claim--> <!--claim:b2-->5<!--/claim-->",
           "claims.yml": BAD_TOL_CONFIG,
           "metrics.json": json.dumps({"a": None, "b": 5})}) as root:
    code, out, report = run(root)
    check("non-numeric tolerance -> ERROR row not traceback",
          code == 2
          and status_of(report, "b") == cc.OK
          and status_of(report, "b2") == cc.ERROR
          and "Traceback" not in out
          and "tolerance" in "".join(
              r.get("note", "") for r in report.get("claims", []) if r["id"] == "b2"),
          out)


print("\n3. commands are off until you say otherwise")

CMD_CONFIG = """
claims:
  - id: total
    doc: DOC.md
    cmd: "echo 12345"
    format: comma
"""
with repo(base_files(config=CMD_CONFIG)) as root:
    code, out, report = run(root)
    check("cmd: refused by default -> exit 2", code == 2, out)
    check("refusal explains the fork risk", "fork" in out, out)
    code, out, report = run(root, allow_commands=True)
    check("cmd: works when allowed", code == 0, out)

with repo(base_files(config=CMD_CONFIG.replace('echo 12345', 'exit 3'))) as root:
    code, out, report = run(root, allow_commands=True)
    check("MUTANT failing command -> exit 2", code == 2, out)

# Portable JSON printer: `echo '{...}'` keeps the single quotes under cmd.exe.
_PY = sys.executable.replace('\\', '/') if ' ' not in sys.executable else 'python'
JSON_CMD = """
claims:
  - id: total
    doc: DOC.md
    cmd: "%s -c \\"print(str(dict(a=dict(b=12345))).replace(chr(39),chr(34)))\\""
    path: a.b
    format: comma
""" % _PY
with repo(base_files(config=JSON_CMD)) as root:
    code, out, report = run(root, allow_commands=True)
    check("cmd: + path: parses JSON stdout", code == 0, out)


print("\n4. sources other than JSON")

TEXT_CONFIG = """
claims:
  - id: total
    doc: DOC.md
    text: build.log
    regex: "processed (\\\\d+) rows"
    format: comma
"""
with repo({"DOC.md": BASE_DOC, "claims.yml": TEXT_CONFIG,
           "build.log": "... processed 12345 rows ...\n"}) as root:
    code, out, report = run(root)
    check("text: + regex: reads a log", code == 0, out)

with repo({"DOC.md": BASE_DOC, "claims.yml": TEXT_CONFIG,
           "build.log": "nothing matched here\n"}) as root:
    code, out, report = run(root)
    check("MUTANT regex matches nothing -> exit 2", code == 2, out)

VALUE_CONFIG = """
claims:
  - id: total
    doc: DOC.md
    value: "12,345"
"""
with repo(base_files(config=VALUE_CONFIG)) as root:
    code, out, report = run(root)
    check("value: pins a constant", code == 0, out)


print("\n5. formatting is forgiven, arithmetic is not")

check("1234 == '1,234'", cc.matches("1,234", "1234", None))
check("0 is not 0.4", not cc.matches("0", "0.4", None))
check("tolerance 0.5 absorbs 0.4", cc.matches("12.0", "12.4", 0.5))
check("tolerance 0.5 rejects 0.6", not cc.matches("12.0", "12.6", 0.5))
check("tolerance 2% absorbs 1%", cc.matches("100", "101", "2%"))
check("tolerance 2% rejects 3%", not cc.matches("100", "103", "2%"))
check("text compares as text", cc.matches("nightly", "nightly", None))
check("different text is drift", not cc.matches("nightly", "weekly", None))
check("comma format", cc.render(1234567, "comma") == "1,234,567", cc.render(1234567, "comma"))
check("round format", cc.render(3.14159, "round:2") == "3.14")
check("percent format", cc.render(0.6197, "percent:1") == "62.0")
check("python spec format", cc.render(3.14159, "{:.3f}") == "3.142")
check("raw int stays int", cc.render(7, None) == "7")
check("whole float loses the .0", cc.render(7.0, None) == "7")
try:
    cc.render("nightly", "comma")
    check("MUTANT comma on text raises", False, "no exception")
except cc.ConfigError:
    check("MUTANT comma on text raises", True)


print("\n6. --fix rewrites the doc and nothing else")

drifted = BASE_DOC.replace("12,345", "12,000").replace("62.0%", "61.0%")
with repo(base_files(doc=drifted)) as root:
    code, out, report = run(root, fix=True)
    check("--fix exits 0", code == 0, out)
    with open(os.path.join(root, "DOC.md"), encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix restores the marker value", "<!--claim:total-->12,345<!--/claim-->" in fixed, fixed)
    check("--fix restores the sentence value", "rate is 62.0% today" in fixed, fixed)
    check("--fix keeps the prose intact", fixed == BASE_DOC, fixed)
    code, out, report = run(root)
    check("--fix leaves the repo green", code == 0, out)

# Issue #3: {value} used to swallow a number standing right before the claimed one.
NEIGHBOUR_CONFIG = """
claims:
  - id: checks
    doc: README.md
    value: 108
    pattern: "{value} checks"
  - id: tests
    doc: README.md
    value: 44
    pattern: "{value} tests"
  - id: rows
    doc: README.md
    value: 1284
    pattern: "{value} rows"
"""
NEIGHBOUR_DOC = ("Released in 2026, 108 checks pass.\n"
                 "Python 3.12, 44 tests run.\n"
                 "Seen 7 1,284 rows.\n")
with repo({"README.md": NEIGHBOUR_DOC, "c.yml": NEIGHBOUR_CONFIG}) as root:
    code, out, report = run(root, config="c.yml")
    check("a number before ', ' is not part of the value",
          status_of(report, "checks") == cc.OK, out)
    check("a version number before ', ' is not part of the value",
          status_of(report, "tests") == cc.OK, out)
    check("a number before a space is not part of the value",
          status_of(report, "rows") == cc.OK, out)
    check("neighbouring numbers: exit 0", code == 0, out)

with repo({"README.md": "Released in 2026, 100 checks pass.\nSeen 1 284 rows and 1_284 rows.\n",
           "c.yml": NEIGHBOUR_CONFIG.split("  - id: tests")[0]}) as root:
    code, out, report = run(root, config="c.yml", fix=True)
    with open(os.path.join(root, "README.md"), encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix leaves the neighbouring number alone",
          fixed.startswith("Released in 2026, 108 checks pass.\n"), fixed)

with repo({"README.md": "Total 1,284 rows, 1 284 rows, 1_284 rows, 1,284.50 rows.\n",
           "c.yml": NEIGHBOUR_CONFIG.split("  - id: checks")[0] +
                    "  - id: rows\n    doc: README.md\n    value: 1284.5\n"
                    "    pattern: \"{value} rows.\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a grouped number with decimals still matches", status_of(report, "rows") == cc.OK, out)

# A token the grammar does not support must not match by its tail ("1,2345" -> 2345).
with repo({"README.md": "Total 1,2345 checks, then 1.234,5 rows.\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 2345\n"
                    "    pattern: \"{value} checks\"\n  - id: rows\n    doc: README.md\n"
                    "    value: 5\n    pattern: \"{value} rows\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("an ungrouped tail of 1,2345 is not accepted as 2345",
          status_of(report, "checks") != cc.OK, out)
    check("the tail of 1.234,5 is not accepted as 5", status_of(report, "rows") != cc.OK, out)

# Codex P2 on the neighbour-number PR: signed values, end boundary, underscore
# tails, and patterns that put a numeric prefix before {value}.
with repo({"README.md": "Readings: 1,-2 mV\n",
           "c.yml": "claims:\n  - id: mv\n    doc: README.md\n    value: -2\n"
                    "    pattern: \"{value} mV\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a comma before a signed value still captures the sign",
          status_of(report, "mv") == cc.OK and code == 0, out)

with repo({"README.md": "Readings: 1,-9 mV\n",
           "c.yml": "claims:\n  - id: mv\n    doc: README.md\n    value: -2\n"
                    "    pattern: \"{value} mV\"\n"}) as root:
    code, out, report = run(root, config="c.yml", fix=True)
    with open(os.path.join(root, "README.md"), encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix rewrites a signed neighbour without a double sign",
          fixed == "Readings: 1,-2 mV\n", fixed)

with repo({"README.md": "Total 1,2345\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 1234\n"
                    "    pattern: \"Total {value}\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a pattern ending at {value} does not accept a 1,2345 prefix",
          status_of(report, "checks") != cc.OK, out)

with repo({"README.md": "Total 1.234,5\n",
           "c.yml": "claims:\n  - id: rows\n    doc: README.md\n    value: 1.234\n"
                    "    pattern: \"Total {value}\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a pattern ending at {value} does not accept a 1.234,5 prefix",
          status_of(report, "rows") != cc.OK, out)

with repo({"README.md": "Total 1_2345 checks\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 2345\n"
                    "    pattern: \"{value} checks\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("an underscore-grouped tail of 1_2345 is not accepted as 2345",
          status_of(report, "checks") != cc.OK, out)

# Codex P2: repeated grouping separators must not let the search restart on the last group.
for text, sep in (("Total 1,,234 checks\n", "1,,234"), ("Total 1__234 checks\n", "1__234")):
    with repo({"README.md": text,
               "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 234\n"
                        "    pattern: \"{value} checks\"\n"}) as root:
        code, out, report = run(root, config="c.yml")
        check("a doubled separator in %s is not accepted as 234" % sep,
              status_of(report, "checks") != cc.OK, out)

with repo({"README.md": "Total 1,,234 checks\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 1234\n"
                    "    pattern: \"{value} checks\"\n"}) as root:
    code, out, report = run(root, config="c.yml", fix=True)
    check("a doubled separator is not rewritten to 1,,1234",
          "1,,1234" not in open(os.path.join(root, "README.md"), encoding="utf-8").read(), out)

# Codex P2: a Markdown bold opener (`__109 tests__`) is not a grouping separator, so a stale
# bold copy must still be found and reported as drift.
with repo({"README.md": "First: 108 tests\n__109 tests__\n",
           "c.yml": "claims:\n  - id: tests\n    doc: README.md\n    value: 108\n"
                    "    pattern: \"{value} tests\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a stale __bold__ number is still reported as drift",
          status_of(report, "tests") != cc.OK, out)

# Codex P2: an ungrouped four-digit integer is complete, so a number after it is a neighbour.
with repo({"README.md": "Count: 1234\nCount: 1235 678 tests\n",
           "c.yml": "claims:\n  - id: count\n    doc: README.md\n    value: 1234\n"
                    "    pattern: \"Count: {value}\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a stale later copy after a four-digit integer still drifts",
          status_of(report, "count") != cc.OK and code != 0, out)

with repo({"README.md": "Seen 1234 567 rows.\n",
           "c.yml": "claims:\n  - id: rows\n    doc: README.md\n    value: 1234\n"
                    "    pattern: \"Seen {value} 567 rows\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a pattern that spells the neighbour after a four-digit integer matches",
          status_of(report, "rows") == cc.OK, out)

# Codex P2: a number straight after an ellipsis is its own occurrence, not a decimal tail.
with repo({"README.md": "First run: 108 checks\nRetry...109 checks\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 108\n"
                    "    pattern: \"{value} checks\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a stale copy after an ellipsis still drifts",
          status_of(report, "checks") != cc.OK and code != 0, out)

with repo({"README.md": "Total 1.109 checks and .109 checks\n",
           "c.yml": "claims:\n  - id: checks\n    doc: README.md\n    value: 109\n"
                    "    pattern: \"{value} checks\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("the tail of a decimal after a single dot is still not a value",
          status_of(report, "checks") != cc.OK, out)

with repo({"README.md": "Seen 12 345 rows.\n",
           "c.yml": "claims:\n  - id: rows\n    doc: README.md\n    value: 12\n"
                    "    pattern: \"Seen {value} rows\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a grouped three-digit continuation after a short integer is still not a neighbour",
          status_of(report, "rows") != cc.OK, out)

with repo({"README.md": "Requires Python 3.12+\n",
           "c.yml": "claims:\n  - id: minor\n    doc: README.md\n    value: 12\n"
                    "    pattern: \"Requires Python 3.{value}+\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("an explicit numeric prefix before {value} still matches",
          status_of(report, "minor") == cc.OK and code == 0, out)

# Whitespace after a completed value starts a separate number, so a later stale
# copy is still validated (not silently dropped because "109 44" failed the end
# guard). An explicit numeric suffix in the pattern must likewise be exempt.
with repo({"README.md": "Count: 108\nCount: 109 44 tests\n",
           "c.yml": "claims:\n  - id: count\n    doc: README.md\n    value: 108\n"
                    "    pattern: \"Count: {value}\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a separate number after whitespace still validates later copies",
          status_of(report, "count") == cc.DRIFT and code == 1, out)

# Grouping only applies before the decimal point, so "0.6 123" must still capture
# 0.6 (and the stale second copy must drift) — not be dropped by the space+3digit
# guard that protects integer forms like "1 2345".
with repo({"README.md": "Rate: 0.5\nRate: 0.6 123 tests\n",
           "c.yml": "claims:\n  - id: rate\n    doc: README.md\n    value: 0.5\n"
                    "    pattern: \"Rate: {value}\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("a following number after a completed decimal still validates later copies",
          status_of(report, "rate") == cc.DRIFT and code == 1, out)

with repo({"README.md": "Version 3.0\n",
           "c.yml": "claims:\n  - id: major\n    doc: README.md\n    value: 3\n"
                    "    pattern: \"Version {value}.0\"\n"}) as root:
    code, out, report = run(root, config="c.yml")
    check("an explicit numeric suffix after {value} still matches",
          status_of(report, "major") == cc.OK and code == 0, out)

TWICE = ("A: <!--claim:total-->12,345<!--/claim-->\n"
         "B: <!--claim:total-->12,000<!--/claim-->\n\nThe rate is 62.0% today.\n")
with repo(base_files(doc=TWICE)) as root:
    code, out, report = run(root)
    check("one bad copy of two -> DRIFT", code == 1 and status_of(report, "total") == cc.DRIFT, out)
    code, out, report = run(root, fix=True)
    with open(os.path.join(root, "DOC.md"), encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix repairs every copy", fixed.count("12,345") == 2, fixed)


print("\n7. the config parser without PyYAML")

HERE = os.path.dirname(os.path.abspath(__file__))
sample = os.path.join(HERE, "examples", "claims.yml")
if os.path.isfile(sample):
    with open(sample, encoding="utf-8") as fh:
        raw = fh.read()
    mine = cc.mini_yaml(raw, sample)
    try:
        import yaml
        theirs = yaml.safe_load(raw)
        check("mini parser agrees with PyYAML on examples/claims.yml", mine == theirs,
              json.dumps({"mini": mine, "yaml": theirs}, indent=1, default=str)[:600])
    except ImportError:
        check("PyYAML absent -- parity untested (mini parser still ran)", True)
    check("mini parser found every example claim", len(mine.get("claims", [])) == 6, mine)

nested = cc.mini_yaml("defaults:\n  doc: A.md\nclaims:\n  - id: x\n    value: 3\n  - id: y\n"
                      "    json: m.json\n    path: a.b\n")
check("mini parser: defaults block", nested["defaults"]["doc"] == "A.md", nested)
check("mini parser: two claims", len(nested["claims"]) == 2, nested)
check("mini parser: int stays int", nested["claims"][0]["value"] == 3, nested)
check("mini parser: comments stripped",
      cc.mini_yaml("a: 1 # trailing\n# whole line\nb: '2 # not a comment'\n")
      == {"a": 1, "b": "2 # not a comment"})
try:
    cc.mini_yaml("claims: [a, b]\n  weird\n")
    check("MUTANT unsupported syntax raises", False, "no exception")
except cc.ConfigError as exc:
    check("MUTANT unsupported syntax raises with a line number", "line" in str(exc), exc)

# The two divergences CI found on 2026-08-04: escapes inside double-quoted
# scalars. Checked against PyYAML itself whenever it is importable, so the two
# parsers cannot drift apart again unnoticed.
TRICKY = [
    'a: "processed (\\\\d+) rows"\n',
    'a: "echo \'{\\"k\\": 1}\'"\n',
    "a: 'literal \\d stays'\n",
    'a: "tab\\there"\n',
    "a: 'it''s quoted'\n",
    'a: "trailing space "\n',
]
try:
    import yaml as _real_yaml
except ImportError:
    _real_yaml = None
for snippet in TRICKY:
    mine = cc.mini_yaml(snippet)
    if _real_yaml is None:
        check("escape snippet parses: %r" % snippet.strip()[:28], isinstance(mine, dict))
    else:
        theirs = _real_yaml.safe_load(snippet)
        check("parser parity: %r" % snippet.strip()[:28], mine == theirs,
              "mini=%r yaml=%r" % (mine, theirs))
try:
    cc.mini_yaml('a: "bad \\q escape"\n')
    check("MUTANT unknown escape raises", False, "no exception")
except cc.ConfigError as exc:
    check("MUTANT unknown escape raises by name", "\\q" in str(exc), exc)


print("\n8. strict-unbacked: numbers bound to nothing (experimental)")

LOOSE = ("Total: <!--claim:total-->12,345<!--/claim--> and a stray 4,096 somewhere.\n\n"
         "The rate is 62.0% today. Released in 2026, version v1.2.3, see #4711.\n"
         "```\nignored 999999\n```\n")
with repo(base_files(doc=LOOSE)) as root:
    code, out, report = run(root, strict_unbacked=True)
    values = [u["value"] for u in report["unbacked"]]
    check("stray number is surfaced", "4,096" in values, values)
    check("claimed marker value is not surfaced", "12,345" not in values, values)
    check("claimed sentence value is not surfaced", "62.0" not in " ".join(values), values)
    check("year ignored", "2026" not in values, values)
    check("version ignored", "1.2" not in " ".join(values), values)
    check("issue ref ignored", "4711" not in values, values)
    check("fenced code ignored", "999999" not in values, values)
    check("unbacked numbers alone do not fail the build", code == 0, out)


print("\n9. what an external reviewer broke (Codex, 2026-08-04)")

ESCAPE = """
claims:
  - id: total
    doc: ../victim.md
    value: 1
"""
with repo(base_files(config=ESCAPE)) as root:
    victim = os.path.join(os.path.dirname(root), "victim.md")
    with open(victim, "w", encoding="utf-8") as fh:
        fh.write("Total: <!--claim:total-->999<!--/claim-->\n")
    try:
        code, out, report = run(root, fix=True)
        check("doc outside the repo -> exit 2", code == 2, out)
        check("escape refusal is named", "escapes the repository" in out, out)
        with open(victim, encoding="utf-8") as fh:
            check("the file outside the repo is untouched", "999" in fh.read())
    finally:
        os.remove(victim)

ABS = "claims:\n  - id: total\n    doc: /etc/hosts\n    value: 1\n"
with repo(base_files(config=ABS)) as root:
    code, out, report = run(root)
    check("absolute doc path -> exit 2", code == 2, out)

ESCAPE_SRC = "claims:\n  - id: total\n    doc: DOC.md\n    json: ../secrets.json\n    path: a\n"
with repo(base_files(config=ESCAPE_SRC)) as root:
    code, out, report = run(root)
    check("source outside the repo -> exit 2", code == 2, out)

DUP = """
defaults:
  doc: DOC.md
  json: metrics.json
claims:
  - id: total
    path: a.b
    format: comma
  - id: total
    value: 999
"""
with repo(base_files(config=DUP)) as root:
    code, out, report = run(root, fix=True)
    check("two claims on one marker -> exit 2", code == 2, out)
    check("the collision is named", "duplicate claim id" in out, out)
    with open(os.path.join(root, "DOC.md"), encoding="utf-8") as fh:
        check("a config collision does not rewrite the doc", "12,345" in fh.read())

SHARED = ("The rate is 62.0% today.\nElsewhere: the rate is 40.0% today.\n"
          "Total: <!--claim:total-->12,345<!--/claim-->\n")
with repo(base_files(doc=SHARED)) as root:
    code, out, report = run(root)
    check("a pattern binds every occurrence -> DRIFT", code == 1, out)
    code, out, report = run(root, fix=True)
    with open(os.path.join(root, "DOC.md"), encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix sets every occurrence to the source value",
          fixed.count("rate is 62.0% today") == 2, fixed)

CRLF = BASE_DOC.replace("\n", "\r\n")
with repo(base_files(doc=CRLF)) as root:
    code, out, report = run(root)
    check("CRLF line endings still pass", code == 0, out)
with repo(base_files(doc=CRLF.replace("12,345", "12,000"))) as root:
    code, out, report = run(root, fix=True)
    with open(os.path.join(root, "DOC.md"), "r", newline="", encoding="utf-8") as fh:
        fixed = fh.read()
    check("--fix does not eat CRLF", "\r\n" in fixed and "12,345" in fixed, repr(fixed[:60]))

check("as_number rejects a date", cc.as_number("2026-08-04") is None)
check("as_number rejects a range", cc.as_number("10-20") is None)
check("as_number rejects a version", cc.as_number("1.2.3") is None)
check("as_number rejects a bool", cc.as_number(True) is None)
check("as_number reads a signed float", cc.as_number("-3.5") == -3.5)

SLOW = 'claims:\n  - id: total\n    doc: DOC.md\n    cmd: "sleep 30"\n    timeout: 1\n'
with repo(base_files(config=SLOW)) as root:
    code, out, report = run(root, allow_commands=True)
    check("a hanging cmd is killed, not waited on -> exit 2", code == 2, out)
    check("the timeout is named", "timeout" in out.lower(), out)


print("\n10. the report file")

with repo(base_files(doc=BASE_DOC.replace("12,345", "12,000"))) as root:
    code, out, report = run(root)
    check("report has counts", report["checked"] == 2 and report["drift"] == 1, report)
    check("report names the line", any(r.get("line") for r in report["claims"]), report)
    check("report carries the version", report["version"] == cc.__version__, report)


print("\n10b. workflow annotations use a space after ::error, not a comma")
# GitHub only attaches file annotations for `::error file=...`. The comma form
# (`::error,file=...`) stays plain log text. annotations=False is the suite
# default, so this path had no coverage until now.

with repo(base_files(doc=BASE_DOC.replace("12,345", "12,000"))) as root:
    code, out, report = run(root, annotations=True)
    ann_lines = [ln for ln in out.splitlines() if ln.startswith("::error")]
    space_ok = any(
        ln.startswith("::error file=") and "line=" in ln and "title=" in ln
        for ln in ann_lines)
    comma_bad = any(ln.startswith("::error,file=") for ln in ann_lines)
    check("drift with annotations emits ::error file= (space form)",
          space_ok and not comma_bad, ann_lines)


print("\n11. the installed console script keeps the exit-code contract")
# `python3 claim_check.py` runs under a __main__ guard; `pip install claim-check`
# installs a console script that never sees that guard. So the "ConfigError ->
# exit 2" rule has to live inside cli(), or a pip user meets a traceback and
# exit 1 -- the code the contract reserves for DRIFT, which would make a dead
# checker look like a drifted document.
#
# Every ConfigError raised today is already caught inside run(), so no real
# input reaches this path. That is exactly why the escape is injected here: an
# unreachable guard still has to be a working guard, and an untested one is not
# a guard at all.


def _main_that_escapes(argv=None):
    raise cc.ConfigError("escaped from main")


_real_main = cc.main
try:
    cc.main = _main_that_escapes
    # Swallow the output: cli() prints a `::error::` line, and on a runner that
    # is a workflow command -- the injected failure would show up as a red
    # annotation on a green run, which is a worse lie than no annotation at all.
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        escaped_code = cc.cli([])
    check("cli() converts an escaped ConfigError into ERROR",
          escaped_code == cc.EXIT_ERROR, escaped_code)
    # the mutant: without the wrapper the same input raises instead of returning
    escaped = False
    try:
        cc.main([])
    except cc.ConfigError:
        escaped = True
    check("main() alone would not -- the wrapper is load-bearing", escaped)
finally:
    cc.main = _real_main

# Found by an external reviewer on the packaging pass: a config that is not
# UTF-8 used to escape as a UnicodeDecodeError and exit 1 -- DRIFT -- so a
# broken checkout was reported as a changed document.
with repo(base_files()) as root:
    with open(os.path.join(root, "claims.yml"), "wb") as fh:
        fh.write(b"\xff\xfeclaims:\n")
    code, out, _ = run(root)
    check("a non-UTF-8 config is ERROR, not DRIFT", code == cc.EXIT_ERROR, (code, out))
    check("and it names the file and the reason", "not UTF-8" in out, out)

with repo(base_files()) as root:
    with open(os.path.join(root, "metrics.json"), "wb") as fh:
        fh.write(b'{"a": {"b": 1\xff2}}')
    code, out, _ = run(root)
    check("a non-UTF-8 source is ERROR, not DRIFT", code == cc.EXIT_ERROR, (code, out))

with repo(base_files()) as root:
    with open(os.path.join(root, "DOC.md"), "wb") as fh:
        fh.write(b"Total: <!--claim:total-->12,\xff345<!--/claim-->\n")
    code, out, _ = run(root)
    check("a non-UTF-8 doc is ERROR, not DRIFT", code == cc.EXIT_ERROR, (code, out))

# ...and nothing at all may reach the caller as an exit 1 it did not choose.
_real_run = cc.run
try:
    def _boom(*a, **kw):
        raise RuntimeError("boom")
    cc.run = _boom
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
        crash_code = cc.cli(["--config", "claims.yml"])
    check("an unexpected crash is ERROR, not DRIFT", crash_code == cc.EXIT_ERROR,
          (crash_code, buf.getvalue()))
    check("the crash still ends with a verdict line",
          buf.getvalue().strip().splitlines()[-1].startswith("CLAIM-CHECK:"), buf.getvalue())
finally:
    cc.run = _real_run

with io.open(os.path.join(HERE, "pyproject.toml"), encoding="utf-8") as fh:
    _pyproject = fh.read()
check("pyproject.toml wires the console script to cli, not main",
      'claim-check = "claim_check:cli"' in _pyproject)
check("the packaged version is the module version",
      'path = "claim_check.py"' in _pyproject)

SECOND_PASS_FAILED = False
if not NO_YAML:
    print("\n12. the same suite again, with PyYAML blocked")
    import subprocess
    env = dict(os.environ, CLAIM_CHECK_SELFTEST_NO_YAML="1")
    proc = subprocess.run([sys.executable, os.path.abspath(__file__)], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)
    tail = [ln for ln in proc.stdout.splitlines() if ln.strip()][-3:]
    for line in tail:
        print("  | " + line)
    SECOND_PASS_FAILED = proc.returncode != 0
    check("built-in parser pass is green", not SECOND_PASS_FAILED,
          "\n".join(proc.stdout.splitlines()[-25:]))

print("\n%d checks: %d ok, %d failed" % (len(PASSED) + len(FAILED), len(PASSED), len(FAILED)))

# The README claims how many checks live here. This file is that claim's source,
# and .github/claims.yml binds the two -- the gate is held to its own rule.
with open(os.path.join(HERE, "selftest-report.json"), "w", encoding="utf-8") as fh:
    json.dump({"checks": len(PASSED) + len(FAILED), "ok": len(PASSED),
               "failed": len(FAILED), "version": cc.__version__}, fh, indent=2)

if FAILED:
    print("FAILED: " + ", ".join(FAILED))
    sys.exit(1)
print("SELFTEST: all green")
