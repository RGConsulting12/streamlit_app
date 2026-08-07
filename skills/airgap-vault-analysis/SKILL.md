---
name: airgap-vault-analysis
description: Analyze air-gapped Jira and Confluence knowledge vaults for architecture, requirements traceability, interface specs, and coverage gaps. Use when working with mcp-ag, knowledge_vault, traceability reports, or questions about whether requirements are met from local ticket data.
---

# Air-Gapped Vault Analysis

## Overview

Analyze a **local** knowledge vault containing Jira ticket exports and Confluence documents. The vault path stays on the operator's machine — never assume remote access.

## Workflow

```
IMPORT ──→ INDEX ──→ AUDIT ──→ TRACE ──→ ANSWER
```

1. **Import** — `python3 bulk_import.py --source <path> --target-subdir jira|confluence`
2. **Index** — rebuild graph + FTS + traceability (`rebuild_traceability_index` or sidebar)
3. **Audit** — `python3 corpus_audit.py knowledge_vault` for document quality
4. **Trace** — `python3 traceability_report.py knowledge_vault` for requirement coverage
5. **Answer** — use agent tools with bundled skills applied via `skill_bridge.py`

## Required tools (in order of use)

| Question type | Tools |
|---------------|-------|
| How are tickets connected? | `map_ticket_connections`, `get_node_relationships` |
| What are the requirements? | `list_requirements`, `search_knowledge` |
| Is requirement X met? | `trace_requirement`, `analyze_requirement_coverage` |
| What apps/architecture exist? | `search_knowledge` + Systems Architect agent |
| Interface/API details? | `read_source_passage` + Interface Analyst agent |

## Bundled skills to apply

| Vault content | Skill |
|---------------|-------|
| FR/NFR, acceptance criteria | `spec-driven-development` |
| Architecture, components, zones | `documentation-and-adrs` |
| OpenAPI, endpoints, protocols | `api-and-interface-design` |
| Runbooks, workflows | `planning-and-task-breakdown` |
| Verification, test cases | `test-driven-development` |
| Session context discipline | `context-engineering` |
| Assumptions, pushback | `using-agent-skills` |

## Answer rules

1. **Ground in local sources** — cite ticket keys (`PROJ-####`) and paths.
2. **Show connections** — explain Depends on / Blocks / wikilink paths before concluding.
3. **Coverage honesty** — use `met`, `partial`, `unmet`, `unknown`; never claim "all requirements met" without `analyze_requirement_coverage`.
4. **Surface gaps** — conversion artifacts, missing verification, attachment-only evidence.
5. **No internet** — air-gapped only.

## Agents

| Agent | Use for |
|-------|---------|
| Systems Architect | Application map, zones, dependencies |
| Requirements Analyst | FR/NFR extraction, traceability |
| Interface Analyst | API/interface specifications |
| Compliance Auditor | Coverage gaps, verification evidence |
| Planner | Procedures, runbooks, ordered recovery steps |
