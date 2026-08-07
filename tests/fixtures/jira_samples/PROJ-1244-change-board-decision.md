---
jira_key: PROJ-1244
summary: Change board decision — defer external certificate auto-rotation
status: Approved
issue_type: Decision
components: Security, Operations
labels: decision, risk
document_class: risk_issue_management
---

# PROJ-1244: Change board decision — defer certificate auto-rotation

## Decision

Auto-rotation for external-facing relay certificates is **deferred** until FY26 due to air-gapped bundle transfer constraints.

## Rationale

- Manual import window requires 2-person control
- No approved unattended transfer path from high-side CA

## Risk

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Expired relay cert | Medium | High | 30-day expiry alerts, runbook RB-CERT-02 |
| Operator error on import | Low | Medium | Dual approval + checksum validation |

## Workflow

Follow [[PROJ-1156-rb-ingest-runbook]] escalation path when ingest blocked by cert issues.

## Requirements Trace

Implements exception to NFR in [[PROJ-1180-warehouse-retention-policy]] maintenance controls for cert-adjacent jobs.
