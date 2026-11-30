import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import rulecheck

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def run(rule, source="good.html", offline=True):
    return rulecheck.run_rules([rule], str(EXAMPLES / source), offline=offline)[0]


class HtmlChecks(unittest.TestCase):
    def test_title_length(self):
        rule = {"check": "title_length", "min": 25, "max": 62}
        self.assertEqual(run(rule)["status"], "pass")
        self.assertEqual(run(rule, "bad.html")["status"], "fail")

    def test_meta_description_length(self):
        rule = {"check": "meta_description_length", "min": 110, "max": 160}
        self.assertEqual(run(rule)["status"], "pass")
        self.assertEqual(run(rule, "bad.html")["detail"], "no meta description")

    def test_single_h1(self):
        self.assertEqual(run({"check": "single_h1"})["status"], "pass")
        self.assertEqual(run({"check": "single_h1"}, "bad.html")["status"], "fail")

    def test_template_version(self):
        rule = {"check": "template_version", "expected": "v3"}
        self.assertEqual(run(rule)["status"], "pass")
        self.assertIn("v2", run(rule, "bad.html")["detail"])

    def test_template_version_comment_marker(self):
        with tempfile.TemporaryDirectory() as d:
            page = Path(d) / "page.html"
            page.write_text(
                "<!-- template-version: v3 --><html><body></body></html>",
                encoding="utf-8",
            )
            res = rulecheck.run_rules(
                [{"check": "template_version", "expected": "v3"}], str(page)
            )[0]
        self.assertEqual(res["status"], "pass")

    def test_required_text(self):
        rule = {"check": "required_text", "text": "results vary by site"}
        self.assertEqual(run(rule)["status"], "pass")
        self.assertEqual(run(rule, "bad.html")["status"], "fail")

    def test_forbidden_text(self):
        rule = {"check": "forbidden_text", "text": ["lorem ipsum", "TODO"]}
        self.assertEqual(run(rule)["status"], "pass")
        self.assertIn("TODO", run(rule, "bad.html")["detail"])

    def test_case_sensitive_option(self):
        rule = {
            "check": "required_text",
            "text": "RESULTS VARY",
            "case_sensitive": True,
        }
        self.assertEqual(run(rule)["status"], "fail")

    def test_jsonld(self):
        self.assertEqual(run({"check": "jsonld_valid"})["status"], "pass")
        self.assertEqual(run({"check": "jsonld_valid"}, "bad.html")["status"], "fail")

    def test_unknown_check_fails_loudly(self):
        res = run({"check": "does_not_exist"})
        self.assertEqual(res["status"], "fail")
        self.assertIn("unknown check", res["detail"])


class LinkChecks(unittest.TestCase):
    def test_offline_skips(self):
        self.assertEqual(run({"check": "links_ok"}, offline=True)["status"], "skipped")

    def test_ok_status_passes(self):
        with mock.patch.object(rulecheck, "fetch_status", return_value=200):
            self.assertEqual(
                run({"check": "links_ok"}, offline=False)["status"], "pass"
            )

    def test_broken_link_fails(self):
        with mock.patch.object(rulecheck, "fetch_status", return_value=404):
            res = run({"check": "links_ok"}, offline=False)
        self.assertEqual(res["status"], "fail")
        self.assertIn("404", res["detail"])


class CsvChecks(unittest.TestCase):
    def test_range_flags_bad_rows(self):
        res = run(
            {"check": "csv_range", "column": "ctr", "min": 0, "max": 1}, "report.csv"
        )
        self.assertEqual(res["status"], "fail")
        self.assertIn("row 3", res["detail"])

    def test_required_columns(self):
        ok = run(
            {"check": "csv_required_columns", "columns": ["page", "clicks"]},
            "report.csv",
        )
        missing = run(
            {"check": "csv_required_columns", "columns": ["impressions"]}, "report.csv"
        )
        self.assertEqual(ok["status"], "pass")
        self.assertEqual(missing["status"], "fail")

    def test_html_check_on_csv_is_skipped(self):
        self.assertEqual(run({"check": "single_h1"}, "report.csv")["status"], "skipped")


class Cli(unittest.TestCase):
    def test_exit_codes_and_heartbeat(self):
        with tempfile.TemporaryDirectory() as d:
            beat = Path(d) / "heartbeat.json"
            rules = str(EXAMPLES / "rules.json")
            good = rulecheck.main(
                [
                    "check",
                    rules,
                    str(EXAMPLES / "good.html"),
                    "--offline",
                    "--heartbeat",
                    str(beat),
                ]
            )
            self.assertEqual(good, 0)
            data = json.loads(beat.read_text(encoding="utf-8"))
            self.assertEqual(data["failed"], 0)
            self.assertIn("ran_at", data)
            bad = rulecheck.main(
                ["check", rules, str(EXAMPLES / "bad.html"), "--offline"]
            )
            self.assertEqual(bad, 1)

    def test_missing_rules_file_exits_2(self):
        self.assertEqual(
            rulecheck.main(["check", "nope.json", str(EXAMPLES / "good.html")]), 2
        )

    def test_missing_input_is_a_failure_not_a_crash(self):
        rules = str(EXAMPLES / "rules.json")
        self.assertEqual(
            rulecheck.main(["check", rules, "does-not-exist.html", "--offline"]), 1
        )

    def test_log_exception_appends_with_header_once(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "exceptions.csv"
            rulecheck.main(
                [
                    "log-exception",
                    "--log",
                    str(log),
                    "--rule",
                    "links-respond",
                    "--note",
                    "redirect loop",
                ]
            )
            rulecheck.main(
                [
                    "log-exception",
                    "--log",
                    str(log),
                    "--rule",
                    "disclaimer",
                    "--note",
                    "missing footer",
                ]
            )
            lines = log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(lines[0], "date,rule,note")
        self.assertEqual(len(lines), 3)


if __name__ == "__main__":
    unittest.main()
