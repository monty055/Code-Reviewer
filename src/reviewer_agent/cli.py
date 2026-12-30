"""Command-line entry point for the Source Code Reviewer Agent.

Example:
    python -m reviewer_agent.cli review \\
        --requirements examples/PRD_example.md \\
        --source examples/sample_app \\
        --output report.md

    python -m reviewer_agent.cli gap-analysis \\
        --requirements examples/PRD_example.md \\
        --output gap-report.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analyzer import review
from .code_scanner import scan_source
from .document_extractors import UnsupportedDocumentError, extract_text
from .gap_analysis import run_gap_analysis
from .gap_report import render_json as render_gap_json
from .gap_report import render_markdown as render_gap_markdown
from .llm_client import is_configured
from .report import render_html, render_json, render_markdown
from .requirements_parser import parse_requirements_file
from .release_gap_analyzer import analyze_release_gap
from .release_gap_report import render_json as render_release_gap_json
from .release_gap_report import render_markdown as render_release_gap_markdown
from .test_case_export import ExportDependencyError
from .test_case_export import render_csv as render_tc_csv
from .test_case_export import render_docx as render_tc_docx
from .test_case_export import render_json as render_tc_json
from .test_case_export import render_markdown as render_tc_markdown
from .test_case_export import render_pdf as render_tc_pdf
from .test_case_generator import generate_test_case_suite
from .artifact_ingest import ArtifactIngestError, ingest_path
from .requirement_gap_export import GapExportError, render_gap_excel, render_gap_pdf
from .standards_library import domain_choices
from .requirement_gap import load_sample_artifacts, load_sample_versions, run_requirement_gap_analysis
from .requirement_gap_models import ArtifactKind
from .requirement_gap_report import (
    render_benchmark_markdown,
    render_bundle_json,
    render_change_impact_markdown,
    render_cross_document_markdown,
    render_extracted_markdown,
    render_nfr_markdown,
    render_quality_markdown,
    render_readiness_markdown,
    render_standards_markdown,
    render_test_scenarios_markdown,
    render_traceability_markdown,
    render_version_markdown,
)
from .jira_integration import JiraError, create_gap_issues, jira_configured


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="reviewer_agent",
        description="Review source code against a requirements document (User Story / PRD / BRD).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    review_parser = sub.add_parser("review", help="Run a full review and generate a report.")
    review_parser.add_argument(
        "--requirements", "-r", required=True, help="Path to the requirements document (Markdown/text)."
    )
    review_parser.add_argument(
        "--source", "-s", required=True, help="Path to the source code directory (or a single file)."
    )
    review_parser.add_argument(
        "--output", "-o", default=None, help="Path to write the report to. Defaults to stdout."
    )
    review_parser.add_argument(
        "--format",
        "-f",
        choices=["markdown", "json", "html"],
        default="markdown",
        help="Output format. 'html' produces a standalone Requirement Compliance Index (RCI) "
        "report in plain English, viewable directly in a browser.",
    )
    review_parser.add_argument(
        "--top-k", type=int, default=5, help="Max number of source files matched per feature (default: 5)."
    )
    review_parser.add_argument(
        "--min-score", type=float, default=0.02, help="Minimum keyword-overlap score for a file match (default: 0.02)."
    )
    review_parser.add_argument(
        "--use-llm",
        action="store_true",
        help="Use an LLM (requires OPENAI_API_KEY) for higher-quality criterion analysis; "
        "falls back to heuristics if unavailable.",
    )
    review_parser.add_argument(
        "--fail-below",
        type=float,
        default=None,
        help="Exit with a non-zero status if overall coverage is below this fraction (e.g. 0.8).",
    )

    gap_parser = sub.add_parser(
        "gap-analysis",
        help="Analyze a requirements document for user-story gaps, design gaps, and the "
        "mandatory information needed to generate test cases with test data.",
    )
    gap_parser.add_argument(
        "--requirements", "-r", required=True, help="Path to the requirements document (Markdown/text)."
    )
    gap_parser.add_argument(
        "--output", "-o", default=None, help="Path to write the report to. Defaults to stdout."
    )
    gap_parser.add_argument(
        "--format",
        "-f",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format (default: markdown).",
    )
    gap_parser.add_argument(
        "--fail-below",
        type=float,
        default=None,
        help="Exit with a non-zero status if the overall test-data readiness score is below "
        "this fraction (e.g. 0.8) -- useful in CI to gate on requirements quality.",
    )

    tc_parser = sub.add_parser(
        "generate-test-cases",
        help="Generate draft test cases (with test data) from a requirements document's gap analysis.",
    )
    tc_parser.add_argument(
        "--requirements", "-r", required=True, help="Path to the requirements document (Markdown/text)."
    )
    tc_parser.add_argument(
        "--output", "-o", default=None, help="Path to write the report to. Defaults to stdout (not valid for docx/pdf)."
    )
    tc_parser.add_argument(
        "--format",
        "-f",
        choices=["markdown", "json", "csv", "docx", "pdf"],
        default="markdown",
        help="Output format (default: markdown). 'docx' requires the 'docs' extra, 'pdf' requires the 'export' extra.",
    )

    release_gap_parser = sub.add_parser(
        "release-gap-analysis",
        help="Compare same-release User Stories with Development Release Notes.",
    )
    release_gap_parser.add_argument(
        "--user-stories",
        required=True,
        help="Path to the release's User Stories document.",
    )
    release_gap_parser.add_argument(
        "--release-notes",
        required=True,
        help="Path to the same release's Development Release Notes.",
    )
    release_gap_parser.add_argument(
        "--output", "-o", default=None, help="Path to write the report to. Defaults to stdout."
    )
    release_gap_parser.add_argument(
        "--format",
        "-f",
        choices=["markdown", "json"],
        default="markdown",
        help="Output format (default: markdown).",
    )

    gap_docs_parser = sub.add_parser(
        "requirement-gaps",
        help="Compare BRD, FSD, user stories, designs, and logic sheets against the standards library.",
    )
    gap_docs_parser.add_argument("--brd", action="append", default=[], help="BRD file (.md/.txt/.docx/.pdf). Repeatable.")
    gap_docs_parser.add_argument("--fsd", action="append", default=[], help="FSD file (.md/.txt/.docx/.pdf). Repeatable.")
    gap_docs_parser.add_argument(
        "--stories", action="append", default=[], help="User-story file (.md/.txt/.docx/.pdf). Repeatable."
    )
    gap_docs_parser.add_argument(
        "--design",
        action="append",
        default=[],
        help="Design upload: PDF, PNG/JPG, text, or JSON export. Repeatable. No Figma token required.",
    )
    gap_docs_parser.add_argument(
        "--logic",
        action="append",
        default=[],
        help="Logic sheet (.csv or .xlsx), read as structured rules. Repeatable.",
    )
    gap_docs_parser.add_argument(
        "--figma-url",
        default=None,
        help="Optional Figma file URL. Used only when FIGMA_ACCESS_TOKEN or FIGMA_TOKEN is already set.",
    )
    gap_docs_parser.add_argument(
        "--domain",
        default="bfs",
        choices=[domain_id for domain_id, _label in domain_choices()],
        help="Domain from the standards library (default: bfs).",
    )
    gap_docs_parser.add_argument(
        "--framework",
        action="append",
        default=[],
        help="Framework id to assess. Repeatable. Defaults to the domain's core frameworks.",
    )
    gap_docs_parser.add_argument(
        "--sample",
        action="store_true",
        help="Load the bundled requirement-gap sample set.",
    )
    gap_docs_parser.add_argument("--older", default=None, help="Older version of a document to compare.")
    gap_docs_parser.add_argument("--newer", default=None, help="Newer version of the same document.")
    gap_docs_parser.add_argument(
        "--version-kind",
        default="brd",
        choices=["brd", "fsd", "user_stories", "design", "logic_sheet"],
        help="Document type for --older/--newer (default: brd).",
    )
    gap_docs_parser.add_argument(
        "--sample-versions",
        action="store_true",
        help="Compare the bundled older and newer BRD samples.",
    )
    gap_docs_parser.add_argument(
        "--use-llm",
        action="store_true",
        help="If an API key is configured, assess each standards entry with the LLM. Test scenarios also use the LLM when a key is configured. Falls back to heuristics.",
    )
    gap_docs_parser.add_argument(
        "--format",
        "-f",
        choices=["markdown", "json", "xlsx", "pdf"],
        default="markdown",
        help="Output format (default: markdown). xlsx and pdf need --output-dir.",
    )
    gap_docs_parser.add_argument(
        "--output-dir",
        "-o",
        default=None,
        help="Directory for the gap reports, Excel workbook, and PDF. Defaults to stdout.",
    )
    gap_docs_parser.add_argument("--jira-project", default=None, help="Import user stories from this Jira project key.")
    gap_docs_parser.add_argument("--jira-jql", default=None, help="Import user stories with this Jira JQL query.")
    gap_docs_parser.add_argument(
        "--project-name",
        default="default",
        help="Project name used when saving this run for historical benchmarking.",
    )
    gap_docs_parser.add_argument(
        "--history-dir",
        default=None,
        help="Directory for saved analysis runs. Defaults to REVIEWER_HISTORY_DIR or .requirement-gap-history.",
    )
    gap_docs_parser.add_argument(
        "--create-jira-issues",
        action="store_true",
        help="Create a Jira issue for each document-gap finding. Requires Jira credentials and --jira-project.",
    )

    serve_parser = sub.add_parser("serve", help="Launch the web UI for interactive code reviews.")
    serve_parser.add_argument("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1).")
    serve_parser.add_argument("--port", type=int, default=5000, help="Port to bind (default: 5000).")
    serve_parser.add_argument("--debug", action="store_true", help="Run Flask in debug/reload mode.")

    return parser


def run_serve(args: argparse.Namespace) -> int:
    try:
        from .webapp import create_app
    except ImportError:
        print(
            "error: the web UI requires Flask. Install it with: pip install -e \".[web]\"",
            file=sys.stderr,
        )
        return 2

    app = create_app()
    print(f"Serving Source Code Reviewer UI on http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=args.debug)
    return 0


def run_review(args: argparse.Namespace) -> int:
    req_path = Path(args.requirements)
    if not req_path.exists():
        print(f"error: requirements file not found: {req_path}", file=sys.stderr)
        return 2

    src_path = Path(args.source)
    if not src_path.exists():
        print(f"error: source path not found: {src_path}", file=sys.stderr)
        return 2

    try:
        features = parse_requirements_file(str(req_path))
    except UnsupportedDocumentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not features:
        print("error: no features/user-stories could be parsed from the requirements document", file=sys.stderr)
        return 2

    files = scan_source(str(src_path))
    if not files:
        print("warning: no source files were found to review", file=sys.stderr)

    if args.use_llm and not is_configured():
        print(
            "warning: --use-llm was set but no API key is configured "
            "(set OPENAI_API_KEY); falling back to heuristic analysis.",
            file=sys.stderr,
        )

    report = review(
        features=features,
        files=files,
        requirements_source=str(req_path),
        codebase_source=str(src_path),
        top_k=args.top_k,
        min_score=args.min_score,
        use_llm=args.use_llm,
    )

    if args.format == "json":
        rendered = render_json(report)
    elif args.format == "html":
        rendered = render_html(report)
    else:
        rendered = render_markdown(report)

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(rendered)

    if args.fail_below is not None and report.overall_coverage < args.fail_below:
        print(
            f"error: overall coverage {report.overall_coverage:.0%} is below threshold "
            f"{args.fail_below:.0%}",
            file=sys.stderr,
        )
        return 1

    return 0


def run_gap_analysis_command(args: argparse.Namespace) -> int:
    req_path = Path(args.requirements)
    if not req_path.exists():
        print(f"error: requirements file not found: {req_path}", file=sys.stderr)
        return 2

    try:
        features = parse_requirements_file(str(req_path))
    except UnsupportedDocumentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not features:
        print("error: no features/user-stories could be parsed from the requirements document", file=sys.stderr)
        return 2

    report = run_gap_analysis(features, requirements_source=str(req_path))

    rendered = render_gap_json(report) if args.format == "json" else render_gap_markdown(report)

    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(rendered)

    if args.fail_below is not None and report.overall_readiness_score < args.fail_below:
        print(
            f"error: overall test-data readiness {report.overall_readiness_score:.0%} is below "
            f"threshold {args.fail_below:.0%}",
            file=sys.stderr,
        )
        return 1

    return 0


_TC_BINARY_FORMATS = {"docx", "pdf"}
_TC_RENDERERS = {
    "markdown": render_tc_markdown,
    "json": render_tc_json,
    "csv": render_tc_csv,
    "docx": render_tc_docx,
    "pdf": render_tc_pdf,
}


def run_generate_test_cases(args: argparse.Namespace) -> int:
    req_path = Path(args.requirements)
    if not req_path.exists():
        print(f"error: requirements file not found: {req_path}", file=sys.stderr)
        return 2

    try:
        features = parse_requirements_file(str(req_path))
    except UnsupportedDocumentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not features:
        print("error: no features/user-stories could be parsed from the requirements document", file=sys.stderr)
        return 2

    if args.format in _TC_BINARY_FORMATS and not args.output:
        print(f"error: --output is required when --format is '{args.format}'", file=sys.stderr)
        return 2

    gap_report = run_gap_analysis(features, requirements_source=str(req_path))
    suite = generate_test_case_suite(gap_report)

    try:
        rendered = _TC_RENDERERS[args.format](suite)
    except ExportDependencyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.output:
        mode = "wb" if args.format in _TC_BINARY_FORMATS else "w"
        if mode == "wb":
            Path(args.output).write_bytes(rendered)
        else:
            Path(args.output).write_text(rendered, encoding="utf-8")
        print(f"Test cases written to {args.output}")
    else:
        print(rendered)

    return 0


def run_release_gap_analysis(args: argparse.Namespace) -> int:
    story_path = Path(args.user_stories)
    notes_path = Path(args.release_notes)
    for label, path in (("User Stories", story_path), ("Development Release Notes", notes_path)):
        if not path.exists():
            print(f"error: {label} file not found: {path}", file=sys.stderr)
            return 2

    try:
        story_text = extract_text(story_path.name, story_path.read_bytes())
        notes_text = extract_text(notes_path.name, notes_path.read_bytes())
    except UnsupportedDocumentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = analyze_release_gap(
        story_text,
        notes_text,
        user_stories_source=str(story_path),
        development_release_notes_source=str(notes_path),
    )
    rendered = (
        render_release_gap_json(report)
        if args.format == "json"
        else render_release_gap_markdown(report)
    )
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
        print(f"Report written to {args.output}")
    else:
        print(rendered)

    return 0 if report.comparison_completed else 1


def run_requirement_gaps_command(args: argparse.Namespace) -> int:
    examples_root = Path(__file__).resolve().parent.parent.parent / "examples"
    artifacts = []
    older_version = None
    newer_version = None
    try:
        if args.sample:
            artifacts.extend(load_sample_artifacts(examples_root))
        for kind, paths in (
            (ArtifactKind.BRD, args.brd),
            (ArtifactKind.FSD, args.fsd),
            (ArtifactKind.USER_STORIES, args.stories),
            (ArtifactKind.DESIGN, args.design),
            (ArtifactKind.LOGIC_SHEET, args.logic),
        ):
            for path in paths:
                artifacts.append(ingest_path(kind, path))
        if args.sample_versions:
            older_version, newer_version = load_sample_versions(examples_root)
        elif args.older or args.newer:
            if not args.older or not args.newer:
                raise ArtifactIngestError("Provide both --older and --newer to compare document versions.")
            version_kind = ArtifactKind(args.version_kind)
            older_version = ingest_path(version_kind, args.older)
            newer_version = ingest_path(version_kind, args.newer)
        bundle = run_requirement_gap_analysis(
            artifacts,
            domain_id=args.domain,
            use_llm=args.use_llm,
            figma_url=args.figma_url,
            older_version=older_version,
            newer_version=newer_version,
            framework_ids=args.framework,
            jira_project=args.jira_project,
            jira_jql=args.jira_jql,
            project_name=args.project_name,
            history_dir=args.history_dir,
        )
        if args.create_jira_issues:
            if not jira_configured():
                raise ArtifactIngestError(
                    "Jira is not configured. Set JIRA_URL, JIRA_EMAIL, and JIRA_API_TOKEN. File upload still works."
                )
            created = create_gap_issues(bundle, project=args.jira_project or "")
            print(f"Created {len(created)} Jira issue(s): {', '.join(item['key'] for item in created)}")
    except (ArtifactIngestError, ValueError, JiraError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    extracted = render_extracted_markdown(bundle)
    version_md = render_version_markdown(bundle.version_comparison) if bundle.version_comparison else ""
    if args.format == "json":
        rendered_one = render_bundle_json(bundle)
        rendered_two = None
    else:
        rendered_one = render_cross_document_markdown(bundle.cross_document)
        rendered_two = render_standards_markdown(bundle.standards)

    if args.format in {"xlsx", "pdf"} and not args.output_dir:
        print("error: --format xlsx and --format pdf require --output-dir.", file=sys.stderr)
        return 2

    if args.output_dir:
        out = Path(args.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        if args.format in {"xlsx", "pdf"}:
            try:
                payload = render_gap_excel(bundle) if args.format == "xlsx" else render_gap_pdf(bundle)
            except GapExportError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            target = out / ("requirement-gaps.xlsx" if args.format == "xlsx" else "requirement-gaps.pdf")
            target.write_bytes(payload)
            print(f"Report written to {target}")
            return 0
        if args.format == "json":
            target = out / "requirement-gaps.json"
            target.write_text(rendered_one, encoding="utf-8")
            print(f"Report written to {target}")
        else:
            first = out / "report-1-document-gaps.md"
            second = out / "report-2-standards-readiness.md"
            extracted_path = out / "extracted-requirements.md"
            first.write_text(rendered_one, encoding="utf-8")
            second.write_text(rendered_two or "", encoding="utf-8")
            extracted_path.write_text(extracted, encoding="utf-8")
            extra_reports = []
            if bundle.quality:
                quality_path = out / "quality-scores.md"
                quality_path.write_text(render_quality_markdown(bundle.quality), encoding="utf-8")
                extra_reports.append(quality_path)
            if bundle.test_scenarios:
                scenario_path = out / "test-scenarios.md"
                scenario_path.write_text(render_test_scenarios_markdown(bundle.test_scenarios), encoding="utf-8")
                extra_reports.append(scenario_path)
            if bundle.traceability:
                matrix_path = out / "traceability-matrix.md"
                matrix_path.write_text(render_traceability_markdown(bundle.traceability), encoding="utf-8")
                extra_reports.append(matrix_path)
            if bundle.nfr:
                nfr_path = out / "nfr-report.md"
                nfr_path.write_text(render_nfr_markdown(bundle.nfr), encoding="utf-8")
                extra_reports.append(nfr_path)
            if bundle.change_impact:
                impact_path = out / "change-impact.md"
                impact_path.write_text(render_change_impact_markdown(bundle.change_impact), encoding="utf-8")
                extra_reports.append(impact_path)
            if bundle.benchmark:
                benchmark_path = out / "benchmark.md"
                benchmark_path.write_text(render_benchmark_markdown(bundle.benchmark), encoding="utf-8")
                extra_reports.append(benchmark_path)
            if bundle.readiness:
                readiness_path = out / "release-readiness.md"
                readiness_path.write_text(render_readiness_markdown(bundle.readiness), encoding="utf-8")
                extra_reports.append(readiness_path)
            try:
                (out / "requirement-gaps.xlsx").write_bytes(render_gap_excel(bundle))
                (out / "requirement-gaps.pdf").write_bytes(render_gap_pdf(bundle))
            except GapExportError as exc:
                print(f"warning: {exc}", file=sys.stderr)
            print(f"Reports written to {first}, {second}, and {extracted_path}")
            for path in extra_reports:
                print(f"Report written to {path}")
            if version_md:
                version_path = out / "version-comparison.md"
                version_path.write_text(version_md, encoding="utf-8")
                print(f"Version comparison written to {version_path}")
    else:
        if args.format == "json":
            print(rendered_one)
        else:
            print(extracted)
            print(rendered_one)
            print(rendered_two)
            if bundle.quality:
                print(render_quality_markdown(bundle.quality))
            if bundle.test_scenarios:
                print(render_test_scenarios_markdown(bundle.test_scenarios))
            if bundle.traceability:
                print(render_traceability_markdown(bundle.traceability))
            if bundle.nfr:
                print(render_nfr_markdown(bundle.nfr))
            if bundle.change_impact:
                print(render_change_impact_markdown(bundle.change_impact))
            if bundle.benchmark:
                print(render_benchmark_markdown(bundle.benchmark))
            if bundle.readiness:
                print(render_readiness_markdown(bundle.readiness))
            if version_md:
                print(version_md)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "review":
        return run_review(args)
    if args.command == "gap-analysis":
        return run_gap_analysis_command(args)
    if args.command == "generate-test-cases":
        return run_generate_test_cases(args)
    if args.command == "release-gap-analysis":
        return run_release_gap_analysis(args)
    if args.command == "requirement-gaps":
        return run_requirement_gaps_command(args)
    if args.command == "serve":
        return run_serve(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
