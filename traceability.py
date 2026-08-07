"""Requirements traceability, ticket connection mapping, and coverage analysis."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

from traceability_extract import (
    RequirementRecord,
    TicketLink,
    VerificationRecord,
    extract_components,
    extract_requirements,
    extract_ticket_links,
    extract_verifications,
    ticket_key_from_note,
)
from vault_indexer import _iter_markdown_files, ensure_vault_layout
from vault_parser import parse_markdown_note, slugify_note_id

TRACEABILITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS requirements (
    requirement_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    ticket_key TEXT,
    text TEXT,
    requirement_type TEXT,
    section TEXT,
    line_number INTEGER,
    source_status TEXT,
    PRIMARY KEY (requirement_id, ticket_id)
);
CREATE TABLE IF NOT EXISTS verifications (
    verification_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    ticket_key TEXT,
    text TEXT,
    section TEXT,
    line_number INTEGER,
    referenced_requirements_json TEXT,
    outcome TEXT,
    PRIMARY KEY (verification_id, ticket_id)
);
CREATE TABLE IF NOT EXISTS ticket_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_ticket_id TEXT NOT NULL,
    target_ticket_id TEXT NOT NULL,
    link_type TEXT NOT NULL,
    evidence TEXT,
    line_number INTEGER,
    confidence REAL
);
CREATE TABLE IF NOT EXISTS components (
    ticket_id TEXT NOT NULL,
    component TEXT NOT NULL,
    PRIMARY KEY (ticket_id, component)
);
CREATE INDEX IF NOT EXISTS idx_req_ticket ON requirements(ticket_id);
CREATE INDEX IF NOT EXISTS idx_verify_ticket ON verifications(ticket_id);
CREATE INDEX IF NOT EXISTS idx_links_source ON ticket_links(source_ticket_id);
CREATE INDEX IF NOT EXISTS idx_links_target ON ticket_links(target_ticket_id);
"""


@dataclass
class RequirementCoverage:
    requirement_id: str
    ticket_id: str
    ticket_key: str
    text: str
    requirement_type: str
    coverage_status: str
    confidence: float
    supporting_tickets: List[str] = field(default_factory=list)
    supporting_verifications: List[str] = field(default_factory=list)
    missing_evidence: List[str] = field(default_factory=list)
    connection_paths: List[List[str]] = field(default_factory=list)


class TraceabilityEngine:
    def __init__(self, vault_root: Path):
        self.vault_root = vault_root.resolve()
        ensure_vault_layout(self.vault_root)
        self.database_path = self.vault_root / "_system" / "traceability.sqlite"
        self.notes = [parse_markdown_note(path) for path in _iter_markdown_files(self.vault_root)]
        self.alias_map = self._build_alias_map()
        self.requirements = self._collect_requirements()
        self.verifications = self._collect_verifications()
        self.links = self._collect_links()
        self.components = self._collect_components()

    def _build_alias_map(self) -> Dict[str, str]:
        mapping: Dict[str, str] = {}
        for note in self.notes:
            mapping[note.note_id] = note.note_id
            mapping[slugify_note_id(note.title)] = note.note_id
            mapping[ticket_key_from_note(note).lower()] = note.note_id
            mapping[slugify_note_id(ticket_key_from_note(note))] = note.note_id
            for alias in note.aliases:
                mapping[slugify_note_id(alias)] = note.note_id
            mapping[note.path.stem.lower()] = note.note_id
        return mapping

    def _collect_requirements(self) -> List[RequirementRecord]:
        records: List[RequirementRecord] = []
        for note in self.notes:
            records.extend(extract_requirements(note))
        return records

    def _collect_verifications(self) -> List[VerificationRecord]:
        records: List[VerificationRecord] = []
        for note in self.notes:
            records.extend(extract_verifications(note))
        return records

    def _collect_links(self) -> List[TicketLink]:
        records: List[TicketLink] = []
        for note in self.notes:
            records.extend(extract_ticket_links(note, self.alias_map))
        return records

    def _collect_components(self) -> Dict[str, List[str]]:
        result: Dict[str, List[str]] = {}
        for note in self.notes:
            result[note.note_id] = extract_components(note)
        return result

    def rebuild_index(self) -> Dict[str, Any]:
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executescript(TRACEABILITY_SCHEMA)
            connection.execute("DELETE FROM requirements")
            connection.execute("DELETE FROM verifications")
            connection.execute("DELETE FROM ticket_links")
            connection.execute("DELETE FROM components")
            for req in self.requirements:
                connection.execute(
                    """
                    INSERT INTO requirements
                    (requirement_id, ticket_id, ticket_key, text, requirement_type, section, line_number, source_status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        req.requirement_id,
                        req.ticket_id,
                        req.ticket_key,
                        req.text,
                        req.requirement_type,
                        req.section,
                        req.line_number,
                        req.source_status,
                    ),
                )
            for verify in self.verifications:
                connection.execute(
                    """
                    INSERT INTO verifications
                    (verification_id, ticket_id, ticket_key, text, section, line_number, referenced_requirements_json, outcome)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        verify.verification_id,
                        verify.ticket_id,
                        verify.ticket_key,
                        verify.text,
                        verify.section,
                        verify.line_number,
                        json.dumps(verify.referenced_requirements),
                        verify.outcome,
                    ),
                )
            for link in self.links:
                connection.execute(
                    """
                    INSERT INTO ticket_links
                    (source_ticket_id, target_ticket_id, link_type, evidence, line_number, confidence)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        link.source_ticket_id,
                        link.target_ticket_id,
                        link.link_type,
                        link.evidence,
                        link.line_number,
                        link.confidence,
                    ),
                )
            for ticket_id, comps in self.components.items():
                for component in comps:
                    connection.execute(
                        "INSERT INTO components (ticket_id, component) VALUES (?, ?)",
                        (ticket_id, component),
                    )
            connection.commit()
        finally:
            connection.close()
        return {
            "status": "success",
            "requirements": len(self.requirements),
            "verifications": len(self.verifications),
            "ticket_links": len(self.links),
            "tickets_indexed": len(self.notes),
            "database_path": str(self.database_path),
            "indexed_at": datetime.now(timezone.utc).isoformat(),
        }

    def map_ticket_connections(
        self,
        ticket_id: str,
        *,
        max_depth: int = 2,
    ) -> Dict[str, Any]:
        resolved = self._resolve_ticket_id(ticket_id)
        if not resolved:
            return {"status": "not_found", "ticket_id": ticket_id}

        outgoing = self._links_for(resolved, direction="outgoing")
        incoming = self._links_for(resolved, direction="incoming")
        graph = self._expand_graph(resolved, max_depth=max_depth)
        note = self._note_by_id(resolved)
        return {
            "status": "success",
            "ticket_id": resolved,
            "ticket_key": ticket_key_from_note(note) if note else resolved,
            "title": note.title if note else "",
            "components": self.components.get(resolved, []),
            "requirements_count": sum(1 for req in self.requirements if req.ticket_id == resolved),
            "verifications_count": sum(1 for ver in self.verifications if ver.ticket_id == resolved),
            "outgoing_links": [asdict(link) for link in outgoing],
            "incoming_links": [asdict(link) for link in incoming],
            "connected_tickets": graph,
        }

    def list_requirements(
        self,
        *,
        ticket_id: Optional[str] = None,
        requirement_type: Optional[str] = None,
        limit: int = 200,
    ) -> Dict[str, Any]:
        items = self.requirements
        if ticket_id:
            resolved = self._resolve_ticket_id(ticket_id)
            items = [req for req in items if req.ticket_id == resolved]
        if requirement_type:
            items = [req for req in items if req.requirement_type == requirement_type]
        return {
            "status": "success",
            "count": min(len(items), limit),
            "requirements": [asdict(req) for req in items[:limit]],
        }

    def trace_requirement(self, requirement_id: str) -> Dict[str, Any]:
        matches = [
            req for req in self.requirements if req.requirement_id.upper() == requirement_id.upper()
        ]
        if not matches:
            return {"status": "not_found", "requirement_id": requirement_id}
        coverage = [self._coverage_for_requirement(req) for req in matches]
        return {
            "status": "success",
            "requirement_id": requirement_id.upper(),
            "matches": [asdict(row) for row in coverage],
        }

    def analyze_coverage(self) -> Dict[str, Any]:
        coverage_rows = [self._coverage_for_requirement(req) for req in self.requirements]
        summary = defaultdict(int)
        for row in coverage_rows:
            summary[row.coverage_status] += 1
        gaps = [
            asdict(row)
            for row in coverage_rows
            if row.coverage_status in {"unmet", "partial", "unknown"}
        ]
        return {
            "status": "success",
            "requirements_total": len(coverage_rows),
            "summary": dict(summary),
            "coverage_percent": round(
                (summary.get("met", 0) / len(coverage_rows)) * 100, 2
            ) if coverage_rows else 0.0,
            "gaps": gaps,
            "ticket_graph": {
                "tickets": len(self.notes),
                "links": len(self.links),
                "components": len({c for comps in self.components.values() for c in comps}),
            },
        }

    def _coverage_for_requirement(self, req: RequirementRecord) -> RequirementCoverage:
        local_verifications = [
            ver
            for ver in self.verifications
            if ver.ticket_id == req.ticket_id
            and (
                req.requirement_id in ver.referenced_requirements
                or self._text_overlap(req.text, ver.text)
            )
        ]
        linked_ticket_ids = self._related_ticket_ids(req.ticket_id, max_depth=2)
        remote_verifications: List[VerificationRecord] = []
        supporting_tickets: List[str] = []
        for ticket_id in linked_ticket_ids:
            ticket_verifications = [
                ver
                for ver in self.verifications
                if ver.ticket_id == ticket_id
                and (
                    req.requirement_id in ver.referenced_requirements
                    or self._text_overlap(req.text, ver.text)
                    or self._text_overlap(req.ticket_key, ver.text)
                )
            ]
            if ticket_verifications:
                supporting_tickets.append(ticket_id)
                remote_verifications.extend(ticket_verifications)

        all_verifications = local_verifications + remote_verifications
        passed = [ver for ver in all_verifications if ver.outcome == "passed"]
        status = "unknown"
        confidence = 0.35
        missing: List[str] = []

        if req.requirement_type == "acceptance_criteria" and "[x]" in req.text.lower().replace(" ", ""):
            status = "met"
            confidence = 0.9
        elif passed:
            status = "met"
            confidence = 0.85
        elif all_verifications:
            status = "partial"
            confidence = 0.6
            missing.append("Verification exists but no explicit pass/fix outcome was detected.")
        elif self._ticket_has_evidence(note := self._note_by_id(req.ticket_id), req):
            status = "partial"
            confidence = 0.5
            missing.append("Evidence text exists but no formal verification artifact was linked.")
        elif req.source_status.lower() in {"done", "resolved", "approved", "closed"}:
            status = "partial"
            confidence = 0.55
            missing.append("Ticket is closed but no linked verification artifact was found.")
        else:
            status = "unmet"
            confidence = 0.75
            missing.append("No verification or evidence linked to this requirement.")

        if not self._links_for(req.ticket_id, direction="both"):
            missing.append("Requirement ticket has no documented links to architecture or dependent tickets.")

        paths = self._paths_to_verification(req.ticket_id, supporting_tickets)
        return RequirementCoverage(
            requirement_id=req.requirement_id,
            ticket_id=req.ticket_id,
            ticket_key=req.ticket_key,
            text=req.text,
            requirement_type=req.requirement_type,
            coverage_status=status,
            confidence=confidence,
            supporting_tickets=supporting_tickets,
            supporting_verifications=[ver.verification_id for ver in all_verifications],
            missing_evidence=missing,
            connection_paths=paths,
        )

    def _resolve_ticket_id(self, ticket_ref: str) -> Optional[str]:
        cleaned = ticket_ref.strip()
        if cleaned in self.alias_map:
            return self.alias_map[cleaned]
        slug = slugify_note_id(cleaned)
        return self.alias_map.get(slug)

    def _note_by_id(self, ticket_id: str):
        for note in self.notes:
            if note.note_id == ticket_id:
                return note
        return None

    def _links_for(self, ticket_id: str, *, direction: str) -> List[TicketLink]:
        if direction == "outgoing":
            return [link for link in self.links if link.source_ticket_id == ticket_id]
        if direction == "incoming":
            return [link for link in self.links if link.target_ticket_id == ticket_id]
        return [
            link
            for link in self.links
            if link.source_ticket_id == ticket_id or link.target_ticket_id == ticket_id
        ]

    def _related_ticket_ids(self, ticket_id: str, *, max_depth: int) -> Set[str]:
        visited = {ticket_id}
        frontier = {ticket_id}
        for _ in range(max_depth):
            next_frontier: Set[str] = set()
            for current in frontier:
                for link in self._links_for(current, direction="both"):
                    other = (
                        link.target_ticket_id
                        if link.source_ticket_id == current
                        else link.source_ticket_id
                    )
                    if other not in visited:
                        visited.add(other)
                        next_frontier.add(other)
            frontier = next_frontier
        visited.discard(ticket_id)
        return visited

    def _expand_graph(self, ticket_id: str, *, max_depth: int) -> Dict[str, Any]:
        nodes: Dict[str, Dict[str, Any]] = {}
        edges: List[Dict[str, Any]] = []
        queue = [(ticket_id, 0)]
        seen = {ticket_id}
        while queue:
            current, depth = queue.pop(0)
            note = self._note_by_id(current)
            nodes[current] = {
                "ticket_id": current,
                "ticket_key": ticket_key_from_note(note) if note else current,
                "title": note.title if note else current,
                "depth": depth,
            }
            if depth >= max_depth:
                continue
            for link in self._links_for(current, direction="both"):
                other = (
                    link.target_ticket_id
                    if link.source_ticket_id == current
                    else link.source_ticket_id
                )
                edges.append(
                    {
                        "source": link.source_ticket_id,
                        "target": link.target_ticket_id,
                        "link_type": link.link_type,
                        "evidence": link.evidence,
                    }
                )
                if other not in seen:
                    seen.add(other)
                    queue.append((other, depth + 1))
        return {
            "nodes": list(nodes.values()),
            "edges": edges,
        }

    def _ticket_has_evidence(self, note, req: RequirementRecord) -> bool:
        if note is None:
            return False
        for section in note.sections:
            if "evidence" in section.title.lower():
                if self._text_overlap(req.text, section.body) or self._text_overlap(req.requirement_id, section.body):
                    return True
        return "evidence" in note.body.lower() and self._text_overlap(req.text, note.body)

    def _paths_to_verification(self, source_ticket: str, targets: Iterable[str]) -> List[List[str]]:
        paths: List[List[str]] = []
        for target in targets:
            path = self._shortest_path(source_ticket, target)
            if path:
                paths.append(path)
        return paths

    def _shortest_path(self, start: str, end: str) -> List[str]:
        if start == end:
            return [start]
        queue: List[List[str]] = [[start]]
        visited = {start}
        while queue:
            path = queue.pop(0)
            current = path[-1]
            for link in self._links_for(current, direction="both"):
                neighbor = (
                    link.target_ticket_id
                    if link.source_ticket_id == current
                    else link.source_ticket_id
                )
                if neighbor in visited:
                    continue
                next_path = path + [neighbor]
                if neighbor == end:
                    return next_path
                visited.add(neighbor)
                queue.append(next_path)
        return []

    @staticmethod
    def _text_overlap(left: str, right: str) -> bool:
        left_tokens = {token for token in re_find_words(left) if len(token) > 3}
        right_tokens = {token for token in re_find_words(right) if len(token) > 3}
        if not left_tokens or not right_tokens:
            return False
        return len(left_tokens & right_tokens) >= 2


def re_find_words(text: str) -> Set[str]:
    import re

    return set(re.findall(r"[a-z0-9]+", text.lower()))


def rebuild_traceability(vault_directory: str | Path) -> Dict[str, Any]:
    engine = TraceabilityEngine(Path(vault_directory))
    return engine.rebuild_index()


def analyze_requirement_coverage(vault_directory: str | Path) -> Dict[str, Any]:
    engine = TraceabilityEngine(Path(vault_directory))
    engine.rebuild_index()
    return engine.analyze_coverage()
