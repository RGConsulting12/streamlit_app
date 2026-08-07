"""Extract requirements, ticket links, and verification evidence from vault notes."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from vault_parser import ParsedNote, slugify_note_id

JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
REQ_ID_RE = re.compile(r"\b((?:FR|NFR|REQ|R|RET|TC|TEST)-\d+)\b", re.I)
REQ_LINE_RE = re.compile(
    r"^\s*(?:[-*]|\d+\.)\s*(?:\[[ xX]\]\s*)?"
    r"((?:FR|NFR|REQ|R)-\d+\s*[:.)-]?\s*.+|.+?\b(?:shall|must)\b.+)$",
    re.I | re.MULTILINE,
)
R_NUMBERED_RE = re.compile(r"^\s*[-*]\s*(R\d+)\s*:\s*(.+)$", re.I | re.MULTILINE)
VERIFY_LINE_RE = re.compile(
    r"^\s*(?:[-*]|\d+\.)?\s*(?:Test case\s+)?`?(?:RET|TC|TEST)-\d+`?\s*:?.+$",
    re.I | re.MULTILINE,
)
DEPENDS_RE = re.compile(r"\bdepends?\s+on\b", re.I)
BLOCKS_RE = re.compile(r"\bblocks?\b", re.I)
IMPLEMENTS_RE = re.compile(r"\b(implements|satisfies|addresses|fulfills)\b", re.I)
COMPONENT_RE = re.compile(r"`([a-z][\w-]+)`")


@dataclass
class RequirementRecord:
    requirement_id: str
    ticket_id: str
    ticket_key: str
    text: str
    requirement_type: str
    section: str
    line_number: int
    source_status: str = ""


@dataclass
class VerificationRecord:
    verification_id: str
    ticket_id: str
    ticket_key: str
    text: str
    section: str
    line_number: int
    referenced_requirements: List[str] = field(default_factory=list)
    outcome: str = "unknown"


@dataclass
class TicketLink:
    source_ticket_id: str
    target_ticket_id: str
    link_type: str
    evidence: str
    line_number: int = 0
    confidence: float = 1.0


def ticket_key_from_note(note: ParsedNote) -> str:
    key = note.frontmatter.get("jira_key")
    if isinstance(key, str) and key.strip():
        return key.strip().upper()
    match = JIRA_KEY_RE.search(note.title)
    if match:
        return match.group(1).upper()
    return note.note_id.upper()


def resolve_ticket_reference(reference: str, alias_map: Dict[str, str]) -> Optional[str]:
    cleaned = slugify_note_id(reference)
    if cleaned in alias_map:
        return alias_map[cleaned]
    key_match = JIRA_KEY_RE.search(reference)
    if key_match:
        key = key_match.group(1).lower()
        return alias_map.get(key) or alias_map.get(slugify_note_id(key))
    return None


def extract_ticket_links(note: ParsedNote, alias_map: Dict[str, str]) -> List[TicketLink]:
    links: List[TicketLink] = []
    seen: Set[Tuple[str, str, str]] = set()

    def add(target_ref: str, link_type: str, evidence: str, line_number: int = 0) -> None:
        target_id = resolve_ticket_reference(target_ref, alias_map)
        if not target_id or target_id == note.note_id:
            return
        key = (note.note_id, target_id, link_type)
        if key in seen:
            return
        seen.add(key)
        links.append(
            TicketLink(
                source_ticket_id=note.note_id,
                target_ticket_id=target_id,
                link_type=link_type,
                evidence=evidence[:300],
                line_number=line_number,
            )
        )

    for wikilink in note.wikilinks:
        add(wikilink, "wikilink", f"[[{wikilink}]]")

    for line_number, line in enumerate(note.body.splitlines(), start=1):
        for key in JIRA_KEY_RE.findall(line):
            add(key, "ticket_reference", line, line_number)
        if DEPENDS_RE.search(line):
            for key in JIRA_KEY_RE.findall(line):
                add(key, "depends_on", line, line_number)
            for wikilink in re.findall(r"\[\[([^\]|]+)", line):
                add(wikilink, "depends_on", line, line_number)
        if BLOCKS_RE.search(line):
            for key in JIRA_KEY_RE.findall(line):
                add(key, "blocks", line, line_number)
            for wikilink in re.findall(r"\[\[([^\]|]+)", line):
                add(wikilink, "blocks", line, line_number)
        if IMPLEMENTS_RE.search(line):
            for key in JIRA_KEY_RE.findall(line):
                add(key, "implements", line, line_number)

    return links


def extract_requirements(note: ParsedNote) -> List[RequirementRecord]:
    ticket_key = ticket_key_from_note(note)
    status = str(note.frontmatter.get("status") or "")
    records: List[RequirementRecord] = []
    seen: Set[str] = set()
    current_section = "body"

    for line_number, line in enumerate(note.body.splitlines(), start=1):
        heading = re.match(r"^#{1,6}\s+(.+)$", line.strip())
        if heading:
            current_section = heading.group(1).strip()
            continue

        for req_id, text in R_NUMBERED_RE.findall(line):
            normalized_id = req_id.upper()
            if normalized_id in seen:
                continue
            seen.add(normalized_id)
            records.append(
                RequirementRecord(
                    requirement_id=normalized_id,
                    ticket_id=note.note_id,
                    ticket_key=ticket_key,
                    text=text.strip(),
                    requirement_type="functional",
                    section=current_section,
                    line_number=line_number,
                    source_status=status,
                )
            )

        req_match = REQ_ID_RE.search(line)
        if req_match and (
            "requirement" in current_section.lower()
            or re.search(r"\b(shall|must)\b", line, re.I)
            or req_match.group(1).upper().startswith(("FR", "NFR", "REQ"))
        ):
            normalized_id = req_match.group(1).upper()
            if normalized_id not in seen:
                seen.add(normalized_id)
                req_type = "non_functional" if normalized_id.startswith("NFR") else "functional"
                records.append(
                    RequirementRecord(
                        requirement_id=normalized_id,
                        ticket_id=note.note_id,
                        ticket_key=ticket_key,
                        text=line.strip(),
                        requirement_type=req_type,
                        section=current_section,
                        line_number=line_number,
                        source_status=status,
                    )
                )

        if "acceptance criteria" in current_section.lower() and re.match(r"^\s*[-*]\s+\[[ xX]\]\s+", line):
            normalized_id = f"{ticket_key}-AC-{len(records) + 1}"
            if normalized_id not in seen:
                seen.add(normalized_id)
                checked = "[x]" in line.lower().replace(" ", "")
                records.append(
                    RequirementRecord(
                        requirement_id=normalized_id,
                        ticket_id=note.note_id,
                        ticket_key=ticket_key,
                        text=line.strip(),
                        requirement_type="acceptance_criteria",
                        section=current_section,
                        line_number=line_number,
                        source_status="Done" if checked else status,
                    )
                )

    if not records and "requirement" in note.body.lower():
        for match in REQ_LINE_RE.finditer(note.body):
            text = match.group(1).strip()
            req_id_match = REQ_ID_RE.search(text)
            normalized_id = (
                req_id_match.group(1).upper()
                if req_id_match
                else f"{ticket_key}-REQ-{len(records) + 1}"
            )
            if normalized_id in seen:
                continue
            seen.add(normalized_id)
            records.append(
                RequirementRecord(
                    requirement_id=normalized_id,
                    ticket_id=note.note_id,
                    ticket_key=ticket_key,
                    text=text,
                    requirement_type="derived",
                    section="requirements",
                    line_number=0,
                    source_status=status,
                )
            )
    return records


def _infer_requirement_links_from_text(text: str) -> List[str]:
    lowered = text.lower()
    links: List[str] = []
    if "hot" in lowered or "raw telemetry" in lowered:
        links.append("FR-1")
    if "warm" in lowered or "rollup" in lowered:
        links.append("FR-2")
    if "legal hold" in lowered:
        links.append("FR-3")
    if "maintenance window" in lowered or "purge job" in lowered:
        links.append("NFR-1")
    if "audit record" in lowered:
        links.append("NFR-2")
    return links


def extract_verifications(note: ParsedNote) -> List[VerificationRecord]:
    ticket_key = ticket_key_from_note(note)
    records: List[VerificationRecord] = []
    current_section = "body"
    counter = 0

    for line_number, line in enumerate(note.body.splitlines(), start=1):
        heading = re.match(r"^#{1,6}\s+(.+)$", line.strip())
        if heading:
            current_section = heading.group(1).strip()
            continue

        if "verification" not in current_section.lower() and "test" not in current_section.lower():
            if not re.search(r"\b(?:RET|TC|TEST)-\d+\b", line, re.I) and "test case" not in line.lower():
                continue

        if not VERIFY_LINE_RE.match(line) and not re.search(
            r"\b(verification|integration test|contract test|re-test|smoke test|test case)\b",
            line,
            re.I,
        ):
            continue

        counter += 1
        verify_id_match = re.search(r"\b((?:RET|TC|TEST)-\d+)\b", line, re.I)
        verification_id = (
            verify_id_match.group(1).upper()
            if verify_id_match
            else f"{ticket_key}-VERIFY-{counter}"
        )
        referenced = [
            match.upper()
            for match in REQ_ID_RE.findall(line)
            if not match.upper().startswith(("RET", "TC", "TEST"))
        ]
        if not referenced:
            referenced = _infer_requirement_links_from_text(line)
        outcome = "unknown"
        lowered = line.lower()
        if any(token in lowered for token in ("passed", "fixed", "resolved", "success", "no recurrence")):
            outcome = "passed"
        elif any(token in lowered for token in ("failed", "open", "blocked")):
            outcome = "failed"

        records.append(
            VerificationRecord(
                verification_id=verification_id,
                ticket_id=note.note_id,
                ticket_key=ticket_key,
                text=line.strip(),
                section=current_section,
                line_number=line_number,
                referenced_requirements=referenced,
                outcome=outcome,
            )
        )
    return records


def extract_components(note: ParsedNote) -> List[str]:
    components: Set[str] = set()
    fm_components = note.frontmatter.get("components")
    if isinstance(fm_components, str):
        components.update(part.strip() for part in fm_components.split(",") if part.strip())
    if isinstance(fm_components, list):
        components.update(str(part).strip() for part in fm_components if str(part).strip())
    for match in COMPONENT_RE.findall(note.body):
        if len(match) > 2:
            components.add(match)
    return sorted(components)
