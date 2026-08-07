"""
Load bundled workspace skills for the air-gapped vault assistant.

All skills live under ./skills/ next to this file — no parent-directory imports.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

SKILLS_ROOT = Path(__file__).resolve().parent / "skills"

SKILL_MAP: Dict[str, List[str]] = {
    "requirements": [
        "spec-driven-development",
        "planning-and-task-breakdown",
        "using-agent-skills",
    ],
    "architecture": [
        "documentation-and-adrs",
        "context-engineering",
        "using-agent-skills",
    ],
    "interface": [
        "api-and-interface-design",
        "documentation-and-adrs",
        "using-agent-skills",
    ],
    "procedure": [
        "planning-and-task-breakdown",
        "documentation-and-adrs",
    ],
    "evidence": [
        "test-driven-development",
        "spec-driven-development",
        "using-agent-skills",
    ],
    "coverage": [
        "spec-driven-development",
        "planning-and-task-breakdown",
        "using-agent-skills",
    ],
    "general": [
        "context-engineering",
        "using-agent-skills",
    ],
}

INTENT_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("coverage", re.compile(r"\b(coverage|met|unmet|gap|traceability|satisfied|fulfilled)\b", re.I)),
    ("requirements", re.compile(r"\b(requirement|FR-|NFR-|acceptance criteria|shall|must)\b", re.I)),
    ("interface", re.compile(r"\b(interface|openapi|endpoint|api|contract|protocol)\b", re.I)),
    ("architecture", re.compile(r"\b(architecture|component|system design|topology|air[- ]?gapped|deployment)\b", re.I)),
    ("procedure", re.compile(r"\b(procedure|runbook|workflow|process|step[s]?)\b", re.I)),
    ("evidence", re.compile(r"\b(evidence|verification|test case|pen test|audit|finding)\b", re.I)),
]

AGENT_SKILL_MAP: Dict[str, List[str]] = {
    "architect": ["architecture", "documentation-and-adrs", "context-engineering"],
    "requirements_analyst": ["requirements", "spec-driven-development", "planning-and-task-breakdown"],
    "interface_analyst": ["interface", "api-and-interface-design", "documentation-and-adrs"],
    "compliance_auditor": ["coverage", "evidence", "test-driven-development", "spec-driven-development"],
    "planner": ["procedure", "planning-and-task-breakdown"],
    "researcher": ["general", "context-engineering", "documentation-and-adrs"],
}


def _skill_path(skill_id: str) -> Path:
    return SKILLS_ROOT / skill_id / "SKILL.md"


def _extract_skill_sections(skill_id: str, max_chars: int = 1800) -> str:
    path = _skill_path(skill_id)
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            text = parts[2].strip()
    chunks: List[str] = []
    for heading in ("## Overview", "## When to Use", "## The Process", "## Core Operating Behaviors", "## The Gated Workflow"):
        match = re.search(rf"{re.escape(heading)}\n(.*?)(?=\n## |\Z)", text, re.S)
        if match:
            chunks.append(f"### {skill_id} — {heading.lstrip('#').strip()}\n{match.group(1).strip()}")
    body = "\n\n".join(chunks).strip() or text[:max_chars]
    return body[:max_chars]


def detect_intents(query: str) -> List[str]:
    intents: List[str] = []
    for name, pattern in INTENT_PATTERNS:
        if pattern.search(query):
            intents.append(name)
    return intents or ["general"]


def resolve_skill_ids(query: str, agent_name: Optional[str] = None) -> List[str]:
    skill_ids: List[str] = []
    for intent in detect_intents(query):
        for skill_id in SKILL_MAP.get(intent, []):
            if skill_id not in skill_ids:
                skill_ids.append(skill_id)
    if agent_name:
        for skill_id in AGENT_SKILL_MAP.get(agent_name, []):
            if skill_id not in skill_ids:
                skill_ids.append(skill_id)
    return skill_ids[:5]


def get_skill_guidance(query: str, agent_name: Optional[str] = None) -> str:
    skill_ids = resolve_skill_ids(query, agent_name)
    sections: List[str] = [
        "Apply these workspace skills while working only with local vault data. "
        "Do not use internet search. Cite ticket keys and source paths."
    ]
    for skill_id in skill_ids:
        excerpt = _extract_skill_sections(skill_id)
        if excerpt:
            sections.append(excerpt)
    if len(sections) == 1:
        sections.append(
            "Default: treat vault tickets as source of truth; surface assumptions; "
            "distinguish confirmed facts from inference."
        )
    return "\n\n".join(sections)


def list_available_skills() -> List[str]:
    if not SKILLS_ROOT.exists():
        return []
    found: List[str] = []
    for path in sorted(SKILLS_ROOT.glob("*/SKILL.md")):
        skill_id = path.parent.name
        if skill_id not in found:
            found.append(skill_id)
    return found


# Backward-compatible alias
list_available_hub_skills = list_available_skills
