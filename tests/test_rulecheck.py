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


def write(directory, name, content, encoding="utf-8"):
    path = Path(directory) / name
    path.write_text(content, encoding=encoding)
    return str(path)


class Regressions(unittest.TestCase):
    """Cases found in code review. Each one failed before it was fixed."""

    def run_html(self, html, rule, **kwargs):
        with tempfile.TemporaryDirectory() as d:
            page = write(d, "page.html", html)
            return rulecheck.run_rules([rule], page, **kwargs)[0]

    def test_redirect_loop_is_a_failure(self):
        err = rulecheck.urllib.error.HTTPError("http://x/loop", 302, "Found", {}, None)
        opener = mock.Mock()
        opener.open.side_effect = err
        self.assertEqual(
            rulecheck.fetch_status("http://x/loop", 5, opener), "redirect-error-302"
        )

    def test_head_only_never_falls_back_to_get(self):
        err = rulecheck.urllib.error.HTTPError("http://x/", 405, "No", {}, None)
        opener = mock.Mock()
        opener.open.side_effect = err
        self.assertEqual(
            rulecheck.fetch_status("http://x/", 5, opener, head_only=True), 405
        )
        self.assertEqual(opener.open.call_count, 1)

    def test_private_addresses_are_blocked_by_default(self):
        self.assertEqual(rulecheck.blocked_address("127.0.0.1", False), "127.0.0.1")
        self.assertEqual(
            rulecheck.blocked_address("169.254.169.254", False), "169.254.169.254"
        )
        self.assertIsNone(rulecheck.blocked_address("127.0.0.1", True))
        self.assertIsNone(rulecheck.blocked_address("93.184.216.34", False))

    def test_private_link_is_not_requested(self):
        html = '<html><body><a href="http://127.0.0.1:9/admin">x</a></body></html>'
        rule = {"check": "links_ok"}
        with mock.patch.object(rulecheck, "fetch_status", return_value=200) as fetch:
            blocked = self.run_html(html, rule, offline=False)
            self.assertEqual(blocked["status"], "fail")
            self.assertIn("private address", blocked["detail"])
            fetch.assert_not_called()
            allowed = self.run_html(html, rule, offline=False, allow_private=True)
            self.assertEqual(allowed["status"], "pass")

    def test_redirect_to_other_scheme_or_private_host_is_refused(self):
        handler = rulecheck.GuardedRedirect(allow_private=False)
        req = rulecheck.urllib.request.Request("http://example.com/")
        for target in ("file:///etc/passwd", "http://127.0.0.1/"):
            with self.assertRaises(rulecheck.urllib.error.URLError):
                handler.redirect_request(req, None, 302, "Found", {}, target)

    def test_link_cap_is_reported(self):
        html = (
            "<html><body>"
            + "".join(f'<a href="http://example.com/{i}">x</a>' for i in range(5))
            + "</body></html>"
        )
        with mock.patch.object(rulecheck, "fetch_status", return_value=200):
            res = self.run_html(
                html, {"check": "links_ok", "max_links": 2}, offline=False
            )
        self.assertEqual(res["status"], "pass")
        self.assertIn("first 2 of 5", res["detail"])

    def test_missing_title_fails_even_with_only_max(self):
        res = self.run_html(
            "<html><body></body></html>", {"check": "title_length", "max": 60}
        )
        self.assertEqual(res["status"], "fail")
        self.assertEqual(res["detail"], "no title")

    def test_svg_title_is_not_the_page_title(self):
        html = "<html><head><title>Real page title here</title></head><body><svg><title>Icon</title></svg></body></html>"
        res = self.run_html(html, {"check": "title_length", "min": 10, "max": 60})
        self.assertEqual(res["status"], "pass")
        self.assertIn("title length 20", res["detail"])

    def test_required_text_split_by_inline_tags(self):
        res = self.run_html(
            "<p>Results vary by s<span>ite</span></p>",
            {"check": "required_text", "text": "by site"},
        )
        self.assertEqual(res["status"], "pass")

    def test_jsonld_type_with_charset_is_still_checked(self):
        html = '<script type="application/ld+json; charset=utf-8">{broken</script>'
        self.assertEqual(
            self.run_html(html, {"check": "jsonld_valid"})["status"], "fail"
        )

    def test_csv_with_bom(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(d, "r.csv", "page,clicks\n/a,1\n", encoding="utf-8-sig")
            res = rulecheck.run_rules(
                [{"check": "csv_required_columns", "columns": ["page"]}], path
            )[0]
        self.assertEqual(res["status"], "pass")

    def test_header_only_csv_keeps_its_columns(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(d, "r.csv", "page,clicks\n")
            res = rulecheck.run_rules(
                [{"check": "csv_required_columns", "columns": ["page", "clicks"]}], path
            )[0]
        self.assertEqual(res["status"], "pass")

    def test_nan_and_inf_are_not_valid_numbers(self):
        with tempfile.TemporaryDirectory() as d:
            path = write(d, "r.csv", "ctr\n0.5\nnan\ninf\n")
            res = rulecheck.run_rules(
                [{"check": "csv_range", "column": "ctr", "min": 0, "max": 1}], path
            )[0]
        self.assertEqual(res["status"], "fail")
        self.assertIn("row 3", res["detail"])
        self.assertIn("row 4", res["detail"])

    def test_bad_charset_does_not_crash(self):
        class Resp:
            headers = mock.Mock(get_content_charset=lambda: "no-such-charset")

            def read(self, n):
                return b"<html><title>Caf\xc3\xa9 page</title></html>"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        opener = mock.Mock()
        opener.open.return_value = Resp()
        with mock.patch.object(rulecheck, "make_opener", return_value=opener):
            text, base = rulecheck.load_text("http://example.com/")
        self.assertIn("Café", text)
        self.assertEqual(base, "http://example.com/")

    def test_oversized_response_is_refused(self):
        class Resp:
            headers = mock.Mock(get_content_charset=lambda: "utf-8")

            def read(self, n):
                return b"x" * n

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        opener = mock.Mock()
        opener.open.return_value = Resp()
        with mock.patch.object(rulecheck, "make_opener", return_value=opener):
            with self.assertRaises(ValueError):
                rulecheck.load_text("http://example.com/")


class RulesFileValidation(unittest.TestCase):
    def exit_code_for(self, content):
        with tempfile.TemporaryDirectory() as d:
            rules = write(d, "rules.json", content)
            return rulecheck.main(
                ["check", rules, str(EXAMPLES / "good.html"), "--offline"]
            )

    def test_malformed_rules_exit_2_not_a_traceback(self):
        bad = [
            "[]",
            '{"rules": ["x"]}',
            '{"rules": [{"id": "no-check-key"}]}',
            '{"rules": [{"check": "required_text"}]}',
            '{"rules": [{"check": "title_length", "min": "5"}]}',
            '{"rules": [{"check": "required_text", "text": "a", "scope": "Text"}]}',
            '{"rules": [{"check": "links_ok", "allowed_status": "200"}]}',
            "not json",
        ]
        for content in bad:
            with self.subTest(content=content):
                self.assertEqual(self.exit_code_for(content), 2)

    def test_rules_file_with_bom_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            rules = write(
                d,
                "rules.json",
                '{"rules": [{"check": "single_h1"}]}',
                encoding="utf-8-sig",
            )
            self.assertEqual(
                rulecheck.main(
                    ["check", rules, str(EXAMPLES / "good.html"), "--offline"]
                ),
                0,
            )


class CliBehaviour(unittest.TestCase):
    def test_all_skipped_is_not_a_green_run(self):
        with tempfile.TemporaryDirectory() as d:
            rules = write(d, "rules.json", '{"rules": [{"check": "single_h1"}]}')
            self.assertEqual(
                rulecheck.main(["check", rules, str(EXAMPLES / "report.csv")]), 3
            )

    def test_unwritable_heartbeat_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            rules = write(d, "rules.json", '{"rules": [{"check": "single_h1"}]}')
            beat = str(Path(d) / "missing-dir" / "beat.json")
            code = rulecheck.main(
                ["check", rules, str(EXAMPLES / "good.html"), "--heartbeat", beat]
            )
        self.assertEqual(code, 2)

    def test_duplicate_inputs_are_counted_once(self):
        with tempfile.TemporaryDirectory() as d:
            rules = write(d, "rules.json", '{"rules": [{"check": "single_h1"}]}')
            beat = Path(d) / "beat.json"
            good = str(EXAMPLES / "good.html")
            rulecheck.main(["check", rules, good, good, "--heartbeat", str(beat)])
            self.assertEqual(json.loads(beat.read_text(encoding="utf-8"))["passed"], 1)

    def test_logged_notes_cannot_become_formulas(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "exceptions.csv"
            rulecheck.main(
                [
                    "log-exception",
                    "--log",
                    str(log),
                    "--rule",
                    "r",
                    "--note",
                    "=HYPERLINK(1)",
                ]
            )
            self.assertIn("'=HYPERLINK(1)", log.read_text(encoding="utf-8"))

    def test_log_repairs_a_file_with_no_trailing_newline(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "exceptions.csv"
            log.write_bytes(b"date,rule,note\n2026-01-01,a,b")
            rulecheck.main(
                ["log-exception", "--log", str(log), "--rule", "r2", "--note", "n2"]
            )
            lines = log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[1], "2026-01-01,a,b")


if __name__ == "__main__":
    unittest.main()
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
