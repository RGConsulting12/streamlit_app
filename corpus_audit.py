#!/usr/bin/env python3
"""Audit markdown corpus quality and classify documents like a Jira/Confluence export review."""

from __future__ import annotations

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List

from vault_parser import HEADING_RE, parse_markdown_note, split_frontmatter

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt"}

CLASSIFICATION_RULES: List[tuple[str, re.Pattern[str]]] = [
    ("interface_specification", re.compile(r"\b(interface specification|openapi|endpoint|request / response|api gateway)\b", re.I)),
    ("architecture", re.compile(r"\b(architecture|component|data flow|zone [a-z]|namespace|diagram)\b", re.I)),
    ("workflow_procedure", re.compile(r"\b(procedure|runbook|step [0-9]|prerequisites|workflow)\b", re.I)),
    ("requirements", re.compile(r"\b(requirements|acceptance criteria|FR-[0-9]|NFR-[0-9]|shall|must)\b", re.I)),
    ("test_verification", re.compile(r"\b(verification|test case|integration test|contract test|smoke test)\b", re.I)),
    ("evidence_results", re.compile(r"\b(evidence|results|finding id|pilot run|penetration test|re-test)\b", re.I)),
    ("risk_issue_management", re.compile(r"\b(risk|issue management|severity|likelihood|impact|mitigation|decision)\b", re.I)),
]


@dataclass
class AuditResult:
    path: Path
    word_count: int
    classification: str
    has_headings: bool
    strong_heading_structure: bool
    requirements_bearing: bool
    verification_bearing: bool
    interface_bearing: bool
    workflow_bearing: bool
    architecture_bearing: bool
    decision_bearing: bool
    risk_bearing: bool
    evidence_bearing: bool
    figure_or_attachment_dependent: bool
    conversion_findings: bool
    unstructured_large_document: bool
    ready_for_section_extraction: bool
    ready_with_review_flags: bool
    manual_review_required: bool
    error: str = ""


def iter_files(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        if "_system" in path.parts:
            continue
        yield path


def classify_text(text: str, frontmatter: Dict) -> str:
    declared = str(frontmatter.get("document_class") or "").strip().lower()
    if declared:
        return declared
    scores = Counter()
    for label, pattern in CLASSIFICATION_RULES:
        if pattern.search(text):
            scores[label] += 1
    if scores:
        return scores.most_common(1)[0][0]
    return "unknown"


def audit_file(path: Path) -> AuditResult:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        frontmatter, body = split_frontmatter(raw)
        note = parse_markdown_note(path, raw)
        text = note.searchable_text
        words = re.findall(r"\b[\w'-]+\b", text)
        headings = HEADING_RE.findall(body)
        has_headings = bool(headings)
        strong_heading_structure = len(headings) >= 2 and any(len(level) <= 3 for level, _ in headings)
        requirements_bearing = bool(re.search(r"\b(requirements|acceptance criteria|FR-|NFR-)\b", text, re.I))
        verification_bearing = bool(re.search(r"\b(verification|test case|integration test)\b", text, re.I))
        interface_bearing = bool(re.search(r"\b(interface|endpoint|openapi|protocol|port)\b", text, re.I))
        workflow_bearing = bool(re.search(r"\b(procedure|runbook|step [0-9]|workflow)\b", text, re.I))
        architecture_bearing = bool(re.search(r"\b(architecture|component|data flow|zone)\b", text, re.I))
        decision_bearing = bool(re.search(r"\b(decision|rationale|deferred|approved)\b", text, re.I))
        risk_bearing = bool(re.search(r"\b(risk|severity|mitigation|impact)\b", text, re.I))
        evidence_bearing = bool(re.search(r"\b(evidence|finding|pilot|results)\b", text, re.I))
        figure_or_attachment_dependent = bool(
            re.search(r"\b(attachment|screenshot|figure|see attached)\b", text, re.I)
        )
        conversion_findings = bool(
            re.search(r"\b(conversion artifact|missing sections|not extracted|extra spaces)\b", text, re.I)
            or (len(words) > 80 and not has_headings)
        )
        unstructured_large_document = len(words) >= 120 and not strong_heading_structure
        classification = classify_text(text, frontmatter)
        ready_for_section_extraction = has_headings and len(note.sections) >= 2 and not unstructured_large_document
        ready_with_review_flags = ready_for_section_extraction and (
            conversion_findings or figure_or_attachment_dependent
        )
        manual_review_required = (
            classification == "unknown"
            and unstructured_large_document
        ) or bool(re.search(r"\bmanual review\b", text, re.I))
        return AuditResult(
            path=path,
            word_count=len(words),
            classification=classification,
            has_headings=has_headings,
            strong_heading_structure=strong_heading_structure,
            requirements_bearing=requirements_bearing,
            verification_bearing=verification_bearing,
            interface_bearing=interface_bearing,
            workflow_bearing=workflow_bearing,
            architecture_bearing=architecture_bearing,
            decision_bearing=decision_bearing,
            risk_bearing=risk_bearing,
            evidence_bearing=evidence_bearing,
            figure_or_attachment_dependent=figure_or_attachment_dependent,
            conversion_findings=conversion_findings,
            unstructured_large_document=unstructured_large_document,
            ready_for_section_extraction=ready_for_section_extraction,
            ready_with_review_flags=ready_with_review_flags,
            manual_review_required=manual_review_required,
        )
    except Exception as exc:
        return AuditResult(
            path=path,
            word_count=0,
            classification="failed",
            has_headings=False,
            strong_heading_structure=False,
            requirements_bearing=False,
            verification_bearing=False,
            interface_bearing=False,
            workflow_bearing=False,
            architecture_bearing=False,
            decision_bearing=False,
            risk_bearing=False,
            evidence_bearing=False,
            figure_or_attachment_dependent=False,
            conversion_findings=False,
            unstructured_large_document=False,
            ready_for_section_extraction=False,
            ready_with_review_flags=False,
            manual_review_required=True,
            error=str(exc),
        )


def pct(count: int, total: int) -> str:
    if total == 0:
        return "0.00%"
    return f"{(count / total) * 100:6.2f}%"


def render_report(results: List[AuditResult]) -> str:
    audited = [item for item in results if not item.error]
    failed = [item for item in results if item.error]
    total = len(results)
    total_words = sum(item.word_count for item in audited)
    classifications = Counter(item.classification for item in audited)

    readiness = "READY"
    if failed:
        readiness = "BLOCKED — FAILED FILES"
    elif any(item.manual_review_required for item in audited):
        readiness = "READY WITH MANUAL REVIEW ITEMS"
    elif sum(1 for item in audited if item.conversion_findings) > total * 0.5:
        readiness = "READY WITH DOCUMENT QUALITY GAPS"

    lines = [
        f"FILES AUDITED: {len(audited)}",
        f"FILES FAILED: {len(failed)}",
        f"FILES EXCLUDED: 0",
        f"TOTAL WORDS: {total_words}",
        f"CORPUS READINESS: {readiness}",
        "",
        "CLASSIFICATIONS",
    ]
    for label, count in classifications.most_common():
        lines.append(f"{label:30} {count:4} ({pct(count, len(audited))})")

    coverage_fields = [
        ("With Recognizable Headings", lambda item: item.has_headings),
        ("With Strong Heading Structure", lambda item: item.strong_heading_structure),
        ("Requirements Bearing", lambda item: item.requirements_bearing),
        ("Verification Bearing", lambda item: item.verification_bearing),
        ("Interface Bearing", lambda item: item.interface_bearing),
        ("Workflow Bearing", lambda item: item.workflow_bearing),
        ("Architecture Bearing", lambda item: item.architecture_bearing),
        ("Decision Bearing", lambda item: item.decision_bearing),
        ("Risk Bearing", lambda item: item.risk_bearing),
        ("Evidence Bearing", lambda item: item.evidence_bearing),
        ("Figure Or Attachment Dependent", lambda item: item.figure_or_attachment_dependent),
        ("With Conversion Findings", lambda item: item.conversion_findings),
        ("Unstructured Large Documents", lambda item: item.unstructured_large_document),
        ("Ready For Section Extraction", lambda item: item.ready_for_section_extraction),
        ("Ready With Review Flags", lambda item: item.ready_with_review_flags),
        ("Manual Review Required", lambda item: item.manual_review_required),
    ]
    lines.extend(["", "COVERAGE"])
    for label, predicate in coverage_fields:
        count = sum(1 for item in audited if predicate(item))
        lines.append(f"{label:40} {count:4} ({pct(count, len(audited))})")

    if failed:
        lines.extend(["", "FAILURES"])
        for item in failed:
            lines.append(f"- {item.path}: {item.error}")

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a markdown knowledge vault corpus.")
    parser.add_argument("vault", nargs="?", default="knowledge_vault", help="Vault directory path")
    args = parser.parse_args()
    root = Path(args.vault).resolve()
    results = [audit_file(path) for path in iter_files(root)]
    print(render_report(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
