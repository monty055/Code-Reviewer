"""A small web UI for the Source Code Reviewer Agent.

Run with:

    reviewer-agent serve
    # or
    python -m reviewer_agent.webapp

Then open http://127.0.0.1:5000 in a browser. You can paste/upload a
requirements document, upload one or more source-code folders and/or .zip
archives at once (e.g. a separate `frontend` and `backend` folder, reviewed
together as a single codebase) -- or use the bundled example -- and get an
interactive acceptance-criteria coverage report, downloadable as HTML,
Markdown, or JSON.
"""

from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from pathlib import Path

from flask import Flask, jsonify, request, send_file

from .analyzer import review
from .code_scanner import scan_source
from .document_extractors import UnsupportedDocumentError, extract_text, require_looks_like_text
from .gap_analysis import run_gap_analysis
from .gap_report import render_json as render_gap_json
from .gap_report import render_markdown as render_gap_markdown
from .llm_client import is_configured
from .report import render_html, render_json, render_markdown
from .requirements_parser import parse_requirements_text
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
from .artifact_ingest import ArtifactIngestError, ingest_bytes
from .design_extract import figma_token
from .requirement_gap_export import GapExportError, render_gap_excel, render_gap_pdf
from .standards_library import domain_choices, library_as_dict, load_library
from .requirement_gap import SAMPLE_FILES, load_sample_artifacts, load_sample_versions, run_requirement_gap_analysis
from .requirement_gap_models import ArtifactKind
from .requirement_gap_report import (
    benchmark_dict,
    change_impact_dict,
    nfr_dict,
    quality_dict,
    readiness_dict,
    render_benchmark_markdown,
    render_bundle_json,
    render_change_impact_markdown,
    render_cross_document_json,
    render_cross_document_markdown,
    render_extracted_markdown,
    render_nfr_markdown,
    render_quality_markdown,
    render_readiness_markdown,
    render_standards_json,
    render_standards_markdown,
    render_test_scenarios_markdown,
    render_traceability_markdown,
    render_version_markdown,
    test_scenarios_dict,
    traceability_dict,
    version_comparison_dict,
)
from .jira_integration import (
    JiraError,
    clear_runtime_settings,
    create_gap_issues,
    import_user_stories,
    jira_configured,
    jira_status,
    save_runtime_settings,
)
from .run_history import load_runs

PACKAGE_DIR = Path(__file__).parent
EXAMPLES_DIR = PACKAGE_DIR.parent.parent / "examples"

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def create_app() -> Flask:
    app = Flask(__name__, template_folder=str(PACKAGE_DIR / "templates"), static_folder=str(PACKAGE_DIR / "static"))
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

    @app.get("/")
    def index():
        from flask import render_template

        return render_template(
            "index.html",
            llm_configured=is_configured(),
            figma_configured=bool(figma_token()),
            jira_configured=jira_configured(),
            jira_status_message=jira_status()["message"],
            domains=domain_choices(),
            library_version=load_library().library_version,
        )

    @app.get("/api/status")
    def status():
        return jsonify(
            {
                "llm_configured": is_configured(),
                "figma_configured": bool(figma_token()),
                "jira": jira_status(),
            }
        )

    @app.get("/api/jira/status")
    def api_jira_status():
        return jsonify(jira_status())

    @app.post("/api/jira/settings")
    def api_jira_settings():
        payload = request.get_json(silent=True) or request.form
        try:
            status_payload = save_runtime_settings(
                payload.get("url", ""),
                payload.get("email", ""),
                payload.get("api_token", "") or payload.get("token", ""),
            )
        except JiraError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(status_payload)

    @app.post("/api/jira/settings/clear")
    def api_jira_settings_clear():
        return jsonify(clear_runtime_settings())

    @app.post("/api/jira/import")
    def api_jira_import():
        payload = request.get_json(silent=True) or request.form
        try:
            artifact = import_user_stories(
                project=(payload.get("project") or "").strip(),
                jql=(payload.get("jql") or "").strip(),
            )
        except JiraError as exc:
            return jsonify({"error": str(exc), "configured": jira_configured()}), 400
        return jsonify(
            {
                "filename": artifact.filename,
                "item_count": len(artifact.items),
                "text": artifact.text,
                "notes": artifact.notes,
            }
        )

    @app.get("/api/requirement-gaps/history")
    def api_requirement_gap_history():
        project_name = (request.args.get("project_name") or "default").strip() or "default"
        runs = load_runs(project_name)
        return jsonify(
            {
                "project_name": project_name,
                "runs": [
                    {
                        "run_id": run.run_id,
                        "saved_at": run.saved_at,
                        "domain_label": run.domain_label,
                        "metrics": {
                            "gap_count": run.metrics.gap_count,
                            "quality_average": run.metrics.quality_average,
                            "standards_readiness": run.metrics.standards_readiness,
                            "nfr_coverage": run.metrics.nfr_coverage,
                        },
                    }
                    for run in runs
                ],
            }
        )

    @app.get("/api/domains")
    def domains():
        return jsonify({"domains": [{"id": domain_id, "label": label} for domain_id, label in domain_choices()]})

    @app.get("/api/standards-library")
    def standards_library():
        return jsonify(library_as_dict())

    @app.get("/api/example/requirements")
    def example_requirements():
        path = EXAMPLES_DIR / "PRD_example.md"
        if not path.exists():
            return jsonify({"error": "bundled example not found"}), 404
        return jsonify({"text": path.read_text(encoding="utf-8")})

    @app.get("/api/example/requirement-gap")
    def example_requirement_gap():
        root = EXAMPLES_DIR / "requirement_gap"
        if not root.exists():
            return jsonify({"error": "bundled requirement-gap sample not found"}), 404
        files = [
            {"filename": filename, "kind": _sample_kind(filename)}
            for _kind, filename in SAMPLE_FILES
            if (root / filename).is_file()
        ]
        return jsonify({"files": files, "default_domain": "bfs"})

    @app.post("/api/review")
    def api_review():
        tmp_dir: str | None = None
        try:
            requirements_text = _load_requirements_text(request)
            if not requirements_text or not requirements_text.strip():
                return jsonify({"error": "No requirements document was provided."}), 400
            require_looks_like_text(requirements_text, "the requirements document")

            use_example_source = request.form.get("use_example_source") == "true"
            if use_example_source:
                source_root = str(EXAMPLES_DIR / "sample_app")
                source_label = "examples/sample_app (bundled example)"
            else:
                tmp_dir = tempfile.mkdtemp(prefix="reviewer-agent-src-")
                source_root, source_label = _materialize_uploaded_source(request, tmp_dir)
                if source_root is None:
                    return (
                        jsonify(
                            {
                                "error": "No source code was provided (upload one or more folders and/or .zip files)."
                            }
                        ),
                        400,
                    )

            top_k = _int_form(request, "top_k", default=5, min_v=1, max_v=20)
            min_score = _float_form(request, "min_score", default=0.02, min_v=0.0, max_v=1.0)
            use_llm = request.form.get("use_llm") == "true" and is_configured()

            features = parse_requirements_text(requirements_text, source_name="requirements")
            if not features:
                return jsonify({"error": "Could not parse any features/user stories from the requirements document."}), 400

            files = scan_source(source_root)

            report = review(
                features=features,
                files=files,
                requirements_source="(pasted/uploaded requirements)",
                codebase_source=source_label,
                top_k=top_k,
                min_score=min_score,
                use_llm=use_llm,
            )

            import json as _json

            return jsonify(
                {
                    "report": _json.loads(render_json(report)),
                    "markdown": render_markdown(report),
                    "html": render_html(report),
                    "file_count": len(files),
                    "feature_count": len(features),
                }
            )
        except UnsupportedDocumentError as exc:
            return jsonify({"error": str(exc)}), 400
        except zipfile.BadZipFile:
            return jsonify({"error": "The uploaded .zip file could not be read."}), 400
        except Exception as exc:  # pragma: no cover - defensive catch-all for the UI
            app.logger.exception("Review failed")
            return jsonify({"error": f"Unexpected error: {exc}"}), 500
        finally:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)

    @app.post("/api/gap-analysis")
    def api_gap_analysis():
        try:
            features = _parse_uploaded_requirements(request)
        except UnsupportedDocumentError as exc:
            return jsonify({"error": str(exc)}), 400
        except _RequirementsError as exc:
            return jsonify({"error": str(exc)}), 400

        report = run_gap_analysis(features, requirements_source="(pasted/uploaded requirements)")

        import json as _json

        return jsonify(
            {
                "report": _json.loads(render_gap_json(report)),
                "markdown": render_gap_markdown(report),
                "feature_count": len(features),
            }
        )

    @app.post("/api/release-gap-analysis")
    def api_release_gap_analysis():
        try:
            stories_text, stories_source = _load_named_document(
                request,
                file_key="user_stories_file",
                text_key="user_stories_text",
                label="User Stories",
            )
            notes_text, notes_source = _load_named_document(
                request,
                file_key="release_notes_file",
                text_key="release_notes_text",
                label="Development Release Notes",
            )
        except UnsupportedDocumentError as exc:
            return jsonify({"error": str(exc)}), 400
        except _RequirementsError as exc:
            return jsonify({"error": str(exc)}), 400

        report = analyze_release_gap(
            stories_text,
            notes_text,
            user_stories_source=stories_source,
            development_release_notes_source=notes_source,
        )

        import json as _json

        return jsonify(
            {
                "report": _json.loads(render_release_gap_json(report)),
                "markdown": render_release_gap_markdown(report),
            }
        )

    @app.post("/api/test-cases")
    def api_test_cases():
        try:
            features = _parse_uploaded_requirements(request)
        except UnsupportedDocumentError as exc:
            return jsonify({"error": str(exc)}), 400
        except _RequirementsError as exc:
            return jsonify({"error": str(exc)}), 400

        gap_report = run_gap_analysis(features, requirements_source="(pasted/uploaded requirements)")
        suite = generate_test_case_suite(gap_report)

        import json as _json

        return jsonify(
            {
                "suite": _json.loads(render_tc_json(suite)),
                "markdown": render_tc_markdown(suite),
                "feature_count": len(features),
            }
        )

    @app.post("/api/export/test-cases")
    def api_export_test_cases():
        export_format = request.form.get("format", "markdown")
        if export_format not in _TC_EXPORTERS:
            return jsonify({"error": f"Unsupported export format: {export_format}"}), 400

        try:
            features = _parse_uploaded_requirements(request)
        except UnsupportedDocumentError as exc:
            return jsonify({"error": str(exc)}), 400
        except _RequirementsError as exc:
            return jsonify({"error": str(exc)}), 400

        gap_report = run_gap_analysis(features, requirements_source="(pasted/uploaded requirements)")
        suite = generate_test_case_suite(gap_report)

        try:
            rendered = _TC_EXPORTERS[export_format](suite)
        except ExportDependencyError as exc:
            return jsonify({"error": str(exc)}), 400

        mimetype, extension, is_binary = _TC_FORMAT_META[export_format]
        payload = rendered if is_binary else rendered.encode("utf-8")
        return send_file(
            io.BytesIO(payload),
            mimetype=mimetype,
            as_attachment=True,
            download_name=f"test-cases.{extension}",
        )

    recent_runs: dict = {}

    @app.post("/api/requirement-gaps")
    def api_requirement_gaps():
        try:
            artifacts = _load_requirement_gap_artifacts(request)
            domain_id = request.form.get("domain", "bfs")
            framework_ids = request.form.getlist("framework")
            use_llm = request.form.get("use_llm") == "true"
            figma_url = (request.form.get("figma_url") or "").strip() or None
            older_version, newer_version = _load_version_pair(request)
            jira_artifact = _jira_stories_from_request(request)
            if jira_artifact is not None:
                artifacts.append(jira_artifact)
            import secrets

            run_id = secrets.token_urlsafe(16)
            bundle = run_requirement_gap_analysis(
                artifacts,
                domain_id=domain_id,
                use_llm=use_llm,
                figma_url=figma_url,
                older_version=older_version,
                newer_version=newer_version,
                framework_ids=framework_ids,
                jira_project=(request.form.get("jira_project") or "").strip() or None,
                jira_jql=(request.form.get("jira_jql") or "").strip() or None,
                project_name=(request.form.get("project_name") or "default").strip() or "default",
                run_id=run_id,
            )
        except (ArtifactIngestError, ValueError, JiraError) as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # pragma: no cover - defensive catch-all for the UI
            app.logger.exception("Requirement gap analysis failed")
            return jsonify({"error": f"Unexpected error: {exc}"}), 500

        import json as _json

        # Keep recent runs so an export matches the report on screen.
        recent_runs[run_id] = bundle
        while len(recent_runs) > 10:
            recent_runs.pop(next(iter(recent_runs)), None)

        cross = bundle.cross_document
        return jsonify(
            {
                "run_id": run_id,
                "domain_id": bundle.domain_id,
                "domain_label": bundle.domain_label,
                "analysis_mode": bundle.analysis_mode,
                "notes": bundle.notes,
                "artifact_count": len(bundle.artifacts),
                "report_1": None if cross is None else _json.loads(render_cross_document_json(cross)),
                "report_1_markdown": None if cross is None else render_cross_document_markdown(cross),
                "report_2": _json.loads(render_standards_json(bundle.standards)),
                "report_2_markdown": render_standards_markdown(bundle.standards),
                "extracted_requirements": _json.loads(render_bundle_json(bundle))["extracted_requirements"],
                "extracted_markdown": render_extracted_markdown(bundle),
                "version_comparison": None
                if bundle.version_comparison is None
                else version_comparison_dict(bundle.version_comparison),
                "version_markdown": None
                if bundle.version_comparison is None
                else render_version_markdown(bundle.version_comparison),
                "quality": None if bundle.quality is None else quality_dict(bundle.quality),
                "quality_markdown": None if bundle.quality is None else render_quality_markdown(bundle.quality),
                "test_scenarios": None if bundle.test_scenarios is None else test_scenarios_dict(bundle.test_scenarios),
                "test_scenarios_markdown": None
                if bundle.test_scenarios is None
                else render_test_scenarios_markdown(bundle.test_scenarios),
                "traceability": None if bundle.traceability is None else traceability_dict(bundle.traceability),
                "traceability_markdown": None
                if bundle.traceability is None
                else render_traceability_markdown(bundle.traceability),
                "nfr_report": None if bundle.nfr is None else nfr_dict(bundle.nfr),
                "nfr_markdown": None if bundle.nfr is None else render_nfr_markdown(bundle.nfr),
                "change_impact": None if bundle.change_impact is None else change_impact_dict(bundle.change_impact),
                "change_impact_markdown": None
                if bundle.change_impact is None
                else render_change_impact_markdown(bundle.change_impact),
                "benchmark": None if bundle.benchmark is None else benchmark_dict(bundle.benchmark),
                "benchmark_markdown": None if bundle.benchmark is None else render_benchmark_markdown(bundle.benchmark),
                "readiness": None if bundle.readiness is None else readiness_dict(bundle.readiness),
                "readiness_markdown": None if bundle.readiness is None else render_readiness_markdown(bundle.readiness),
                "project_name": bundle.project_name,
                "bundle": _json.loads(render_bundle_json(bundle)),
            }
        )

    @app.post("/api/jira/create-issues")
    def api_jira_create_issues():
        payload = request.get_json(silent=True) or request.form
        run_id = (payload.get("run_id") or "").strip()
        bundle = recent_runs.get(run_id)
        if bundle is None:
            return jsonify({"error": "Run the requirement gap analysis first, then create Jira issues."}), 400
        try:
            created = create_gap_issues(
                bundle,
                project=(payload.get("project") or "").strip(),
                issue_type=(payload.get("issue_type") or "Task").strip() or "Task",
            )
        except JiraError as exc:
            return jsonify({"error": str(exc), "configured": jira_configured()}), 400
        return jsonify({"created": created, "count": len(created)})

    @app.post("/api/requirement-gaps/export")
    def api_requirement_gaps_export():
        export_format = (request.form.get("format") or request.args.get("format") or "xlsx").lower()
        try:
            bundle = recent_runs.get(request.form.get("run_id", ""))
            if bundle is None:
                artifacts = _load_requirement_gap_artifacts(request)
                older_version, newer_version = _load_version_pair(request)
                bundle = run_requirement_gap_analysis(
                    artifacts,
                    domain_id=request.form.get("domain", "bfs"),
                    use_llm=request.form.get("use_llm") == "true",
                    figma_url=(request.form.get("figma_url") or "").strip() or None,
                    older_version=older_version,
                    newer_version=newer_version,
                    framework_ids=request.form.getlist("framework"),
                    project_name=(request.form.get("project_name") or "default").strip() or "default",
                    save_history=False,
                )
            if export_format == "pdf":
                payload = render_gap_pdf(bundle)
                mimetype = "application/pdf"
                filename = "requirement-gaps.pdf"
            elif export_format == "xlsx":
                payload = render_gap_excel(bundle)
                mimetype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                filename = "requirement-gaps.xlsx"
            else:
                return jsonify({"error": "Export format must be xlsx or pdf."}), 400
        except (ArtifactIngestError, ValueError, GapExportError) as exc:
            return jsonify({"error": str(exc)}), 400
        return send_file(io.BytesIO(payload), mimetype=mimetype, as_attachment=True, download_name=filename)

    return app


class _RequirementsError(RuntimeError):
    """Raised when no usable requirements text/features could be parsed
    from the request -- kept internal to this module and translated into a
    400 JSON response by every endpoint that shares this helper."""


def _parse_uploaded_requirements(req):
    """Shared helper for the gap-analysis/test-case endpoints: load the
    requirements text from the request (pasted or uploaded), validate it
    looks like real text, and parse it into :class:`Feature` objects."""

    requirements_text = _load_requirements_text(req)
    if not requirements_text or not requirements_text.strip():
        raise _RequirementsError("No requirements document was provided.")
    require_looks_like_text(requirements_text, "the requirements document")

    features = parse_requirements_text(requirements_text, source_name="requirements")
    if not features:
        raise _RequirementsError("Could not parse any features/user stories from the requirements document.")
    return features


_TC_EXPORTERS = {
    "markdown": render_tc_markdown,
    "json": render_tc_json,
    "csv": render_tc_csv,
    "docx": render_tc_docx,
    "pdf": render_tc_pdf,
}

# (mimetype, file extension, is_binary)
_TC_FORMAT_META = {
    "markdown": ("text/markdown", "md", False),
    "json": ("application/json", "json", False),
    "csv": ("text/csv", "csv", False),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx", True),
    "pdf": ("application/pdf", "pdf", True),
}


_SAMPLE_KIND_BY_NAME = {
    "brd.md": ArtifactKind.BRD,
    "fsd.md": ArtifactKind.FSD,
    "user_stories.md": ArtifactKind.USER_STORIES,
    "design_export.json": ArtifactKind.DESIGN,
    "design_notes.txt": ArtifactKind.DESIGN,
    "design_screen.png": ArtifactKind.DESIGN,
    "logic_sheet.csv": ArtifactKind.LOGIC_SHEET,
    "logic_sheet.xlsx": ArtifactKind.LOGIC_SHEET,
}


def _sample_kind(filename: str) -> str:
    kind = _SAMPLE_KIND_BY_NAME.get(filename)
    return kind.value if kind else ""


def _load_requirement_gap_artifacts(req):
    if req.form.get("use_sample_set") == "true":
        return load_sample_artifacts(EXAMPLES_DIR)

    artifacts = []
    uploads = (
        (ArtifactKind.BRD, "brd_file"),
        (ArtifactKind.FSD, "fsd_file"),
        (ArtifactKind.USER_STORIES, "stories_file"),
        (ArtifactKind.DESIGN, "design_file"),
        (ArtifactKind.LOGIC_SHEET, "logic_file"),
    )
    for kind, field in uploads:
        for upload in req.files.getlist(field):
            if upload and upload.filename:
                artifacts.append(ingest_bytes(kind, upload.filename, upload.read()))
    has_versions = req.form.get("use_sample_versions") == "true" or (
        req.files.get("older_file") and req.files.get("newer_file")
    )
    has_jira = bool(
        (req.form.get("jira_project") or "").strip()
        or (req.form.get("jira_jql") or "").strip()
        or (req.form.get("jira_stories_text") or "").strip()
    )
    if not artifacts and not (req.form.get("figma_url") or "").strip() and not has_versions and not has_jira:
        raise ArtifactIngestError(
            "Upload at least one artifact, load the sample set, import Jira stories, or provide a Figma URL when a token is configured."
        )
    return artifacts


def _jira_stories_from_request(req):
    text = (req.form.get("jira_stories_text") or "").strip()
    if not text:
        return None
    from .artifact_ingest import ingest_bytes

    filename = (req.form.get("jira_stories_filename") or "jira-user-stories.md").strip() or "jira-user-stories.md"
    return ingest_bytes(ArtifactKind.USER_STORIES, filename, text.encode("utf-8"))


def _load_version_pair(req):
    if req.form.get("use_sample_versions") == "true":
        return load_sample_versions(EXAMPLES_DIR)

    older = req.files.get("older_file")
    newer = req.files.get("newer_file")
    if not older or not older.filename or not newer or not newer.filename:
        if (older and older.filename) or (newer and newer.filename):
            raise ArtifactIngestError("Mark both an older version and a newer version to compare them.")
        return None, None

    kind_value = req.form.get("version_kind", "brd")
    try:
        kind = ArtifactKind(kind_value)
    except ValueError as exc:
        raise ArtifactIngestError(f"Unknown version document type '{kind_value}'.") from exc
    return (
        ingest_bytes(kind, older.filename, older.read()),
        ingest_bytes(kind, newer.filename, newer.read()),
    )


def _load_requirements_text(req) -> str:
    upload = req.files.get("requirements_file")
    if upload and upload.filename:
        return extract_text(upload.filename, upload.read())
    return req.form.get("requirements_text", "")


def _load_named_document(req, *, file_key: str, text_key: str, label: str) -> tuple[str, str]:
    upload = req.files.get(file_key)
    if upload and upload.filename:
        text = extract_text(upload.filename, upload.read())
        source = upload.filename
    else:
        text = req.form.get(text_key, "")
        source = f"(pasted {label})"
    if not text or not text.strip():
        raise _RequirementsError(f"No {label} document was provided.")
    require_looks_like_text(text, f"the {label} document")
    return text, source


def _materialize_uploaded_source(req, tmp_dir: str) -> tuple[str | None, str]:
    """Combine one or more uploaded folders and/or .zip archives (e.g. a
    separate ``frontend`` folder plus a ``backend.zip``) into a single
    temporary source tree so they can all be reviewed together.

    When more than one source is present, each is placed under its own
    top-level namespace directory (derived from the folder's own top-level
    name, or the zip's filename) so that files with the same relative path
    in different sources (e.g. two ``src/index.js``) don't collide.
    """

    zip_uploads = [f for f in req.files.getlist("source_zip") if f and f.filename]
    folder_files = [f for f in req.files.getlist("source_files") if f and f.filename]

    if not zip_uploads and not folder_files:
        return None, ""

    folder_groups = _group_folder_files_by_top_level_dir(folder_files)
    multiple_sources = (len(zip_uploads) + len(folder_groups)) > 1

    labels: list[str] = []
    used_namespaces: set[str] = set()

    for zip_upload in zip_uploads:
        with zipfile.ZipFile(io.BytesIO(zip_upload.read())) as zf:
            if multiple_sources:
                namespace = _unique_namespace(Path(zip_upload.filename).stem, used_namespaces)
                dest_dir = Path(tmp_dir) / namespace
                dest_dir.mkdir(parents=True, exist_ok=True)
                _safe_extract(zf, str(dest_dir))
            else:
                _safe_extract(zf, tmp_dir)
        labels.append(zip_upload.filename)

    for top_level_name, files in folder_groups.items():
        for f in files:
            rel_path = _sanitize_relative_path(f.filename)
            if rel_path is None:
                continue
            dest = Path(tmp_dir) / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            f.save(dest)
        labels.append(top_level_name or "uploaded folder")

    label_suffix = "s" if len(labels) > 1 else ""
    source_label = f"uploaded source{label_suffix}: {', '.join(labels)}"
    return tmp_dir, source_label


def _group_folder_files_by_top_level_dir(folder_files: list) -> dict[str, list]:
    """Group uploaded folder files by their top-level directory name (the
    root of each ``webkitRelativePath``), so multiple separately-selected
    folders (e.g. ``frontend`` and ``backend``) are tracked distinctly for
    labeling purposes even though they land in the same temp directory."""

    groups: dict[str, list] = {}
    for f in folder_files:
        rel_path = _sanitize_relative_path(f.filename)
        top_level = rel_path.split("/", 1)[0] if rel_path else "uploaded folder"
        groups.setdefault(top_level, []).append(f)
    return groups


def _unique_namespace(stem: str, used: set[str]) -> str:
    base = _sanitize_relative_path(stem) or "archive"
    base = base.replace("/", "-")
    candidate = base
    counter = 2
    while candidate in used:
        candidate = f"{base}-{counter}"
        counter += 1
    used.add(candidate)
    return candidate


def _sanitize_relative_path(raw_path: str) -> str | None:
    """Prevent path traversal from untrusted upload filenames."""

    normalized = raw_path.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p not in ("", ".", "..")]
    if not parts:
        return None
    return "/".join(parts)


def _safe_extract(zf: zipfile.ZipFile, dest_dir: str) -> None:
    dest_root = Path(dest_dir).resolve()
    for member in zf.infolist():
        rel_path = _sanitize_relative_path(member.filename)
        if rel_path is None:
            continue
        target = (dest_root / rel_path).resolve()
        if dest_root not in target.parents and target != dest_root:
            continue
        if member.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(member) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)


def _int_form(req, key: str, default: int, min_v: int, max_v: int) -> int:
    try:
        value = int(req.form.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(min_v, min(max_v, value))


def _float_form(req, key: str, default: float, min_v: float, max_v: float) -> float:
    try:
        value = float(req.form.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(min_v, min(max_v, value))


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run the Source Code Reviewer Agent web UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    app = create_app()
    app.run(host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
