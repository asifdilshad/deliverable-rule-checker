# Deliverable rule checker

A small command-line tool that runs written-down rules against an SEO, AEO or GEO deliverable before a senior reviewer sees it.

It is the practical version of one idea from [AI SEO automation: start with the 70 percent of review time that is rule checking](https://asifdilshad.com/posts/ai-seo-automation): sort review work into rule checks (a right answer you can write down in advance) and judgment calls (it depends on the client), and automate the first kind only.

No dependencies, standard library only. Written for Python 3.9 or newer and tested on Python 3.14.

## What it does and does not do

- **Checks human work.** You point it at a finished page or a data export. It fails the work before review, so a reviewer does not spend time on a missing disclaimer or a broken link.
- **Read-only.** It never writes to a client's site or CMS. The only network traffic is `GET` and `HEAD` requests for link checks, and `--offline` turns those off.
- **Leaves a heartbeat.** `--heartbeat` writes a small file recording that a run happened, so a check that quietly stopped running is visible.
- **Keeps an exception log.** `log-exception` records each violation a reviewer still had to send back. A request that keeps recurring becomes a new rule.
- **Does not judge.** It cannot tell you whether a title is good, only whether it is the right length. Judgment stays with a person.

## Quick start

```bash
git clone https://github.com/asifdilshad/deliverable-rule-checker.git
cd deliverable-rule-checker

# A page that passes
python rulecheck.py check examples/rules.json examples/good.html --offline

# A page that fails, with the reasons
python rulecheck.py check examples/rules.json examples/bad.html --offline

# A data export
python rulecheck.py check examples/csv-rules.json examples/report.csv
```

Output for `examples/bad.html`:

```
examples/bad.html
  [FAIL] title-length: title length 5 is below the minimum of 25
  [FAIL] meta-description-length: no meta description
  [FAIL] one-h1: 2 h1 element(s), expected 1
  [FAIL] template-version: template version v2, expected v3
  [FAIL] disclaimer: missing: Results vary by site
  [FAIL] no-placeholders: found: lorem ipsum; TODO; [client name]
  [FAIL] schema-parses: block 1: Expecting value: line 1 column 45 (char 44)
  [SKIP] links-respond: offline mode

0 passed, 7 failed, 1 skipped
```

Inputs can be local `.html` or `.csv` files, or `http(s)` URLs. Pass several in one run.

Exit codes: `0` all rules passed (skips do not count as failures), `1` at least one rule failed, `2` the rules file could not be read. That makes it easy to use as a gate in a script or CI job.

## Rules file

A rules file is JSON with a list of rules. Each rule has a `check` type and an optional `id` that appears in the output.

```json
{
  "name": "Blog post pre-review",
  "rules": [
    {"id": "title-length", "check": "title_length", "min": 25, "max": 62},
    {"id": "disclaimer", "check": "required_text", "text": "Results vary by site"},
    {"id": "links-respond", "check": "links_ok", "timeout": 10}
  ]
}
```

| Check | Input | What it verifies | Options |
| --- | --- | --- | --- |
| `title_length` | HTML | `<title>` length in characters | `min`, `max` |
| `meta_description_length` | HTML | Meta description exists and its length | `min`, `max` |
| `single_h1` | HTML | Exactly one `<h1>` | |
| `required_text` | HTML | Every listed string appears | `text` (string or list), `scope` (`text` or `html`), `case_sensitive` |
| `forbidden_text` | HTML | None of the listed strings appear | same as above |
| `template_version` | HTML | A `template-version` marker matches | `expected`. Marker is `<meta name="template-version" content="v3">` or `<!-- template-version: v3 -->` |
| `jsonld_valid` | HTML | Every JSON-LD block parses | `required` (default `true`) |
| `links_ok` | HTML | Every `http(s)` link returns an allowed status | `timeout`, `allowed_status` |
| `csv_required_columns` | CSV | Named columns exist | `columns` |
| `csv_range` | CSV | Every value in a column is a number within range | `column`, `min`, `max` |

A check run against the wrong kind of input is reported as skipped, not failed. An unknown check type fails loudly, so a typo in a rules file cannot pass silently.

## Heartbeat and exception log

```bash
# Record that the run happened
python rulecheck.py check rules.json page.html --heartbeat heartbeat.json

# Record a violation a reviewer still had to send back
python rulecheck.py log-exception --log exceptions.csv --rule links-respond --note "redirect loop the check did not catch"
```

`heartbeat.json` holds the run time, the rules file, and the pass, fail and skip counts. Have something else check that it is recent, such as a weekly reminder or a monitoring job. `exceptions.csv` has the columns `date`, `rule` and `note`. Review it every few weeks, and turn requests that keep coming back into new rules.

## Tests

```bash
python -m unittest discover -s tests
```

Link checks are tested with the network mocked. The tests cover each check, the CSV checks, exit codes, the heartbeat and the exception log.

## Limits

- Text checks match plain strings, not meaning. They find a missing disclaimer, not a badly worded one.
- Link checks follow redirects and count the final status. They do not test that a destination page is the right one.
- Pages that need JavaScript to render are checked as served, without running scripts.

## License

MIT. See [LICENSE](LICENSE).

## Author

[Asif Dilshad](https://asifdilshad.com), SEO & AEO / GEO operations and fulfillment consultant for agencies.
