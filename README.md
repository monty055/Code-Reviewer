# Code-Reviewer — Source Code Reviewer Agent

A source-code reviewer agent that compares a codebase against a requirements
document (User Story / PRD / BRD) and produces a **detailed report** listing,
for every feature, each of its acceptance criteria and whether the source
code satisfies it — with supporting evidence (matched files and line
numbers).

## Why

Manually cross-checking "did we actually build what the PRD asked for?" is
slow and error-prone. This tool automates the first pass: it parses your
requirements doc into features + acceptance criteria, finds the source files
most likely to implement each feature, and scores each criterion as:

| Status | Meaning |
|---|---|
| ✅ Met | Strong evidence the criterion is implemented |
| 🟡 Partially Met | Some evidence found, but not conclusive |
| ❌ Not Met | No evidence found in the matched source files |
| ❓ Needs Manual Review | No relevant source files were found at all |

The output is meant to be a **starting point for a human reviewer**, not a
final verdict — see [Limitations](#limitations) below.

## How it works

1. **Parse requirements** (`requirements_parser.py`) — reads a Markdown/text
   PRD, BRD, or user-story document and extracts a list of `Feature`s, each
   with a title, description, and a list of `AcceptanceCriterion`s. Supports
   explicit `### Acceptance Criteria` sections, `AC-1:`-style IDs, or plain
   bullet lists.
2. **Scan source code** (`code_scanner.py`) — recursively walks the source
   directory, skipping `.git`, `node_modules`, build artifacts, etc.
3. **Match features to files** (`matcher.py`) — scores every file against
   every feature using keyword overlap (identifiers, comments, filenames vs.
   feature/criteria text), returning the top-`k` candidate files per
   feature.
4. **Evaluate each acceptance criterion** (`analyzer.py`) — for every
   criterion, checks how well its keywords are covered by the matched files
   and assigns a status with a rationale and line-level evidence. Optionally
   delegates this step to an LLM (`--use-llm`, requires `OPENAI_API_KEY`) for
   higher-quality, context-aware judgements; automatically falls back to the
   heuristic if the LLM is unavailable.
5. **Render the report** (`report.py`) — Markdown (default, human-friendly)
   or JSON (machine-readable, e.g. for CI gating).

## Installation

```bash
pip install -e .
# Optional: enable LLM-assisted analysis
pip install -e ".[llm]"
# Optional: run the web UI
pip install -e ".[web]"
# Optional: read .docx/.pdf requirements docs, and export test cases to .docx
pip install -e ".[docs]"
# Optional: read .xlsx logic sheets
pip install -e ".[sheets]"
# Optional: OCR text from PNG/JPG design uploads (also install the Tesseract engine)
pip install -e ".[design]"
# Optional: export test cases to PDF and requirement-gap reports to PDF/Excel
pip install -e ".[export]"
# Optional: run the test suite
pip install -e ".[dev]"
```

Requires Python 3.10+. The core CLI tool has **zero required third-party
dependencies**; the web UI requires Flask (`pip install -e ".[web]"`).

## Web UI

For an interactive experience, launch the bundled web app:

```bash
pip install -e ".[web]"
reviewer-agent serve
# then open http://127.0.0.1:5000
```

From the UI you can:

- Paste your requirements document or upload a `.md`/`.txt` file (or click
  **Load example PRD** to try the bundled sample).
- Add one or more source-code folders and/or `.zip` archives at once (e.g. a
  separate **frontend** and **backend** folder, added side by side) &mdash;
  they're all combined into a single codebase for the review &mdash; or
  check **Use bundled example app** to try it instantly.
- Tune matching options (max files per feature, min match score, optional
  LLM-assisted analysis if `OPENAI_API_KEY` is configured on the server).
- Click **Run Review** to get an interactive report: an overall coverage
  ring, expandable per-feature cards with a criteria table (status,
  confidence, rationale, evidence), and a list of source files not linked to
  any feature.
- Click **View RCI Report (HTML)** to open a standalone, plain-English
  "Requirement Compliance Index" report in a new tab (see below), or
  download the report as HTML, Markdown, or JSON.

Use `--host`/`--port`/`--debug` to customize the server, e.g.
`reviewer-agent serve --host 0.0.0.0 --port 8080`.

## CLI Usage

```bash
python -m reviewer_agent.cli review \
    --requirements path/to/PRD.md \
    --source path/to/your/codebase \
    --output report.md
```

Or, after installing, use the console script:

```bash
reviewer-agent review -r path/to/PRD.md -s path/to/your/codebase -o report.md
```

### Options

| Flag | Description |
|---|---|
| `--requirements`, `-r` | Path to the requirements document (Markdown/text). |
| `--source`, `-s` | Path to the source code directory (or a single file). |
| `--output`, `-o` | Path to write the report to. Defaults to stdout. |
| `--format`, `-f` | `markdown` (default), `json`, or `html` (a standalone "Requirement Compliance Index" report, see below). |
| `--top-k` | Max number of source files matched per feature (default: 5). |
| `--min-score` | Minimum keyword-overlap score required for a file match (default: 0.02). |
| `--use-llm` | Use an LLM (requires `OPENAI_API_KEY`) for higher-quality criterion analysis. Falls back to heuristics automatically if unavailable. |
| `--fail-below` | Exit non-zero if overall coverage is below this fraction (e.g. `0.8`) — useful in CI. |

### Try it on the bundled example

```bash
python -m reviewer_agent.cli review \
    --requirements examples/PRD_example.md \
    --source examples/sample_app
```

`examples/PRD_example.md` describes a small Task Tracker API (auth, task
creation, task completion, email notifications); `examples/sample_app/`
implements everything except the email notifications feature, so the demo
report shows a realistic mix of ✅/🟡/❌ results.

### Enabling LLM-assisted analysis

```bash
export OPENAI_API_KEY=sk-...
python -m reviewer_agent.cli review -r PRD.md -s ./src --use-llm
```

Set `REVIEWER_LLM_MODEL` to override the default model (`gpt-4o-mini`).

## The Requirement Compliance Index (RCI) HTML report

Alongside Markdown and JSON, the tool can produce a standalone, self-contained
**HTML "Requirement Compliance Index" (RCI) report** written in plain,
human-readable English -- suitable for opening directly in a browser,
printing, or sharing with non-technical stakeholders (PMs, QA, auditors).

```bash
python -m reviewer_agent.cli review -r PRD.md -s ./src -o rci-report.html --format html
```

or, in the web UI, click **View RCI Report (HTML)** / **Download HTML**
after running a review.

It includes:

- An overall **RCI score** (the percentage of acceptance criteria that are
  Met or Partially Met) with a plain-English explanation of what that means.
- A "What This Report Means" section spelling out the status legend.
- A feature-by-feature summary table with progress bars and jump links.
- Per-feature sections with a narrative paragraph (e.g. *"3 of 4 acceptance
  criteria are fully met, 1 is partially met... for an overall compliance of
  75%."*), the matched source files, and a detailed table per acceptance
  criterion (status, confidence, plain-English explanation, and evidence).
- A list of source files that weren't linked to any feature.

The HTML has no external dependencies (CSS is inlined), so the file can be
emailed, committed, or opened offline as-is.

## Supported requirements file formats

Uploaded/loaded requirements files can be:

- **Plain text / Markdown** (`.md`, `.txt`) — read natively, no extra dependencies.
- **`.docx`** — heading styles are converted to Markdown `#`/`##`/`###`, and table rows are converted to bullet lines. Requires `pip install -e ".[docs]"`.
- **`.pdf`** — text is extracted page by page. Requires `pip install -e ".[docs]"`. Scanned/image-only PDFs aren't supported (no OCR).

If you upload a file that isn't plain text/Markdown and doesn't match a supported format above (e.g. a raw Confluence/Word export saved with a non-`.docx` extension), you'll get a clear error asking you to paste the text directly or save/export it as `.md`/`.txt`/`.docx`/`.pdf` instead of silently getting a garbled/binary result.

## Requirements document format

The parser is intentionally forgiving. A typical feature looks like:

```markdown
## Task Creation

As a logged-in user, I want to create a new task with a title and optional
due date so that I can track my work.

### Acceptance Criteria

- AC-1: A task cannot be created without a title.
- AC-2: A newly created task defaults to status "pending".
```

Headings (`#`, `##`, or `###`) delimit features/user-stories. Explicit
`Acceptance Criteria` / `Definition of Done` sub-sections are recognized; if
none is present, every bullet under the feature is treated as a criterion.

## Gap Analysis + Test-Data Readiness workflow

Besides comparing requirements against code, this repo also includes a
**Gap Analysis** agent that works purely on the requirements document
itself — no source code needed. Use it to drive a workflow like:

> Requirements docs → user-story gap analysis → design gaps → gap analysis
> report → mandatory information needed to generate test cases with test
> data.

Run it with:

```bash
python -m reviewer_agent.cli gap-analysis \
    --requirements path/to/PRD.md \
    --output gap-report.md
```

or, after installing: `reviewer-agent gap-analysis -r PRD.md -o gap-report.md`.

For every feature/user story parsed from the document (see
[Requirements document format](#requirements-document-format)), it reports:

1. **User story gaps** — missing role/goal/benefit (`As a ... I want ... so
   that ...`), missing or too-terse acceptance criteria, vague/subjective
   language (e.g. "fast", "user-friendly", "TBD") that can't be objectively
   verified, and stories that only describe the happy path with no
   negative/error-handling criteria.
2. **Design gaps** — non-functional requirement categories (security &
   access control, performance & scalability, data validation & formats,
   error handling & recovery, UI/UX & accessibility, integration &
   interfaces, reliability & availability) that aren't mentioned for a
   feature, plus a **document-level** rollup of categories missing across
   the *entire* document (since NFRs are often meant to apply globally).
3. **Mandatory information for test-case generation** — for every
   acceptance criterion, the data fields/entities it implies (quoted
   literals plus known field-name keywords like `email`, `date`, `status`,
   `id`, ...) and a checklist of what's still missing before a QA engineer
   (or an LLM) could reliably turn it into test cases with concrete test
   data: example values, boundary/min-max values, expected formats, and
   whether both the valid *and* invalid cases are covered.

### Options

| Flag | Description |
|---|---|
| `--requirements`, `-r` | Path to the requirements document (Markdown/text/`.docx`/`.pdf`). |
| `--output`, `-o` | Path to write the report to. Defaults to stdout. |
| `--format`, `-f` | `markdown` (default) or `json` (machine-readable, e.g. to feed into a downstream test-case-generation agent/LLM). |
| `--fail-below` | Exit non-zero if the overall test-data readiness score is below this fraction (e.g. `0.8`) — useful in CI to gate on requirements quality before test cases are written. |

### Try it on the bundled example

```bash
python -m reviewer_agent.cli gap-analysis --requirements examples/PRD_example.md
```

### Generating draft test cases (with test data)

Once you've reviewed the gap analysis, generate draft test cases -- one (or
more, for missing valid/invalid/boundary counterparts) per acceptance
criterion, each with concrete test data where enough information is
available, or a clearly flagged "needs clarification" stub with the exact
open question otherwise:

```bash
python -m reviewer_agent.cli generate-test-cases \
    --requirements examples/PRD_example.md \
    --output test-cases.md
```

`--format` supports `markdown` (default), `json`, `csv`, `docx` (requires
the `docs` extra), and `pdf` (requires the `export` extra) — `--output` is
required for the binary `docx`/`pdf` formats. Each generated test case
includes preconditions, numbered steps, a test-data table, the expected
result, a type (`Positive` / `Negative` / `Boundary`), a priority, and,
when applicable, the specific open questions blocking automation.

### Web UI: upload any doc, analyze gaps, export test cases

The web UI (`reviewer-agent serve`, see [Web UI](#web-ui) above) has a
dedicated **"Gap Analysis & Test Cases"** tab alongside the code-review
tab. From there you can:

- **Upload** a requirements document in any supported format (`.docx`,
  `.pdf`, `.md`, `.txt`) or paste it directly — no source code required.
- Click **Run Gap Analysis** to see, per feature: user-story gaps, design
  gaps, and a per-criterion breakdown of the data fields and mandatory
  missing information needed for test-case generation (with a
  document-level rollup of NFR categories missing entirely). Download the
  gap report as Markdown or JSON.
- Click **Generate Test Cases** to see the drafted test cases (with test
  data, type, priority, and readiness status) in a table, then **export
  them as Markdown, JSON, CSV, Word (.docx), or PDF** with one click.

### Suggested end-to-end flow

1. Drop your PRD/BRD/user-story doc in as-is (`.md`, `.txt`, `.docx`, or
   `.pdf`) — no reformatting needed, the parser (`requirements_parser.py`)
   is forgiving about structure. Use the CLI or the web UI's "Gap Analysis
   & Test Cases" tab.
2. Run gap analysis and share the report with the requirements author/BA to
   close the high-severity gaps (missing acceptance criteria, happy-path-only
   stories, undocumented NFR categories).
3. Once gaps are closed, generate test cases and export them to whichever
   format your QA process needs (CSV for a test-management tool import,
   `.docx`/PDF for a shareable document, JSON for a downstream automation
   pipeline). Criteria still missing mandatory info produce clearly flagged
   stub test cases instead of guessed test data, so nothing masquerades as
   ready when it isn't.
4. Optionally also run `review --source ./src` once the code exists, to
   check the acceptance criteria are actually implemented (see
   [CLI Usage](#cli-usage) above).

## Release Notes Gap Analyzer

The `release-gap-analysis` workflow compares two—and only two—documents:
User Stories for one release and the Development Release Notes for that same
release. It validates both release identifiers before comparison and stops
without findings when they do not match.

```bash
reviewer-agent release-gap-analysis \
    --user-stories examples/release_24_user_stories.md \
    --release-notes examples/release_24_development_notes.md \
    --output release-gap-report.md
```

Use `--format json` for machine-readable output. The report classifies each
explicit User Story fact as Covered, Partially Covered, Missing,
Contradictory, or Needs Clarification and quotes evidence from both inputs.
Missing note evidence is always reported as “Not found in the provided
Development Release Notes.” It does not infer undocumented dependencies,
limitations, functionality, or root causes.

The web UI includes a **Release Notes Gap Analyzer** tab with separate paste
and upload inputs for both documents, release-scope validation, an
evidence-backed findings table, and Markdown/JSON downloads.

## Requirement Gap Analysis (multiple documents)

This is a separate flow from the single-document gap analysis above. Upload a
BRD, FSD, user stories, design files, and logic sheets, choose a domain, and
get two reports:

1. **Gaps among the uploaded documents** — missing coverage (a requirement
   mentioned in one document but missing in another), inconsistencies,
   contradictory statements, duplicate requirements, and missing sections
   expected for that document type. Each finding cites the source documents.
2. **Standards readiness assessment** for the domain and frameworks selected
   for the run. The checklist is the controlled library in
   `src/reviewer_agent/standards_library/`. Each entry has an ID, framework
   and version, reference, paraphrased requirement, applicability, and source
   link. The report is not a compliance certification. Applicable frameworks
   are assessed only when selected.

Report 1 classifies gaps as Missing, Partial, Ambiguous, or Conflicting.
Duplicate requirements and missing sections stay in that same report.
Each finding cites the source document and a page, section, sheet and row,
or design frame.

The run also shows the requirements extracted automatically from every
upload. You can mark two uploads as an older and a newer version of the same
document and see added, removed, and changed requirements. The older upload
is used for that comparison. Gap and standards checks use the current
documents, including the newer version. Excel and PDF downloads contain the
same gap report.

V1.1 adds four results to the same Requirement Gap Analysis run:

1. **Requirement quality scores.** Each extracted requirement or logic rule
   is scored from 0 to 100 for clarity, testability, completeness, atomicity,
   and consistency, plus an overall score. Each score lists the reasons that
   raised or lowered it, such as vague wording, a missing measurable
   condition, or a conflict already found in the uploaded set.
2. **Draft test scenarios.** Scenarios are drafted from the extracted
   requirements and from missing, partial, and conflicting gaps. When no LLM
   key is configured, generation is heuristic and includes positive,
   negative, boundary, and gap scenarios. When `OPENAI_API_KEY` or
   `REVIEWER_LLM_API_KEY` is configured, the model drafts the scenarios.
   Invalid model answers are dropped and the heuristic drafts are kept.
3. **Requirement traceability matrix.** Each row is one requirement, with
   its source document and whether it appears in the BRD, FSD, user stories,
   design, logic sheet, and drafted test scenarios. The matrix is shown in
   the UI and included in the Excel and PDF exports.
4. **Security and NFR gap analysis.** A separate report covers security,
   performance and scalability, availability and reliability, accessibility,
   usability, browser and device compatibility, backup and disaster
   recovery, data privacy, logging and monitoring, and maintainability.
   Each category is marked covered, partial, or missing, with evidence,
   document references, flags for vague or unmeasurable statements, and a
   recommendation. Non-functional statements are collected with the V1 NFR
   extractor.

The CLI writes `quality-scores.md`, `test-scenarios.md`,
`traceability-matrix.md`, and `nfr-report.md` next to the V1 reports.

V2 adds four results to the same Requirement Gap Analysis run:

1. **Jira integration.** Import user stories from a Jira project or JQL as a
   user-stories artifact, and optionally create Jira issues for document-gap
   findings. The Jira URL, email, and API token are read from `JIRA_URL`,
   `JIRA_EMAIL`, and `JIRA_API_TOKEN`, or from the settings form. The token
   is kept in process memory and is never written to logs, saved runs, or
   API responses. When Jira is not configured, the UI shows a clear message
   and file upload still works.
2. **Change impact analysis.** When an older and a newer document version
   are marked, each added, removed, or changed requirement lists the related
   requirements, documents, design frames, logic rules, test scenarios, and
   traceability rows, using the traceability matrix.
3. **Historical project benchmarking.** Each analysis run is saved locally
   under `.requirement-gap-history/` (or `REVIEWER_HISTORY_DIR`). A new run
   is compared with earlier runs for the same project name on gap counts,
   quality scores, standards readiness, and NFR coverage, with trends.
4. **Release readiness dashboard.** One view combines open gaps by severity,
   standards readiness, NFR coverage, quality scores, and traceability
   coverage into a readiness status and lists the blocking items. This is a
   readiness assessment, not a certification.

The CLI also writes `change-impact.md`, `benchmark.md`, and
`release-readiness.md`.

Report 1 needs at least two artifacts. Report 2 can run on whatever set was
uploaded.

### Standards library

| Framework | Version | ID | Domains | Checks |
|---|---|---|---|---|
| PCI DSS | 4.0.1 | `pci-dss` | BFS, Retail | 13 |
| ISO/IEC 27001 | 2022 | `iso-27001` | BFS, Insurance | 12 |
| RBI Digital Payment Security Controls | 2026 (updated 1 October 2026) | `rbi-dpsc` | BFS | 14 |
| IRDAI Information and Cyber Security Guidelines | 2.0 (April 2026) | `irdai-ics` | Insurance | 13 |
| IRDAI Master Circular on Protection of Policyholders' Interests | 2024 | `irdai-pphi` | Insurance | 14 |
| OWASP Top 10 | 2025 | `owasp-top-10` | Retail, CMS | 10 |
| Digital Personal Data Protection Act | 2023 | `dpdp` | Retail | 12 |
| GAMP 5 | Second Edition | `gamp-5` | Life Science | 13 |
| 21 CFR Part 11 | current eCFR | `cfr-part-11` | Life Science | 12 |
| EU GMP Annex 11 | Revision 1 (January 2011) | `eu-gmp-annex-11` | Life Science | 13 |
| ALCOA+ | MHRA GxP data integrity guidance, March 2018 | `alcoa-plus` | Life Science | 9 |
| OWASP ASVS | 5.0.0 | `owasp-asvs` | CMS | 16 |
| WCAG 2.2 | 2.2 | `wcag-22` | CMS | 13 |
| Core Web Vitals | current web.dev guidance | `core-web-vitals` | CMS | 3 |

Each framework is stored once in `standards_library/frameworks/`, so a
framework shared by several domains has the same checks everywhere. The web UI
can browse the library. See `standards_library/README.md` to add a domain or
framework.

### What each upload accepts

- **BRD, FSD, user stories:** `.md`, `.txt`, `.docx`, `.pdf`. Headings,
  requirement IDs (such as `BR-101`), bullets, numbered lists, and DOCX or
  Markdown tables are recognized. Background sections such as introductions,
  glossaries, and revision history are skipped.
- **Design files:** PDF, PNG/JPG, plain text, or a JSON export. Visible text
  and labels are extracted from the upload. A Figma URL is optional and is
  used only when `FIGMA_ACCESS_TOKEN` or `FIGMA_TOKEN` is already configured.
  Uploads work without a token. PNG/JPG text extraction needs the `design`
  extra and the Tesseract OCR engine.
- **Logic sheets:** `.csv` and `.xlsx`, read as structured rules (columns
  such as rule id, field, condition, and outcome), not as Markdown.

```bash
pip install -e ".[web,docs,sheets,design,export]"
reviewer-agent serve
```

In the web UI, open **Requirement Gap Analysis**, click **Load sample set**,
optionally click **Load sample versions**, choose a domain, and run the
analysis. To import Jira stories, configure Jira and click **Import Jira
user stories**, or pass `--jira-project` / `--jira-jql` on the CLI.

CLI:

```bash
reviewer-agent requirement-gaps --sample --sample-versions --domain bfs --output-dir ./gap-out
```

```bash
reviewer-agent requirement-gaps \
    --brd brd.md --fsd fsd.md --stories stories.md \
    --design design_export.json --logic logic_sheet.xlsx \
    --older brd_v1.md --newer brd.md --version-kind brd \
    --domain bfs --framework iso-27001 --framework pci-dss --output-dir ./gap-out
```

`--sample` loads `brd.md`, `fsd.md`, `user_stories.md`, `design_export.json`,
and `logic_sheet.csv` from `examples/requirement_gap/`. `--sample-versions`
compares `brd_v1.md` with `brd.md`. The same folder also has `design_notes.txt`,
`design_screen.png`, and `logic_sheet.xlsx` for a manual upload. The sample
pack is a small retail-banking set with intentional gaps: a duplicated
password rule, a daily-limit conflict, a missing email notification, a design
label that the stories never mention, and BRD sections that the sample BRD
leaves out.

The output directory also receives `requirement-gaps.xlsx` and
`requirement-gaps.pdf`. Mark two uploads with `--older` and `--newer` to
list added, removed, and changed requirements.

### Optional LLM assessment

With `--use-llm` (or the checkbox in the UI), the `llm` extra, and an API key,
the extracted requirements are sent in chunks to the configured model, which
assesses each selected standards entry. Answers count only when they name a
selected library ID and point to real extracted statements; the evidence shown
is copied from your documents. Invalid answers are dropped. At most about
190,000 characters are reviewed per run. Report 1 is always heuristic, and any
entry the LLM does not validly assess keeps its heuristic result.

### Limitations of the heuristic analysis

- Coverage between documents is measured by shared vocabulary. A requirement
  restated in different words can be reported missing, and two statements that
  share words but mean different things can look covered. The traceability
  matrix uses the same matching.
- Quality scores, heuristic test scenarios, and the NFR category report are
  wording checks. They do not execute tests or certify that a requirement is
  well written.
- LLM scenario generation needs a configured API key and the `llm` extra. If
  the model call fails, the heuristic scenarios are shown.
- Jira import uses the Jira REST search API and maps issue summaries and
  descriptions into a user-stories artifact. Custom fields and workflow
  states are not imported. Issue creation uses the Task issue type unless
  you change it, and a project that requires extra fields can reject the
  create call.
- Change impact follows the same vocabulary matching as the traceability
  matrix, so a rewritten requirement can miss a related row.
- Saved runs store metrics only. They do not keep uploaded documents or
  Jira tokens.
- The release readiness dashboard is a readiness assessment, not a
  certification or an approval to ship.
- Numeric and required/optional conflicts are found only for a few known
  constraints or between closely worded statements.
- Standards checks rely on curated phrases within a single statement. Unusual
  wording, or a control spread across several statements, is missed. A match
  shows the topic is addressed; it does not prove the control is complete.
  Negation is handled only for common exclusions such as "out of scope".
- Only some numeric thresholds are compared automatically.
- The library is a curated subset of each framework. ISO/IEC 27001 and GAMP 5
  are paywalled, so their entries are based on public summaries and tables of
  contents.
- Extraction is tuned for English documents. Complex PDF tables and
  multi-column layouts can be split incorrectly, scanned PDFs are unsupported,
  and the PDF export replaces characters outside Western European encodings.

## Running tests

```bash
pip install -e ".[dev]"
pytest
```

## Limitations

This tool uses lightweight, explainable heuristics (or an optional LLM) to
approximate whether code satisfies a requirement — it does **not** execute
the code or run your test suite. Treat every result, especially 🟡 and ❓, as
a prompt for human review rather than a certified pass/fail. It works best
as a fast first pass over large PRDs/codebases to focus reviewer attention
where it's most needed.
