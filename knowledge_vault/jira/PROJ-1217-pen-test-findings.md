---
jira_key: PROJ-1217
summary: FY25 air-gap penetration test findings — relay path
status: Resolved
issue_type: Bug
components: Security
labels: evidence, risk
document_class: evidence_results
---

# PROJ-1217: FY25 penetration test findings — relay path

## Evidence / Results

| Finding ID | Severity | Status | Component |
|------------|----------|--------|-----------|
| PT-25-04 | Medium | Fixed | DMZ relay |
| PT-25-11 | Low | Accepted | SAML metadata endpoint |
| PT-25-19 | High | Fixed | Ingest quarantine ACL |

### PT-25-19 Detail

Quarantine directory allowed read by `batch-reader` service account broader than specification. Patched in release `ingest-orchestrator v2.3.1`.

## Verification

Re-test executed 2025-12-01 — no recurrence of PT-25-19.

## Architecture Impact

Tightened IAM role boundaries documented in [[PROJ-1108-data-diode-ingest]].

## Risk / Issue Management

Residual risk accepted for PT-25-11 with compensating control: metadata only served on management VLAN.
