import json

import pytest

from reviewer_agent import requirement_gap, standards_llm
from reviewer_agent.artifact_ingest import ingest_bytes
from reviewer_agent.requirement_gap import run_requirement_gap_analysis
from reviewer_agent.requirement_gap_models import ArtifactKind
from reviewer_agent.standards_analysis import analyze_standards
from reviewer_agent.standards_library import load_library, selected_entries
from reviewer_agent.standards_llm import apply_llm_assessment


def _doc(*lines, name="brd.md"):
    return ingest_bytes(ArtifactKind.BRD, name, "\n".join(f"- {line}" for line in lines).encode())


def _frameworks():
    return {f.framework_id: f for d in load_library().domains for f in d.frameworks}


def _assess(domain, framework, *lines):
    report = analyze_standards([_doc(*lines)], domain, [framework])
    return {r.item_id: r for r in report.results}


def test_each_framework_has_a_useful_number_of_entries():
    counts = {fid: len(f.entries) for fid, f in _frameworks().items()}
    assert counts.pop("owasp-top-10") == 10
    assert counts.pop("alcoa-plus") == 9
    assert counts.pop("core-web-vitals") == 3
    assert "irdai-pphi" in counts
    assert all(count >= 8 for count in counts.values()), counts


def test_shared_frameworks_are_identical_across_domains():
    seen = {}
    shared = 0
    for domain in load_library().domains:
        for framework in domain.frameworks:
            content = [(e.reference, e.requirement, e.match_keywords, e.source_url) for e in framework.entries]
            if framework.framework_id in seen:
                shared += 1
                assert seen[framework.framework_id] == content
            seen[framework.framework_id] = content
    assert shared == 3


def test_references_are_specific_and_current():
    frameworks = _frameworks()
    pci = {e.reference for e in frameworks["pci-dss"].entries}
    assert "Requirement 6.4.2" in pci and "Requirement 6.4.1" not in pci
    assert all(e.reference.startswith("Annex A ") for e in frameworks["iso-27001"].entries)
    assert [e.reference[:3] for e in frameworks["owasp-top-10"].entries] == [f"A{i:02d}" for i in range(1, 11)]
    assert all(e.source_url.startswith("https://") for f in frameworks.values() for e in f.entries)


def test_generic_words_do_not_mark_entries_covered():
    doc = _doc(
        "The role of the coordinator is to welcome visitors.",
        "Check room availability before booking.",
        "The login page shows the company logo.",
        "Users enter their password on the login screen.",
        "The system must be secure and the data must be correct.",
        "Send an email or SMS to the customer.",
    )
    for domain in load_library().domains:
        report = analyze_standards([doc], domain.domain_id, [f.framework_id for f in domain.frameworks])
        assert [r.item_id for r in report.results if r.covered] == []


@pytest.mark.parametrize(
    "domain,framework,entry,text,status",
    [
        ("bfs", "pci-dss", "BFS-PCI-8.3.6", "Passwords must be at least 12 characters long.", "Addressed"),
        ("bfs", "pci-dss", "BFS-PCI-8.3.6", "Passwords must be at least 8 characters long.", "Partial"),
        ("bfs", "pci-dss", "BFS-PCI-8.2.8", "The session timeout shall be 30 minutes.", "Partial"),
        ("bfs", "pci-dss", "BFS-PCI-10.5.1", "Audit logs shall be retained for one year.", "Addressed"),
        ("bfs", "pci-dss", "BFS-PCI-6.4.2", "A web application firewall shall protect the portal.", "Addressed"),
        ("cms", "wcag-22", "CMS-WCAG-1.4.3", "Text shall have a contrast ratio of at least 4.5:1.", "Addressed"),
        ("cms", "wcag-22", "CMS-WCAG-1.4.3", "Text shall meet a minimum contrast.", "Partial"),
        ("cms", "core-web-vitals", "CMS-CWV-INP", "LCP under 2.5s, INP under 200 ms and CLS below 0.1.", "Addressed"),
        ("cms", "core-web-vitals", "CMS-CWV-CLS", "LCP under 2.5s, INP under 200 ms and CLS below 0.1.", "Addressed"),
        ("cms", "core-web-vitals", "CMS-CWV-LCP", "LCP shall be under 4 seconds.", "Partial"),
        ("insurance", "irdai-ics", "INS-IRDAI-2.10-3.6-3", "Cyber incidents shall be reported to CERT-In within 6 hours.", "Addressed"),
        ("insurance", "irdai-pphi", "INS-IRDAI-PP-COMPLAINTS", "Complaints shall be resolved within 30 days.", "Partial"),
        ("bfs", "iso-27001", "BFS-ISO27001-A.8.24", "Data shall be encrypted where appropriate.", "Partial"),
        ("bfs", "iso-27001", "BFS-ISO27001-A.8.15", "Audit logs are out of scope for this release.", "Not addressed"),
        ("life_science", "alcoa-plus", "LS-ALCOA-LEGIBLE", "All batch records shall remain legible.", "Addressed"),
    ],
)
def test_matching_and_thresholds(domain, framework, entry, text, status):
    assert _assess(domain, framework, text)[entry].status == status


def _llm(doc, answer):
    _, entries, _ = selected_entries("bfs", ["iso-27001"])
    report = analyze_standards([doc], "bfs", ["iso-27001"])
    applied = apply_llm_assessment(report, [doc], entries, complete=answer)
    return applied, report, {r.item_id: r for r in report.results}


def test_llm_verdicts_use_only_library_ids_and_real_evidence():
    doc = _doc("Staff see only the branches assigned to them.", "Nightly snapshots of the ledger are kept offsite.")

    def answer(_system, _user):
        return json.dumps({"assessments": [
            {"id": "BFS-ISO27001-A.8.3", "status": "Addressed", "evidence": ["S1"], "rationale": "Limits staff to assigned branches."},
            {"id": "BFS-ISO27001-A.8.13", "status": "Partial", "evidence": ["S2"], "rationale": "Also required by clause 99.9."},
            {"id": "BFS-ISO27001-A.8.15", "status": "Addressed", "evidence": ["S99"], "rationale": "Invented."},
            {"id": "MADE-UP-1", "status": "Addressed", "evidence": ["S1"], "rationale": "Invented."},
        ]})

    applied, report, results = _llm(doc, answer)
    assert applied and "MADE-UP-1" not in results
    hit = results["BFS-ISO27001-A.8.3"]
    assert hit.status == "Addressed" and hit.assessed_by == "llm"
    assert hit.evidence[0].excerpt == "Staff see only the branches assigned to them."
    assert "99.9" not in results["BFS-ISO27001-A.8.13"].recommendation
    assert results["BFS-ISO27001-A.8.15"].assessed_by == "heuristic"
    assert any("2 LLM answer(s) were discarded" in note for note in report.notes)


def test_uncited_llm_output_is_dropped():
    applied, report, results = _llm(_doc("The system shall export invoices."), lambda *_: '{"note": "Looks fine overall."}')
    assert not applied
    assert not any("Looks fine" in note for note in report.notes)
    assert all(r.assessed_by == "heuristic" for r in results.values())


def test_llm_reads_beyond_the_start_of_long_documents(monkeypatch):
    monkeypatch.setattr(standards_llm, "CHUNK_CHARS", 2000)
    doc = _doc(*[f"The system shall render report number {i} for the finance team." for i in range(60)],
               "Servers take their time from the corporate time source.")
    calls = []

    def answer(_system, user):
        payload = json.loads(user)
        calls.append(payload)
        out = []
        for entry in payload["library_entries"]:
            hits = [s["id"] for s in payload["statements"] if "time source" in s["text"]]
            if entry["id"].endswith("A.8.17") and hits:
                out.append({"id": entry["id"], "status": "Addressed", "evidence": hits})
            else:
                out.append({"id": entry["id"], "status": "Not addressed"})
        return json.dumps({"assessments": out})

    _, _, results = _llm(doc, answer)
    assert len(calls) > 1
    assert results["BFS-ISO27001-A.8.17"].status == "Addressed"
    assert results["BFS-ISO27001-A.5.15"].assessed_by == "llm"


def test_llm_failure_falls_back_to_heuristics(monkeypatch):
    def boom(*_):
        raise RuntimeError("down")

    monkeypatch.setattr(requirement_gap, "is_configured", lambda: True)
    monkeypatch.setattr(standards_llm, "_openai_complete", boom)
    bundle = run_requirement_gap_analysis([_doc("All data shall be encrypted at rest.")], use_llm=True)
    assert bundle.analysis_mode == "heuristic"
    assert any("unavailable" in note for note in bundle.standards.notes)
