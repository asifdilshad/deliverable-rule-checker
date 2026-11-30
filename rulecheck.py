#!/usr/bin/env python3
"""rulecheck: run written-down rules against a deliverable before a reviewer sees it.

It checks human work, it is read-only (the only network traffic is GET/HEAD
requests for link checks), it writes a heartbeat so a silent failure is
visible, and it has a helper for keeping an exception log.

Usage:
    python rulecheck.py check RULES.json FILE_OR_URL [FILE_OR_URL ...]
    python rulecheck.py log-exception --log exceptions.csv --rule RULE_ID --note "what was missed"
"""

import argparse
import csv
import datetime
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

PASS, FAIL, SKIPPED = "pass", "fail", "skipped"
USER_AGENT = "rulecheck/1.0 (read-only deliverable checker)"


class Doc(HTMLParser):
    """The parts of an HTML page that the checks need."""

    def __init__(self, html, source):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.raw = html
        self.title = ""
        self.meta = {}
        self.h1_count = 0
        self.links = []
        self.jsonld = []
        self.text_parts = []
        self._in = None
        self._script_is_jsonld = False
        self._buf = []
        self.feed(html)
        self.close()

    @property
    def text(self):
        return " ".join(" ".join(self.text_parts).split())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h1":
            self.h1_count += 1
        elif tag == "meta" and a.get("name"):
            self.meta[a["name"].lower()] = a.get("content") or ""
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in ("title", "script", "style"):
            self._in = tag
            self._buf = []
            self._script_is_jsonld = (
                tag == "script"
                and (a.get("type") or "").lower() == "application/ld+json"
            )

    def handle_data(self, data):
        if self._in:
            self._buf.append(data)
        else:
            self.text_parts.append(data)

    def handle_endtag(self, tag):
        if tag != self._in:
            return
        body = "".join(self._buf)
        if tag == "title":
            self.title = " ".join(body.split())
        elif tag == "script" and self._script_is_jsonld:
            self.jsonld.append(body)
        self._in = None
        self._script_is_jsonld = False


def load_html(source):
    """Read a local file or fetch a URL. Returns (html, base_url_or_None)."""
    if re.match(r"^https?://", source, re.I):
        req = urllib.request.Request(source, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset, errors="replace"), source
    return Path(source).read_text(encoding="utf-8", errors="replace"), None


def as_list(value):
    return value if isinstance(value, list) else [value]


def in_range(n, rule):
    lo, hi = rule.get("min"), rule.get("max")
    if lo is not None and n < lo:
        return False, f"{n} is below the minimum of {lo}"
    if hi is not None and n > hi:
        return False, f"{n} is above the maximum of {hi}"
    return True, f"{n}"


# --- HTML checks: each returns (status, detail) -------------------------------------------------


def check_title_length(doc, rule, ctx):
    ok, detail = in_range(len(doc.title), rule)
    return (PASS if ok else FAIL), f"title length {detail}"


def check_meta_description_length(doc, rule, ctx):
    text = doc.meta.get("description", "")
    if not text:
        return FAIL, "no meta description"
    ok, detail = in_range(len(text), rule)
    return (PASS if ok else FAIL), f"meta description length {detail}"


def check_single_h1(doc, rule, ctx):
    n = doc.h1_count
    return (PASS if n == 1 else FAIL), f"{n} h1 element(s), expected 1"


def check_required_text(doc, rule, ctx):
    haystack = doc.text if rule.get("scope", "text") == "text" else doc.raw
    flags = 0 if rule.get("case_sensitive") else re.IGNORECASE
    missing = [
        t for t in as_list(rule["text"]) if not re.search(re.escape(t), haystack, flags)
    ]
    return (
        (FAIL, "missing: " + "; ".join(missing))
        if missing
        else (PASS, "all required text present")
    )


def check_forbidden_text(doc, rule, ctx):
    haystack = doc.text if rule.get("scope", "text") == "text" else doc.raw
    flags = 0 if rule.get("case_sensitive") else re.IGNORECASE
    found = [
        t for t in as_list(rule["text"]) if re.search(re.escape(t), haystack, flags)
    ]
    return (
        (FAIL, "found: " + "; ".join(found))
        if found
        else (PASS, "no forbidden text found")
    )


def check_template_version(doc, rule, ctx):
    """Looks for <meta name="template-version" content="v3"> or <!-- template-version: v3 -->."""
    found = doc.meta.get("template-version")
    if not found:
        m = re.search(r"<!--\s*template-version:\s*([\w.\-]+)\s*-->", doc.raw)
        found = m.group(1) if m else None
    if not found:
        return FAIL, "no template-version marker"
    expected = rule["expected"]
    return (
        PASS if found == expected else FAIL
    ), f"template version {found}, expected {expected}"


def check_jsonld_valid(doc, rule, ctx):
    if not doc.jsonld:
        return (
            (FAIL, "no JSON-LD block")
            if rule.get("required", True)
            else (PASS, "no JSON-LD block (optional)")
        )
    bad = []
    for i, block in enumerate(doc.jsonld, 1):
        try:
            json.loads(block)
        except ValueError as exc:
            bad.append(f"block {i}: {exc}")
    return (
        (FAIL, "; ".join(bad))
        if bad
        else (PASS, f"{len(doc.jsonld)} JSON-LD block(s) parse")
    )


def check_links_ok(doc, rule, ctx):
    """GET/HEAD every http(s) link and compare the status code. Read-only."""
    if ctx["offline"]:
        return SKIPPED, "offline mode"
    allowed = set(rule.get("allowed_status", [200, 301, 302, 303, 307, 308]))
    timeout = rule.get("timeout", 10)
    seen, bad = set(), []
    for href in doc.links:
        url = urllib.parse.urljoin(ctx["base"], href) if ctx["base"] else href
        if not re.match(r"^https?://", url, re.I) or url in seen:
            continue
        seen.add(url)
        status = fetch_status(url, timeout)
        if status not in allowed:
            bad.append(f"{url} -> {status}")
    if not seen:
        return PASS, "no http(s) links to check"
    return (
        (FAIL, "; ".join(bad))
        if bad
        else (PASS, f"{len(seen)} link(s) returned an allowed status")
    )


def fetch_status(url, timeout):
    """Return the HTTP status code, or the error name if there was no response."""
    for method in ("HEAD", "GET"):
        req = urllib.request.Request(
            url, method=method, headers={"User-Agent": USER_AGENT}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405, 501):
                continue  # some servers refuse HEAD; retry with GET
            return exc.code
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return type(exc).__name__
    return "unknown"


HTML_CHECKS = {
    "title_length": check_title_length,
    "meta_description_length": check_meta_description_length,
    "single_h1": check_single_h1,
    "required_text": check_required_text,
    "forbidden_text": check_forbidden_text,
    "template_version": check_template_version,
    "jsonld_valid": check_jsonld_valid,
    "links_ok": check_links_ok,
}


# --- CSV checks ---------------------------------------------------------------------------------


def check_csv_range(rows, rule):
    col = rule["column"]
    if not rows or col not in rows[0]:
        return FAIL, f"column '{col}' not found"
    bad = []
    for i, row in enumerate(rows, start=2):  # row 1 is the header
        raw = (row.get(col) or "").strip()
        try:
            n = float(raw)
        except ValueError:
            bad.append(f"row {i}: '{raw}' is not a number")
            continue
        ok, detail = in_range(n, rule)
        if not ok:
            bad.append(f"row {i}: {detail}")
    return (
        (FAIL, "; ".join(bad[:10]) + (" ..." if len(bad) > 10 else ""))
        if bad
        else (PASS, f"{len(rows)} row(s) in range")
    )


def check_csv_required_columns(rows, rule):
    have = set(rows[0].keys()) if rows else set()
    missing = [c for c in rule["columns"] if c not in have]
    return (
        (FAIL, "missing columns: " + ", ".join(missing))
        if missing
        else (PASS, "all required columns present")
    )


CSV_CHECKS = {
    "csv_range": check_csv_range,
    "csv_required_columns": check_csv_required_columns,
}


# --- running ------------------------------------------------------------------------------------


def run_rules(rules, source, offline=False):
    """Run every rule against one source. Returns a list of result dicts."""
    is_csv = source.lower().endswith(".csv")
    results = []
    doc = rows = None
    ctx = {"offline": offline, "base": None}
    try:
        if is_csv:
            with open(source, newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
        else:
            html, base = load_html(source)
            doc = Doc(html, source)
            ctx["base"] = base
    except (OSError, urllib.error.URLError, ValueError) as exc:
        return [
            {
                "rule": "load",
                "check": "load",
                "status": FAIL,
                "detail": f"could not read {source}: {exc}",
            }
        ]

    for rule in rules:
        rid, kind = rule.get("id", rule["check"]), rule["check"]
        if kind in HTML_CHECKS:
            status, detail = (
                HTML_CHECKS[kind](doc, rule, ctx)
                if doc
                else (SKIPPED, "needs an HTML input")
            )
        elif kind in CSV_CHECKS:
            status, detail = (
                CSV_CHECKS[kind](rows, rule)
                if rows is not None
                else (SKIPPED, "needs a CSV input")
            )
        else:
            status, detail = FAIL, f"unknown check '{kind}'"
        results.append({"rule": rid, "check": kind, "status": status, "detail": detail})
    return results


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def cmd_check(args):
    try:
        spec = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        rules = spec["rules"]
    except (OSError, ValueError, KeyError) as exc:
        print(f"Cannot read rules file: {exc}", file=sys.stderr)
        return 2

    report = {
        "rules_file": args.rules,
        "name": spec.get("name", ""),
        "ran_at": now_iso(),
        "inputs": {},
    }
    totals = {PASS: 0, FAIL: 0, SKIPPED: 0}
    for source in args.inputs:
        results = run_rules(rules, source, offline=args.offline)
        report["inputs"][source] = results
        for r in results:
            totals[r["status"]] += 1

    report["passed"], report["failed"], report["skipped"] = (
        totals[PASS],
        totals[FAIL],
        totals[SKIPPED],
    )

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for source, results in report["inputs"].items():
            print(source)
            for r in results:
                mark = {PASS: "PASS", FAIL: "FAIL", SKIPPED: "SKIP"}[r["status"]]
                print(f"  [{mark}] {r['rule']}: {r['detail']}")
        print(
            f"\n{totals[PASS]} passed, {totals[FAIL]} failed, {totals[SKIPPED]} skipped"
        )

    if args.heartbeat:
        beat = {
            k: report[k]
            for k in ("ran_at", "rules_file", "passed", "failed", "skipped")
        }
        beat["inputs"] = list(report["inputs"])
        Path(args.heartbeat).write_text(
            json.dumps(beat, indent=2) + "\n", encoding="utf-8"
        )

    return 1 if totals[FAIL] else 0


def cmd_log_exception(args):
    path = Path(args.log)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        if new:
            writer.writerow(["date", "rule", "note"])
        writer.writerow([datetime.date.today().isoformat(), args.rule, args.note])
    print(f"Logged to {path}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="rulecheck", description=__doc__.split("\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser(
        "check", help="run a rules file against one or more deliverables"
    )
    check.add_argument("rules", help="path to a rules JSON file")
    check.add_argument("inputs", nargs="+", help=".html or .csv files, or http(s) URLs")
    check.add_argument(
        "--offline", action="store_true", help="skip checks that need the network"
    )
    check.add_argument(
        "--json", action="store_true", help="print the full report as JSON"
    )
    check.add_argument(
        "--heartbeat",
        metavar="PATH",
        help="write a small JSON file recording that the run happened",
    )
    check.set_defaults(func=cmd_check)

    log = sub.add_parser("log-exception", help="record a violation the checks missed")
    log.add_argument("--log", required=True, help="CSV file to append to")
    log.add_argument(
        "--rule", required=True, help="the rule id that should have caught it"
    )
    log.add_argument("--note", required=True, help="what the reviewer had to send back")
    log.set_defaults(func=cmd_log_exception)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
