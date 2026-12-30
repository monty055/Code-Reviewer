(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const STATUS_CLASS = {
    "Met": "status-pill--met",
    "Partially Met": "status-pill--partial",
    "Not Met": "status-pill--not-met",
    "Needs Manual Review": "status-pill--needs-review",
  };

  const STATUS_EMOJI = {
    "Met": "✅",
    "Partially Met": "🟡",
    "Not Met": "❌",
    "Needs Manual Review": "❓",
  };

  const STATUS_COLOR = {
    "Met": "#35c47a",
    "Partially Met": "#e8b93b",
    "Not Met": "#e5566d",
    "Needs Manual Review": "#8b90b3",
  };

  let lastMarkdown = "";
  let lastJson = null;
  let lastHtml = "";

  let lastGapMarkdown = "";
  let lastGapJson = null;
  let lastTestCasesMarkdown = "";
  let lastTestCasesJson = null;
  let lastReleaseGapMarkdown = "";
  let lastReleaseGapJson = null;
  let lastReport1Markdown = "";
  let lastReport2Markdown = "";
  let useGapSampleSet = false;
  let useGapSampleVersions = false;
  let standardsLibrary = null;
  let importedJiraStories = "";
  let importedJiraFilename = "";
  let lastGapRunId = "";

  const SEVERITY_CLASS = { High: "severity-pill--high", Medium: "severity-pill--medium", Low: "severity-pill--low" };
  const SEVERITY_EMOJI = { High: "🔴", Medium: "🟠", Low: "🟡" };

  // Each entry: { id, name, files: File[] } -- one per folder the user has added.
  let folderGroups = [];
  // Each entry: { id, file: File } -- one per .zip archive the user has added.
  let zipEntries = [];
  let nextSourceId = 1;

  function initTabs() {
    document.querySelectorAll(".tabs").forEach((tabGroup) => {
      const groupName = tabGroup.dataset.group;
      const tabs = tabGroup.querySelectorAll(".tab");
      tabs.forEach((tab) => {
        tab.addEventListener("click", () => {
          tabs.forEach((t) => t.classList.remove("active"));
          tab.classList.add("active");
          document
            .querySelectorAll(`[data-tab-panel="${groupName}"]`)
            .forEach((panel) => panel.classList.add("hidden"));
          $(tab.dataset.tab).classList.remove("hidden");
        });
      });
    });
  }

  function initFileLabels() {
    $("requirements-file").addEventListener("change", (e) => {
      $("req-file-name").textContent = e.target.files.length ? e.target.files[0].name : "";
    });
    $("gap-requirements-file").addEventListener("change", (e) => {
      $("gap-req-file-name").textContent = e.target.files.length ? e.target.files[0].name : "";
    });
    $("release-user-stories-file").addEventListener("change", (e) => {
      $("release-user-stories-file-name").textContent = e.target.files.length ? e.target.files[0].name : "";
    });
    $("release-notes-file").addEventListener("change", (e) => {
      $("release-notes-file-name").textContent = e.target.files.length ? e.target.files[0].name : "";
    });
  }

  function initSourceUploads() {
    const folderInput = $("source-folder-input");
    const zipInput = $("source-zip-input");

    $("add-folder-btn").addEventListener("click", () => folderInput.click());
    $("add-zip-btn").addEventListener("click", () => zipInput.click());

    folderInput.addEventListener("change", (e) => {
      const files = Array.from(e.target.files || []);
      if (files.length) {
        const topLevelName = (files[0].webkitRelativePath || files[0].name).split("/")[0];
        folderGroups.push({ id: nextSourceId++, name: topLevelName, files });
        renderSourceChips();
      }
      folderInput.value = "";
    });

    zipInput.addEventListener("change", (e) => {
      const files = Array.from(e.target.files || []);
      files.forEach((file) => zipEntries.push({ id: nextSourceId++, file }));
      if (files.length) renderSourceChips();
      zipInput.value = "";
    });

    renderSourceChips();
  }

  function renderSourceChips() {
    const folderList = $("folder-chip-list");
    folderList.innerHTML = "";
    folderGroups.forEach((group) => {
      folderList.appendChild(
        makeChip(`${group.name} (${group.files.length} file${group.files.length === 1 ? "" : "s"})`, () => {
          folderGroups = folderGroups.filter((g) => g.id !== group.id);
          renderSourceChips();
        })
      );
    });

    const zipList = $("zip-chip-list");
    zipList.innerHTML = "";
    zipEntries.forEach((entry) => {
      zipList.appendChild(
        makeChip(entry.file.name, () => {
          zipEntries = zipEntries.filter((z) => z.id !== entry.id);
          renderSourceChips();
        })
      );
    });

    $("no-sources-hint").classList.toggle("hidden", folderGroups.length > 0 || zipEntries.length > 0);
  }

  function makeChip(label, onRemove) {
    const li = document.createElement("li");
    li.className = "chip";
    const span = document.createElement("span");
    span.textContent = label;
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "chip__remove";
    removeBtn.textContent = "×";
    removeBtn.title = "Remove";
    removeBtn.addEventListener("click", onRemove);
    li.appendChild(span);
    li.appendChild(removeBtn);
    return li;
  }

  async function loadExampleRequirements() {
    const res = await fetch("/api/example/requirements");
    if (!res.ok) return;
    const data = await res.json();
    $("requirements-text").value = data.text;
    document.querySelector('.tab[data-tab="req-paste"]').click();
  }

  function showError(message) {
    const box = $("error-box");
    box.textContent = message;
    box.classList.remove("hidden");
  }

  function clearError() {
    $("error-box").classList.add("hidden");
    $("error-box").textContent = "";
  }

  function setLoading(isLoading) {
    if (isLoading) $("loading-overlay-text").textContent = "Reviewing source code against requirements\u2026";
    $("loading-overlay").classList.toggle("hidden", !isLoading);
    $("run-review").disabled = isLoading;
  }

  function buildFormData() {
    const form = new FormData();

    const reqText = $("requirements-text").value;
    const reqFile = $("requirements-file").files[0];
    if (reqFile) {
      form.append("requirements_file", reqFile);
    } else {
      form.append("requirements_text", reqText);
    }

    const useExample = $("use-example-source").checked;
    if (useExample) {
      form.append("use_example_source", "true");
    } else {
      folderGroups.forEach((group) => {
        group.files.forEach((f) => {
          const relPath = f.webkitRelativePath || f.name;
          form.append("source_files", f, relPath);
        });
      });
      zipEntries.forEach((entry) => {
        form.append("source_zip", entry.file, entry.file.name);
      });
    }

    form.append("top_k", $("opt-top-k").value || "5");
    form.append("min_score", $("opt-min-score").value || "0.02");
    form.append("use_llm", $("opt-use-llm").checked ? "true" : "false");

    return form;
  }

  async function runReview() {
    clearError();
    $("results").classList.add("hidden");

    const useExample = $("use-example-source").checked;
    if (!useExample && folderGroups.length === 0 && zipEntries.length === 0) {
      showError("Add at least one source folder or .zip archive, or check \"Use bundled example app\".");
      return;
    }

    const form = buildFormData();
    setLoading(true);
    try {
      const res = await fetch("/api/review", { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) {
        showError(data.error || "The review failed.");
        return;
      }
      lastMarkdown = data.markdown;
      lastJson = data.report;
      lastHtml = data.html;
      renderResults(data);
    } catch (err) {
      showError(`Network error: ${err}`);
    } finally {
      setLoading(false);
    }
  }

  function renderResults(data) {
    const report = data.report;
    const coveragePct = Math.round(report.overall_coverage * 100);

    const ring = $("coverage-ring");
    ring.style.background = `conic-gradient(#35c47a ${coveragePct * 3.6}deg, #2a2f4a 0deg)`;
    $("coverage-value").textContent = `${coveragePct}%`;

    $("results-meta").textContent =
      `${data.feature_count} feature(s) checked across ${data.file_count} source file(s). ` +
      `Requirements: ${report.requirements_source} · Source: ${report.codebase_source}`;

    const container = $("feature-cards");
    container.innerHTML = "";
    report.features.forEach((feature, idx) => {
      container.appendChild(renderFeatureCard(feature, idx === 0));
    });

    const unmatchedSection = $("unmatched-section");
    const unmatchedList = $("unmatched-list");
    unmatchedList.innerHTML = "";
    if (report.unmatched_files && report.unmatched_files.length) {
      report.unmatched_files.forEach((path) => {
        const li = document.createElement("li");
        li.textContent = path;
        unmatchedList.appendChild(li);
      });
      unmatchedSection.classList.remove("hidden");
    } else {
      unmatchedSection.classList.add("hidden");
    }

    $("results").classList.remove("hidden");
    $("results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function statusCounts(criteria) {
    const counts = { "Met": 0, "Partially Met": 0, "Not Met": 0, "Needs Manual Review": 0 };
    criteria.forEach((c) => { counts[c.status] = (counts[c.status] || 0) + 1; });
    return counts;
  }

  function renderFeatureCard(feature, openByDefault) {
    const card = document.createElement("div");
    card.className = "feature-card" + (openByDefault ? " open" : "");

    const counts = statusCounts(feature.criteria);
    const coveragePct = Math.round(feature.coverage * 100);

    const header = document.createElement("div");
    header.className = "feature-card__header";
    header.innerHTML = `
      <div class="feature-card__title">
        <strong>${escapeHtml(feature.id)}: ${escapeHtml(feature.title)}</strong>
        <span>${feature.criteria.length} acceptance criteria · ${feature.matched_files.length} matched file(s)</span>
      </div>
      <div class="feature-card__badges">
        ${badgeIfPositive(counts["Met"], "Met")}
        ${badgeIfPositive(counts["Partially Met"], "Partially Met")}
        ${badgeIfPositive(counts["Not Met"], "Not Met")}
        ${badgeIfPositive(counts["Needs Manual Review"], "Needs Manual Review")}
        <span class="coverage-chip">${coveragePct}%</span>
        <span class="chevron">▶</span>
      </div>
    `;
    header.addEventListener("click", () => card.classList.toggle("open"));

    const body = document.createElement("div");
    body.className = "feature-card__body";

    const desc = feature.description
      ? `<p class="feature-card__desc">${escapeHtml(feature.description)}</p>`
      : "";
    const files = feature.matched_files.length
      ? feature.matched_files.map((f) => `<code>${escapeHtml(f)}</code>`).join(", ")
      : "<em>No matching source files were found.</em>";

    let rowsHtml = "";
    if (!feature.criteria.length) {
      rowsHtml = `<tr><td colspan="4"><em>No acceptance criteria were found for this feature.</em></td></tr>`;
    } else {
      rowsHtml = feature.criteria
        .map((c) => {
          const evidenceHtml = (c.evidence || [])
            .map(
              (e) =>
                `<span class="evidence-line"><code>${escapeHtml(e.file)}:${e.line_number}</code> — ${escapeHtml(e.snippet)}</span>`
            )
            .join("") || "—";
          return `
            <tr>
              <td>${escapeHtml(c.id)}: ${escapeHtml(c.text)}</td>
              <td><span class="status-pill ${STATUS_CLASS[c.status] || ""}">${STATUS_EMOJI[c.status] || ""} ${escapeHtml(c.status)}</span></td>
              <td>${Math.round(c.confidence * 100)}%</td>
              <td>${escapeHtml(c.rationale)}</td>
              <td>${evidenceHtml}</td>
            </tr>
          `;
        })
        .join("");
    }

    body.innerHTML = `
      ${desc}
      <p class="feature-card__files"><strong>Matched files:</strong> ${files}</p>
      <table class="criteria-table">
        <thead>
          <tr><th>Acceptance Criterion</th><th>Status</th><th>Confidence</th><th>Rationale</th><th>Evidence</th></tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    `;

    card.appendChild(header);
    card.appendChild(body);
    return card;
  }

  function badgeIfPositive(count, status) {
    if (!count) return "";
    return `<span class="status-pill ${STATUS_CLASS[status]}">${STATUS_EMOJI[status]} ${count}</span>`;
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // -------------------------------------------------------------------
  // Gap Analysis & Test Case Generation
  // -------------------------------------------------------------------

  async function loadGapExampleRequirements() {
    const res = await fetch("/api/example/requirements");
    if (!res.ok) return;
    const data = await res.json();
    $("gap-requirements-text").value = data.text;
    document.querySelector('.tab[data-tab="gap-req-paste"]').click();
  }

  function showGapError(message) {
    const box = $("gap-error-box");
    box.textContent = message;
    box.classList.remove("hidden");
  }

  function clearGapError() {
    $("gap-error-box").classList.add("hidden");
    $("gap-error-box").textContent = "";
  }

  function setGapLoading(isLoading, text) {
    $("loading-overlay-text").textContent = text || "Working\u2026";
    $("loading-overlay").classList.toggle("hidden", !isLoading);
    $("run-gap-analysis").disabled = isLoading;
    $("run-test-cases").disabled = isLoading;
  }

  function buildGapRequirementsFormData() {
    const form = new FormData();
    const reqText = $("gap-requirements-text").value;
    const reqFile = $("gap-requirements-file").files[0];
    if (reqFile) {
      form.append("requirements_file", reqFile);
    } else {
      form.append("requirements_text", reqText);
    }
    return form;
  }

  function hasGapRequirementsInput() {
    return Boolean($("gap-requirements-text").value.trim()) || Boolean($("gap-requirements-file").files[0]);
  }

  async function runGapAnalysisUI() {
    clearGapError();
    $("gap-results").classList.add("hidden");
    $("tc-results").classList.add("hidden");

    if (!hasGapRequirementsInput()) {
      showGapError("Paste or upload a requirements document first.");
      return;
    }

    setGapLoading(true, "Analyzing requirements for gaps\u2026");
    try {
      const res = await fetch("/api/gap-analysis", { method: "POST", body: buildGapRequirementsFormData() });
      const data = await res.json();
      if (!res.ok) {
        showGapError(data.error || "Gap analysis failed.");
        return;
      }
      lastGapMarkdown = data.markdown;
      lastGapJson = data.report;
      renderGapResults(data);
    } catch (err) {
      showGapError(`Network error: ${err}`);
    } finally {
      setGapLoading(false);
    }
  }

  function renderGapResults(data) {
    const report = data.report;
    const pct = Math.round(report.overall_readiness_score * 100);
    const ring = $("gap-readiness-ring");
    ring.style.background = `conic-gradient(#35c47a ${pct * 3.6}deg, #2a2f4a 0deg)`;
    $("gap-readiness-value").textContent = `${pct}%`;
    $("gap-results-meta").textContent =
      `${data.feature_count} feature(s) analyzed \u00b7 ${report.total_gap_count} gap(s) identified \u00b7 ` +
      `${pct}% of acceptance criteria are ready for test-case generation.`;

    const container = $("gap-feature-cards");
    container.innerHTML = "";
    report.features.forEach((feature, idx) => {
      container.appendChild(renderGapFeatureCard(feature, idx === 0));
    });
    if (report.document_level_design_gaps && report.document_level_design_gaps.length) {
      container.appendChild(renderDocumentLevelGaps(report.document_level_design_gaps));
    }

    $("gap-results").classList.remove("hidden");
    $("gap-results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderFindingsHtml(findings) {
    if (!findings || !findings.length) {
      return "<p class=\"gap-finding\"><em>No gaps identified.</em></p>";
    }
    return findings
      .map(
        (f) => `
        <div class="gap-finding">
          <span class="severity-pill ${SEVERITY_CLASS[f.severity] || ""}">${SEVERITY_EMOJI[f.severity] || ""} ${escapeHtml(f.severity)}</span>
          ${escapeHtml(f.description)}
          <p><strong>Recommendation:</strong> ${escapeHtml(f.recommendation)}</p>
        </div>`
      )
      .join("");
  }

  function renderGapFeatureCard(feature, openByDefault) {
    const card = document.createElement("div");
    card.className = "feature-card" + (openByDefault ? " open" : "");

    const pct = Math.round(feature.readiness_score * 100);
    const header = document.createElement("div");
    header.className = "feature-card__header";
    header.innerHTML = `
      <div class="feature-card__title">
        <strong>${escapeHtml(feature.id)}: ${escapeHtml(feature.title)}</strong>
        <span>${feature.user_story_gaps.length} user-story gap(s) \u00b7 ${feature.design_gaps.length} design gap(s)</span>
      </div>
      <div class="feature-card__badges">
        <span class="coverage-chip">${pct}% test-data ready</span>
        <span class="chevron">\u25b6</span>
      </div>
    `;
    header.addEventListener("click", () => card.classList.toggle("open"));

    const body = document.createElement("div");
    body.className = "feature-card__body";

    let testDataRowsHtml = "";
    if (!feature.test_data_requirements.length) {
      testDataRowsHtml = `<tr><td colspan="3"><em>No acceptance criteria to analyze.</em></td></tr>`;
    } else {
      testDataRowsHtml = feature.test_data_requirements
        .map((r) => {
          const fieldsHtml = r.data_fields.length
            ? r.data_fields.map((f) => `<span class="test-data-chip">${escapeHtml(f)}</span>`).join("")
            : "<em>none identified</em>";
          const missingHtml = r.missing_info.length
            ? r.missing_info.map((m) => `<div>${escapeHtml(m)}</div>`).join("")
            : `<span class="status-pill status-pill--ready">\u2705 Ready</span>`;
          return `
            <tr>
              <td>${escapeHtml(r.criterion_id)}: ${escapeHtml(r.criterion_text)}</td>
              <td>${fieldsHtml}</td>
              <td>${missingHtml}</td>
            </tr>`;
        })
        .join("");
    }

    body.innerHTML = `
      ${feature.description ? `<p class="feature-card__desc">${escapeHtml(feature.description)}</p>` : ""}
      <p class="gap-subheading">User Story Gaps</p>
      ${renderFindingsHtml(feature.user_story_gaps)}
      <p class="gap-subheading">Design Gaps</p>
      ${renderFindingsHtml(feature.design_gaps)}
      <p class="gap-subheading">Mandatory Information for Test-Case Generation</p>
      <table class="criteria-table">
        <thead><tr><th>Acceptance Criterion</th><th>Identified Data Fields</th><th>Missing Mandatory Info</th></tr></thead>
        <tbody>${testDataRowsHtml}</tbody>
      </table>
    `;

    card.appendChild(header);
    card.appendChild(body);
    return card;
  }

  function renderDocumentLevelGaps(findings) {
    const card = document.createElement("div");
    card.className = "feature-card open";
    card.innerHTML = `
      <div class="feature-card__header">
        <div class="feature-card__title">
          <strong>Document-Level Design Gaps</strong>
          <span>Non-functional categories not mentioned anywhere in the document</span>
        </div>
      </div>
      <div class="feature-card__body" style="display:block;">
        ${renderFindingsHtml(findings)}
      </div>
    `;
    return card;
  }

  async function runTestCasesUI() {
    clearGapError();
    $("tc-results").classList.add("hidden");

    if (!hasGapRequirementsInput()) {
      showGapError("Paste or upload a requirements document first.");
      return;
    }

    setGapLoading(true, "Generating draft test cases with test data\u2026");
    try {
      const res = await fetch("/api/test-cases", { method: "POST", body: buildGapRequirementsFormData() });
      const data = await res.json();
      if (!res.ok) {
        showGapError(data.error || "Test case generation failed.");
        return;
      }
      lastTestCasesMarkdown = data.markdown;
      lastTestCasesJson = data.suite;
      renderTestCases(data);
    } catch (err) {
      showGapError(`Network error: ${err}`);
    } finally {
      setGapLoading(false);
    }
  }

  function renderTestCases(data) {
    const suite = data.suite;
    const pct = Math.round(suite.readiness_score * 100);
    const ring = $("tc-readiness-ring");
    ring.style.background = `conic-gradient(#35c47a ${pct * 3.6}deg, #2a2f4a 0deg)`;
    $("tc-readiness-value").textContent = `${pct}%`;
    $("tc-results-meta").textContent =
      `${suite.total_test_cases} test case(s) generated across ${data.feature_count} feature(s) \u00b7 ` +
      `${suite.ready_count} ready to automate as-is (${pct}%).`;

    const tbody = $("tc-table-body");
    tbody.innerHTML = "";
    suite.test_cases.forEach((tc) => {
      const tr = document.createElement("tr");
      const testDataHtml = tc.test_data.map((r) => `<span class="test-data-chip">${escapeHtml(r.field)} = ${escapeHtml(r.value)}</span>`).join("");
      const statusClass = tc.is_ready ? "status-pill--ready" : "status-pill--needs-clarification";
      const statusText = tc.is_ready ? "\u2705 Ready" : "\ud83d\udfe0 Needs Clarification";
      tr.innerHTML = `
        <td><code>${escapeHtml(tc.id)}</code></td>
        <td>${escapeHtml(tc.title)}</td>
        <td>${escapeHtml(tc.type)}</td>
        <td>${escapeHtml(tc.priority)}</td>
        <td>${testDataHtml}</td>
        <td>${escapeHtml(tc.expected_result)}</td>
        <td><span class="status-pill ${statusClass}">${statusText}</span></td>
      `;
      tbody.appendChild(tr);
    });

    $("tc-results").classList.remove("hidden");
    $("tc-results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function exportTestCases(format) {
    if (!hasGapRequirementsInput()) {
      showGapError("Paste or upload a requirements document first.");
      return;
    }
    clearGapError();
    const form = buildGapRequirementsFormData();
    form.append("format", format);
    setGapLoading(true, `Preparing ${format.toUpperCase()} export\u2026`);
    try {
      const res = await fetch("/api/export/test-cases", { method: "POST", body: form });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showGapError(data.error || `Export to ${format} failed.`);
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `test-cases.${format === "markdown" ? "md" : format}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      showGapError(`Network error: ${err}`);
    } finally {
      setGapLoading(false);
    }
  }

  // -------------------------------------------------------------------
  // Release Notes Gap Analyzer
  // -------------------------------------------------------------------

  function showReleaseGapError(message) {
    $("release-gap-error-box").textContent = message;
    $("release-gap-error-box").classList.remove("hidden");
  }

  function buildReleaseGapFormData() {
    const form = new FormData();
    const storiesFile = $("release-user-stories-file").files[0];
    const notesFile = $("release-notes-file").files[0];
    if (storiesFile) form.append("user_stories_file", storiesFile);
    else form.append("user_stories_text", $("release-user-stories-text").value);
    if (notesFile) form.append("release_notes_file", notesFile);
    else form.append("release_notes_text", $("release-notes-text").value);
    return form;
  }

  async function runReleaseGapAnalysisUI() {
    $("release-gap-error-box").classList.add("hidden");
    $("release-gap-results").classList.add("hidden");
    $("loading-overlay-text").textContent = "Comparing User Stories with Development Release Notes\u2026";
    $("loading-overlay").classList.remove("hidden");
    $("run-release-gap-analysis").disabled = true;
    try {
      const res = await fetch("/api/release-gap-analysis", {
        method: "POST",
        body: buildReleaseGapFormData(),
      });
      const data = await res.json();
      if (!res.ok) {
        showReleaseGapError(data.error || "Release gap analysis failed.");
        return;
      }
      lastReleaseGapMarkdown = data.markdown;
      lastReleaseGapJson = data.report;
      renderReleaseGapResults(data.report);
    } catch (err) {
      showReleaseGapError(`Network error: ${err}`);
    } finally {
      $("loading-overlay").classList.add("hidden");
      $("run-release-gap-analysis").disabled = false;
    }
  }

  function renderReleaseGapResults(report) {
    const validation = report.release_validation;
    const passed = validation.validation_status === "PASSED";
    $("release-validation-status").textContent = validation.validation_status;
    $("release-validation-status").className = passed ? "validation-passed" : "validation-failed";
    $("release-validation-meta").textContent =
      `User Stories: ${validation.user_stories_release || "Not identified"} \u00b7 ` +
      `Development Release Notes: ${validation.development_release_notes_release || "Not identified"} \u00b7 ` +
      validation.message;

    const comparison = $("release-gap-comparison");
    comparison.classList.toggle("hidden", !passed);
    if (passed) {
      const summary = report.executive_summary;
      $("release-gap-summary").textContent =
        `${summary.total_user_stories_analyzed} User Story(s) analyzed \u00b7 ` +
        `${summary.total_covered} covered \u00b7 ${summary.total_partially_covered} partially covered \u00b7 ` +
        `${summary.total_missing} missing \u00b7 ${summary.total_contradictory} contradictory \u00b7 ` +
        `${summary.total_needs_clarification} need clarification.`;
      const tbody = $("release-gap-table-body");
      tbody.innerHTML = "";
      report.findings.forEach((finding) => {
        const statusClass = {
          "Covered": "status-pill--met",
          "Partially Covered": "status-pill--partial",
          "Missing": "status-pill--not-met",
          "Contradictory": "status-pill--not-met",
          "Needs Clarification": "status-pill--needs-review",
        }[finding.status] || "";
        const tr = document.createElement("tr");
        tr.innerHTML = `
          <td>${escapeHtml(finding.gap_id || "\u2014")}</td>
          <td>${escapeHtml(finding.ticket)}</td>
          <td>${escapeHtml(finding.feature)}</td>
          <td>${escapeHtml(finding.fact.evidence)}</td>
          <td>${escapeHtml(finding.development_release_note_evidence)}</td>
          <td><span class="status-pill ${statusClass}">${escapeHtml(finding.status)}</span></td>
          <td>${escapeHtml(finding.gap_category)}</td>
          <td>${escapeHtml(finding.recommendation)}</td>
        `;
        tbody.appendChild(tr);
      });
    }
    $("release-gap-results").classList.remove("hidden");
    $("release-gap-results").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function downloadFile(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  function init() {
    initTabs();
    initFileLabels();
    initSourceUploads();
    $("load-example-req").addEventListener("click", loadExampleRequirements);
    $("run-review").addEventListener("click", runReview);
    $("download-md").addEventListener("click", () => downloadFile("review-report.md", lastMarkdown, "text/markdown"));
    $("download-json").addEventListener("click", () =>
      downloadFile("review-report.json", JSON.stringify(lastJson, null, 2), "application/json")
    );
    $("download-html").addEventListener("click", () => downloadFile("rci-report.html", lastHtml, "text/html"));
    $("view-html").addEventListener("click", () => {
      const blob = new Blob([lastHtml], { type: "text/html" });
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank");
    });

    $("gap-load-example-req").addEventListener("click", loadGapExampleRequirements);
    $("run-gap-analysis").addEventListener("click", runGapAnalysisUI);
    $("run-test-cases").addEventListener("click", runTestCasesUI);
    $("gap-download-md").addEventListener("click", () => downloadFile("gap-report.md", lastGapMarkdown, "text/markdown"));
    $("gap-download-json").addEventListener("click", () =>
      downloadFile("gap-report.json", JSON.stringify(lastGapJson, null, 2), "application/json")
    );
    document.querySelectorAll("[data-export-format]").forEach((btn) => {
      btn.addEventListener("click", () => exportTestCases(btn.dataset.exportFormat));
    });
    $("run-release-gap-analysis").addEventListener("click", runReleaseGapAnalysisUI);
    $("release-gap-download-md").addEventListener("click", () =>
      downloadFile("release-gap-report.md", lastReleaseGapMarkdown, "text/markdown")
    );
    $("release-gap-download-json").addEventListener("click", () =>
      downloadFile("release-gap-report.json", JSON.stringify(lastReleaseGapJson, null, 2), "application/json")
    );

    $("load-gap-sample").addEventListener("click", loadRequirementGapSample);
    $("load-gap-versions").addEventListener("click", () => {
      useGapSampleVersions = true;
      $("gap-version-status").textContent = "Sample versions loaded: brd_v1.md (older) and brd.md (newer).";
    });
    $("run-requirement-gaps").addEventListener("click", runRequirementGapsUI);
    $("save-jira-settings").addEventListener("click", saveJiraSettings);
    $("clear-jira-settings").addEventListener("click", clearJiraSettings);
    $("import-jira-stories").addEventListener("click", importJiraStories);
    $("create-jira-issues").addEventListener("click", createJiraIssues);
    refreshJiraStatus();
    ["older-file", "newer-file"].forEach((id) => {
      $(id).addEventListener("change", () => {
        useGapSampleVersions = false;
        $("gap-version-status").textContent = "";
      });
    });
    $("download-report-1").addEventListener("click", () =>
      downloadFile("report-1-document-gaps.md", lastReport1Markdown, "text/markdown")
    );
    $("download-report-2").addEventListener("click", () =>
      downloadFile("report-2-standards-readiness.md", lastReport2Markdown, "text/markdown")
    );
    $("download-gap-xlsx").addEventListener("click", () => downloadGapExport("xlsx"));
    $("download-gap-pdf").addEventListener("click", () => downloadGapExport("pdf"));
    $("gap-domain").addEventListener("change", renderFrameworkOptions);
    ["brd-file", "fsd-file", "stories-file", "design-file", "logic-file"].forEach((id) => {
      $(id).addEventListener("change", () => {
        useGapSampleSet = false;
        $("gap-sample-status").textContent = "";
      });
    });
  }

  async function loadRequirementGapSample() {
    const res = await fetch("/api/example/requirement-gap");
    const data = await res.json();
    if (!res.ok) {
      showReqGapError(data.error || "Sample set could not be loaded.");
      return;
    }
    useGapSampleSet = true;
    const names = (data.files || []).map((file) => file.filename).join(", ");
    $("gap-sample-status").textContent = `Sample set loaded: ${names}`;
    if (data.default_domain) $("gap-domain").value = data.default_domain;
    renderFrameworkOptions();
  }

  function showReqGapError(message) {
    const box = $("req-gap-error");
    box.textContent = message;
    box.classList.remove("hidden");
  }

  function clearReqGapError() {
    $("req-gap-error").classList.add("hidden");
    $("req-gap-error").textContent = "";
  }

  function buildRequirementGapFormData() {
    const form = new FormData();
    form.append("domain", $("gap-domain").value);
    document.querySelectorAll("#framework-options input[type=checkbox]:checked").forEach((box) => {
      form.append("framework", box.value);
    });
    form.append("use_llm", $("req-gap-use-llm").checked ? "true" : "false");
    form.append("project_name", ($("gap-project-name").value || "default").trim() || "default");
    const figmaUrl = $("figma-url").value.trim();
    if (figmaUrl) form.append("figma_url", figmaUrl);
    if (importedJiraStories) {
      form.append("jira_stories_text", importedJiraStories);
      form.append("jira_stories_filename", importedJiraFilename || "jira-user-stories.md");
    }
    const jiraProject = $("jira-project").value.trim();
    const jiraJql = $("jira-jql").value.trim();
    if (!importedJiraStories && jiraProject) form.append("jira_project", jiraProject);
    if (!importedJiraStories && jiraJql) form.append("jira_jql", jiraJql);
    form.append("version_kind", $("version-kind").value);
    if (useGapSampleVersions) form.append("use_sample_versions", "true");
    const older = $("older-file").files[0];
    const newer = $("newer-file").files[0];
    if (older) form.append("older_file", older);
    if (newer) form.append("newer_file", newer);
    if (useGapSampleSet) {
      form.append("use_sample_set", "true");
      return form;
    }
    const single = [
      ["brd-file", "brd_file"],
      ["fsd-file", "fsd_file"],
      ["stories-file", "stories_file"],
    ];
    single.forEach(([id, field]) => {
      const file = $(id).files[0];
      if (file) form.append(field, file);
    });
    Array.from($("design-file").files || []).forEach((file) => form.append("design_file", file));
    Array.from($("logic-file").files || []).forEach((file) => form.append("logic_file", file));
    return form;
  }

  let lastGapForm = null;

  async function runRequirementGapsUI() {
    clearReqGapError();
    if (document.querySelector("#framework-options input") && !document.querySelector("#framework-options input:checked")) {
      showReqGapError("Select at least one framework from the standards library.");
      return;
    }
    $("extracted-section").classList.add("hidden");
    $("quality-section").classList.add("hidden");
    $("scenario-section").classList.add("hidden");
    $("traceability-section").classList.add("hidden");
    $("nfr-section").classList.add("hidden");
    $("version-section").classList.add("hidden");
    $("report-1-section").classList.add("hidden");
    $("report-2-section").classList.add("hidden");
    $("readiness-section").classList.add("hidden");
    $("impact-section").classList.add("hidden");
    $("benchmark-section").classList.add("hidden");
    setGapLoading(true, "Comparing uploaded artifacts and checking the standards library\u2026");
    $("run-requirement-gaps").disabled = true;
    try {
      const form = buildRequirementGapFormData();
      const res = await fetch("/api/requirement-gaps", { method: "POST", body: form });
      const data = await res.json();
      if (!res.ok) {
        showReqGapError(data.error || "Requirement gap analysis failed.");
        return;
      }
      form.append("run_id", data.run_id || "");
      lastGapForm = form;
      lastGapRunId = data.run_id || "";
      lastReport1Markdown = data.report_1_markdown || "";
      lastReport2Markdown = data.report_2_markdown || "";
      renderReadiness(data);
      renderChangeImpact(data);
      renderBenchmark(data);
      renderExtracted(data);
      renderQuality(data);
      renderScenarios(data);
      renderTraceability(data);
      renderNfr(data);
      renderVersionComparison(data);
      renderReport1(data);
      renderReport2(data);
    } catch (err) {
      showReqGapError(`Network error: ${err}`);
    } finally {
      setGapLoading(false);
      $("run-requirement-gaps").disabled = false;
    }
  }

  async function refreshJiraStatus() {
    const res = await fetch("/api/jira/status");
    if (!res.ok) return;
    const data = await res.json();
    $("jira-status-hint").textContent = data.message || "";
  }

  async function saveJiraSettings() {
    const res = await fetch("/api/jira/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: $("jira-url").value.trim(),
        email: $("jira-email").value.trim(),
        api_token: $("jira-token").value,
      }),
    });
    const data = await res.json();
    $("jira-token").value = "";
    if (!res.ok) {
      showReqGapError(data.error || "Jira settings could not be saved.");
      return;
    }
    $("jira-status-hint").textContent = data.message || "Jira settings saved.";
  }

  async function clearJiraSettings() {
    const res = await fetch("/api/jira/settings/clear", { method: "POST" });
    const data = await res.json();
    $("jira-token").value = "";
    $("jira-status-hint").textContent = data.message || "";
  }

  async function importJiraStories() {
    $("jira-import-status").textContent = "";
    const res = await fetch("/api/jira/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        project: $("jira-project").value.trim(),
        jql: $("jira-jql").value.trim(),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      importedJiraStories = "";
      importedJiraFilename = "";
      $("jira-import-status").textContent = data.error || "Jira import failed. File upload still works.";
      return;
    }
    importedJiraStories = data.text || "";
    importedJiraFilename = data.filename || "jira-user-stories.md";
    $("jira-import-status").textContent =
      `Imported ${data.item_count || 0} statement(s) from ${importedJiraFilename}. File upload still works.`;
  }

  async function createJiraIssues() {
    $("jira-create-status").textContent = "";
    const res = await fetch("/api/jira/create-issues", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        run_id: lastGapRunId,
        project: ($("jira-issue-project").value || $("jira-project").value || "").trim(),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      $("jira-create-status").textContent = data.error || "Jira issues could not be created.";
      return;
    }
    const keys = (data.created || []).map((item) => item.key).join(", ");
    $("jira-create-status").textContent = `Created ${data.count || 0} Jira issue(s)${keys ? `: ${keys}` : ""}.`;
  }

  function renderReadiness(data) {
    const report = data.readiness;
    if (!report) {
      $("readiness-section").classList.add("hidden");
      return;
    }
    $("readiness-meta").textContent = `Readiness status: ${report.status}.`;
    $("readiness-disclaimer").textContent = report.disclaimer || "This is a readiness assessment, not a certification.";
    const metrics = $("readiness-metrics");
    const gaps = report.open_gaps_by_severity || {};
    metrics.innerHTML = [
      ["Open gaps", `${gaps.High || 0} high · ${gaps.Medium || 0} medium · ${gaps.Low || 0} low`],
      ["Standards readiness", `${Math.round((report.standards_readiness || 0) * 100)}%`],
      ["NFR coverage", `${Math.round((report.nfr_coverage || 0) * 100)}%`],
      ["Quality average", report.quality_average],
      ["Traceability coverage", `${Math.round((report.traceability_coverage || 0) * 100)}%`],
      ["Status", report.status],
    ].map(([label, value]) => `<div class="readiness-metric"><span>${escapeHtml(label)}</span><strong>${escapeHtml(String(value))}</strong></div>`).join("");
    const container = $("readiness-blockers");
    container.innerHTML = "";
    const card = document.createElement("div");
    card.className = "feature-card open";
    const lines = (report.blocking_items || []).map((item) =>
      `<p class="evidence-cite"><strong>${escapeHtml(item.severity)} / ${escapeHtml(item.source)}:</strong> ${escapeHtml(item.title)}. ${escapeHtml(item.detail)}</p>`
    ).join("") || "<p><em>No blocking items were listed.</em></p>";
    card.innerHTML = `
      <div class="feature-card__header">
        <div class="feature-card__title"><strong>Blocking items</strong><span>${(report.blocking_items || []).length} item(s)</span></div>
      </div>
      <div class="feature-card__body" style="display:block;">${lines}</div>`;
    container.appendChild(card);
    $("readiness-section").classList.remove("hidden");
  }

  function impactList(title, items) {
    const lines = (items || []).map((item) =>
      `<p class="evidence-cite"><strong>${escapeHtml(item.identifier)}</strong> ${escapeHtml(item.document || "")}${item.location ? ` (${escapeHtml(item.location)})` : ""}: ${escapeHtml(item.text)}</p>`
    ).join("") || "<p><em>None identified.</em></p>";
    return `<p><strong>${escapeHtml(title)}</strong></p>${lines}`;
  }

  function renderChangeImpact(data) {
    const report = data.change_impact;
    if (!report || !report.impact_count) {
      $("impact-section").classList.add("hidden");
      return;
    }
    $("impact-meta").textContent =
      `${report.older_document} → ${report.newer_document} · ${report.impact_count} changed requirement(s). ` +
      ((report.notes || []).join(" "));
    const container = $("impact-findings");
    container.innerHTML = "";
    (report.impacts || []).forEach((impact) => {
      const card = document.createElement("div");
      card.className = "feature-card open";
      const text = impact.newer_text || impact.older_text;
      card.innerHTML = `
        <div class="feature-card__header">
          <div class="feature-card__title">
            <strong>${escapeHtml(impact.change)}: ${escapeHtml(impact.item_id)}</strong>
            <span>${escapeHtml(text)}</span>
          </div>
        </div>
        <div class="feature-card__body" style="display:block;">
          ${impact.older_text ? `<p><strong>Older:</strong> ${escapeHtml(impact.older_text)}</p>` : ""}
          ${impact.newer_text ? `<p><strong>Newer:</strong> ${escapeHtml(impact.newer_text)}</p>` : ""}
          ${impactList("Affected requirements", impact.affected_requirements)}
          ${impactList("Affected documents", impact.affected_documents)}
          ${impactList("Affected design frames", impact.affected_design_frames)}
          ${impactList("Affected logic rules", impact.affected_logic_rules)}
          ${impactList("Affected test scenarios", impact.affected_test_scenarios)}
          ${impactList("Affected traceability rows", impact.affected_traceability_rows)}
        </div>`;
      container.appendChild(card);
    });
    $("impact-section").classList.remove("hidden");
  }

  function trendBars(series) {
    const values = series || [];
    const max = Math.max(...values, 1);
    return `<div class="trend-bars">${values.map((value) => `<i style="height:${Math.max(2, Math.round((Number(value) / max) * 28))}px"></i>`).join("")}</div>`;
  }

  function renderBenchmark(data) {
    const report = data.benchmark;
    if (!report) {
      $("benchmark-section").classList.add("hidden");
      return;
    }
    $("benchmark-meta").textContent =
      `Project ${report.project_name} · ${(report.previous_runs || []).length} earlier run(s). ` +
      ((report.notes || []).join(" "));
    const body = $("benchmark-table-body");
    body.innerHTML = "";
    (report.trends || []).forEach((trend) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(trend.name)}</td>
        <td>${escapeHtml(String(trend.current))}</td>
        <td>${trend.previous == null ? "—" : escapeHtml(String(trend.previous))}</td>
        <td>${trend.delta == null ? "—" : escapeHtml(String(trend.delta))}</td>
        <td>${escapeHtml(trend.direction)}</td>
        <td>${trendBars(trend.series)}</td>`;
      body.appendChild(tr);
    });
    $("benchmark-section").classList.remove("hidden");
  }

  function renderExtracted(data) {
    const rows = data.extracted_requirements || [];
    $("extracted-meta").textContent = `${rows.length} requirement(s), label(s), or rule(s) extracted automatically. ${(data.notes || []).join(" ")}`.trim();
    const body = $("extracted-table-body");
    body.innerHTML = "";
    rows.forEach((row) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(row.document)}</td>
        <td>${escapeHtml(row.artifact_kind)}</td>
        <td>${escapeHtml(row.item_id)}</td>
        <td>${escapeHtml(row.location || "")}</td>
        <td>${escapeHtml(row.text)}</td>`;
      body.appendChild(tr);
    });
    $("extracted-section").classList.remove("hidden");
  }

  function scoreChip(score) {
    const value = Number(score) || 0;
    const level = value >= 80 ? "high" : value >= 60 ? "mid" : "low";
    return `<span class="score-chip score-chip--${level}">${value}</span>`;
  }

  function renderQuality(data) {
    const report = data.quality;
    if (!report) {
      $("quality-section").classList.add("hidden");
      return;
    }
    $("quality-meta").textContent =
      `${report.requirement_count || 0} requirement(s) scored · average overall ${report.average_overall}. ` +
      ((report.notes || []).join(" "));
    const body = $("quality-table-body");
    body.innerHTML = "";
    (report.scores || []).forEach((item) => {
      const tr = document.createElement("tr");
      const reasons = (item.reasons || []).map((reason) => `<div class="evidence-cite">${escapeHtml(reason)}</div>`).join("");
      tr.innerHTML = `
        <td>${escapeHtml(item.document)}</td>
        <td>${escapeHtml(item.item_id)}</td>
        <td>${scoreChip(item.overall)}</td>
        <td>${scoreChip(item.clarity && item.clarity.score)}</td>
        <td>${scoreChip(item.testability && item.testability.score)}</td>
        <td>${scoreChip(item.completeness && item.completeness.score)}</td>
        <td>${scoreChip(item.atomicity && item.atomicity.score)}</td>
        <td>${scoreChip(item.consistency && item.consistency.score)}</td>
        <td>${escapeHtml(item.text)}${reasons}</td>`;
      body.appendChild(tr);
    });
    $("quality-section").classList.remove("hidden");
  }

  function renderScenarios(data) {
    const report = data.test_scenarios;
    if (!report) {
      $("scenario-section").classList.add("hidden");
      return;
    }
    $("scenario-meta").textContent =
      `${report.scenario_count || 0} scenario(s) · generated by ${report.generation_mode}. ` +
      ((report.notes || []).join(" "));
    const body = $("scenario-table-body");
    body.innerHTML = "";
    (report.scenarios || []).forEach((scenario) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td><code>${escapeHtml(scenario.scenario_id)}</code></td>
        <td>${escapeHtml(scenario.scenario_type)}</td>
        <td>${escapeHtml(scenario.requirement_id)}<div class="evidence-cite">${escapeHtml(scenario.source_document || "")}</div></td>
        <td>${escapeHtml(scenario.title)}</td>
        <td>${escapeHtml(scenario.expected_result)}</td>
        <td>${escapeHtml(scenario.generated_by)}</td>`;
      body.appendChild(tr);
    });
    $("scenario-section").classList.remove("hidden");
  }

  function traceCell(cell) {
    if (!cell) return "—";
    const detail = [cell.document, cell.excerpt].filter(Boolean).map(escapeHtml).join(": ");
    return `<div class="trace-cell"><strong>${escapeHtml(cell.status || "")}</strong>${detail}</div>`;
  }

  function renderTraceability(data) {
    const matrix = data.traceability;
    if (!matrix) {
      $("traceability-section").classList.add("hidden");
      return;
    }
    $("traceability-meta").textContent =
      `${matrix.row_count || 0} requirement row(s). ` + ((matrix.notes || []).join(" "));
    const body = $("traceability-table-body");
    body.innerHTML = "";
    (matrix.rows || []).forEach((row) => {
      const tr = document.createElement("tr");
      tr.innerHTML = `
        <td>${escapeHtml(row.requirement_id)}</td>
        <td>${escapeHtml(row.source_kind)} / ${escapeHtml(row.source_document)}</td>
        <td>${escapeHtml(row.text)}</td>
        <td>${traceCell(row.brd)}</td>
        <td>${traceCell(row.fsd)}</td>
        <td>${traceCell(row.user_stories)}</td>
        <td>${traceCell(row.design)}</td>
        <td>${traceCell(row.logic_sheet)}</td>
        <td>${traceCell(row.test_scenarios)}</td>`;
      body.appendChild(tr);
    });
    $("traceability-section").classList.remove("hidden");
  }

  function renderNfr(data) {
    const report = data.nfr_report;
    if (!report) {
      $("nfr-section").classList.add("hidden");
      return;
    }
    $("nfr-meta").textContent =
      `${report.covered_count || 0} covered · ${report.partial_count || 0} partial · ${report.missing_count || 0} missing. ` +
      ((report.notes || []).join(" "));
    const container = $("nfr-findings");
    container.innerHTML = "";
    (report.categories || []).forEach((item) => {
      const card = document.createElement("div");
      card.className = "feature-card open";
      const statusClass = { covered: "ok", partial: "partial" }[item.status] || "gap";
      const evidence = (item.evidence || [])
        .map((ev) => `<p class="evidence-cite"><strong>${escapeHtml(ev.artifact_kind)} / ${escapeHtml(ev.document)}</strong>${ev.location ? ` (${escapeHtml(ev.location)})` : ""}: ${escapeHtml(ev.excerpt)}</p>`)
        .join("");
      const flags = (item.vague_flags || []).map((flag) => `<p class="evidence-cite">${escapeHtml(flag)}</p>`).join("");
      card.innerHTML = `
        <div class="feature-card__header">
          <div class="feature-card__title">
            <strong>${escapeHtml(item.category)}</strong>
            <span>${escapeHtml((item.document_references || []).join(" · ") || "No document reference")}</span>
          </div>
          <span class="readiness-pill readiness-pill--${statusClass}">${escapeHtml(item.status)}</span>
        </div>
        <div class="feature-card__body" style="display:block;">
          <p><strong>Recommendation:</strong> ${escapeHtml(item.recommendation)}</p>
          ${flags ? `<p><strong>Vague or unmeasurable:</strong></p>${flags}` : ""}
          ${evidence || "<p><em>No supporting excerpt was found.</em></p>"}
        </div>`;
      container.appendChild(card);
    });
    $("nfr-section").classList.remove("hidden");
  }

  function renderVersionComparison(data) {
    const comparison = data.version_comparison;
    if (!comparison) {
      $("version-section").classList.add("hidden");
      return;
    }
    $("version-meta").textContent =
      `${comparison.older_document} → ${comparison.newer_document} · ` +
      `${comparison.added.length} added · ${comparison.removed.length} removed · ${comparison.changed.length} changed · ` +
      `${comparison.unchanged_count} unchanged.`;
    const container = $("version-findings");
    container.innerHTML = "";
    [
      ["Added requirements", comparison.added, (item) => item.newer_text],
      ["Removed requirements", comparison.removed, (item) => item.older_text],
      ["Changed requirements", comparison.changed, (item) => `Older: ${item.older_text} → Newer: ${item.newer_text}`],
    ].forEach(([title, items, textOf]) => {
      const card = document.createElement("div");
      card.className = "feature-card open";
      const lines = (items || []).map((item) => `<p class="evidence-cite">${escapeHtml(textOf(item))}</p>`).join("")
        || "<p><em>None.</em></p>";
      card.innerHTML = `
        <div class="feature-card__header">
          <div class="feature-card__title"><strong>${escapeHtml(title)}</strong><span>${(items || []).length} item(s)</span></div>
        </div>
        <div class="feature-card__body" style="display:block;">${lines}</div>`;
      container.appendChild(card);
    });
    $("version-section").classList.remove("hidden");
  }

  function renderReport1(data) {
    const report = data.report_1 || { findings: [], notes: [], finding_count: 0 };
    $("report-1-meta").textContent =
      `${data.artifact_count} artifact(s) · ${report.finding_count || 0} finding(s). ` +
      ((report.notes || []).join(" "));
    const container = $("report-1-findings");
    container.innerHTML = "";
    if (!report.findings || !report.findings.length) {
      container.innerHTML = `<div class="feature-card open"><div class="feature-card__body" style="display:block;"><p>${escapeHtml((report.notes || ["No gaps identified."]).join(" "))}</p></div></div>`;
    } else {
      report.findings.forEach((finding) => {
        const card = document.createElement("div");
        card.className = "feature-card open";
        const evidence = (finding.evidence || [])
          .map((item) => `<p class="evidence-cite"><strong>${escapeHtml(item.artifact_kind)} / ${escapeHtml(item.document)}</strong>${item.location ? ` (${escapeHtml(item.location)})` : ""}: ${escapeHtml(item.excerpt)}</p>`)
          .join("");
        card.innerHTML = `
          <div class="feature-card__header">
            <div class="feature-card__title">
              <strong>${escapeHtml(finding.category)}: ${escapeHtml(finding.title)}</strong>
              <span>${escapeHtml(finding.description)}</span>
            </div>
            <span class="severity-pill ${SEVERITY_CLASS[finding.severity] || ""}">${escapeHtml(finding.severity)}</span>
          </div>
          <div class="feature-card__body" style="display:block;">
            <p><strong>Recommendation:</strong> ${escapeHtml(finding.recommendation)}</p>
            ${evidence}
          </div>`;
        container.appendChild(card);
      });
    }
    $("report-1-section").classList.remove("hidden");
  }

  function renderReport2(data) {
    const report = data.report_2;
    $("report-2-meta").textContent =
      `${report.checklist_name} · ${report.covered_count} addressed · ${report.gap_count} gap(s). ` +
      (report.disclaimer || "Readiness assessment only. This is not a compliance certification.") +
      (report.notes || []).filter((note) => note.includes("LLM")).map((note) => ` ${note}`).join("");
    const container = $("report-2-findings");
    container.innerHTML = "";
    const card = document.createElement("div");
    card.className = "feature-card open";
    const rows = (report.results || [])
      .map((item) => {
        const evidence = (item.evidence || [])
          .map((ev) => `${escapeHtml(ev.document)}${ev.location ? ` (${escapeHtml(ev.location)})` : ""}: ${escapeHtml(ev.excerpt)}`)
          .join("<br>");
        const statusClass = { "Addressed": "ok", "Partial": "partial" }[item.status] || "gap";
        const advice = item.status !== "Partial" && item.assessed_by !== "llm" && !(evidence && !item.covered) ? "" : `<div class="evidence-cite"><em>${escapeHtml(item.recommendation)}</em></div>`;
        return `<tr>
          <td>${escapeHtml(item.item_id)}<div class="evidence-cite">${escapeHtml(frameworkLabel(item.framework, item.version))}</div></td>
          <td><strong>${escapeHtml(item.title)}</strong><div class="evidence-cite"><a href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener">${escapeHtml(item.reference)}</a></div></td>
          <td><span class="readiness-pill readiness-pill--${statusClass}">${escapeHtml(item.status || "")}</span>${item.assessed_by === "llm" ? '<div class="evidence-cite">LLM</div>' : ""}</td>
          <td>${escapeHtml(item.expectation)}${evidence ? `<div class="evidence-cite">${evidence}</div>` : ""}${advice}</td>
        </tr>`;
      })
      .join("");
    card.innerHTML = `
      <div class="feature-card__header">
        <div class="feature-card__title">
          <strong>${escapeHtml(report.checklist_name)}</strong>
          <span>Domain: ${escapeHtml(report.domain_label)} · ${escapeHtml((report.framework_names || []).join(", "))}</span>
        </div>
      </div>
      <div class="feature-card__body" style="display:block;">
        <table class="criteria-table">
          <thead><tr><th>ID</th><th>Control</th><th>Status</th><th>Requirement and evidence</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
    container.appendChild(card);
    $("report-2-section").classList.remove("hidden");
  }

  function frameworkLabel(name, version) {
    if (!name) return version || "";
    if (!version || name.includes(version)) return name;
    return `${name} ${version}`;
  }

  function renderFrameworkOptions() {
    const container = $("framework-options");
    if (!container || !standardsLibrary) return;
    const domain = (standardsLibrary.domains || []).find((item) => item.domain_id === $("gap-domain").value);
    container.innerHTML = "";
    if (!domain) return;
    domain.frameworks.forEach((framework) => {
      const label = document.createElement("label");
      label.className = "checkbox-inline";
      const checked = framework.default_selected ? "checked" : "";
      const applicable = framework.selection === "applicable" ? " (applicable)" : "";
      const versionLabel = framework.name.includes(framework.version) ? "" : ` ${framework.version}`;
      label.title = framework.applicability || "";
      label.innerHTML = `<input type="checkbox" value="${escapeHtml(framework.framework_id)}" ${checked} /> ${escapeHtml(framework.name)}${escapeHtml(versionLabel)}${applicable} · ${framework.entries.length} checks`;
      container.appendChild(label);
    });
  }

  function renderLibraryBrowser() {
    const container = $("library-browser");
    if (!container || !standardsLibrary) return;
    $("library-meta").textContent =
      `Library version ${standardsLibrary.library_version}. ${standardsLibrary.disclaimer || ""}`;
    container.innerHTML = "";
    (standardsLibrary.domains || []).forEach((domain) => {
      const group = document.createElement("details");
      group.className = "library-group";
      group.open = domain.domain_id === $("gap-domain").value;
      const total = domain.frameworks.reduce((sum, fw) => sum + fw.entries.length, 0);
      const inner = domain.frameworks.map((framework) => {
        const rows = framework.entries.map((entry) => `<tr>
            <td>${escapeHtml(entry.id)}</td>
            <td><strong>${escapeHtml(entry.title)}</strong><div class="evidence-cite">${escapeHtml(entry.reference)}</div></td>
            <td>${escapeHtml(entry.requirement)}${entry.applicability !== framework.applicability ? `<div class="evidence-cite">${escapeHtml(entry.applicability)}</div>` : ""}</td>
            <td><a href="${escapeHtml(entry.source_url)}" target="_blank" rel="noopener">Source</a></td>
          </tr>`).join("");
        return `<details class="library-group">
          <summary>${escapeHtml(frameworkLabel(framework.name, framework.version))} · ${framework.entries.length} checks</summary>
          <p class="hint">${escapeHtml(framework.applicability)}</p>
          <table class="criteria-table">
            <thead><tr><th>ID</th><th>Control</th><th>Requirement</th><th>Source</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </details>`;
      }).join("");
      group.innerHTML = `<summary><strong>${escapeHtml(domain.label)}</strong> · ${domain.frameworks.length} frameworks, ${total} checks</summary>${inner}`;
      container.appendChild(group);
    });
  }

  async function loadStandardsLibrary() {
    const res = await fetch("/api/standards-library");
    if (!res.ok) return;
    standardsLibrary = await res.json();
    renderFrameworkOptions();
    renderLibraryBrowser();
  }

  async function downloadGapExport(format) {
    const form = lastGapForm || buildRequirementGapFormData();
    form.set("format", format);
    const res = await fetch("/api/requirement-gaps/export", { method: "POST", body: form });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      showReqGapError(data.error || "Export failed.");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = format === "pdf" ? "requirement-gaps.pdf" : "requirement-gaps.xlsx";
    link.click();
    URL.revokeObjectURL(url);
  }

  document.addEventListener("DOMContentLoaded", () => {
    init();
    loadStandardsLibrary();
  });
})();
