---
jira_key: PROJ-1156
summary: RB-INGEST-01 quarantine recovery runbook
status: Approved
issue_type: Procedure
components: Operations
labels: workflow, procedure
document_class: workflow_procedure
---

# PROJ-1156: RB-INGEST-01 quarantine recovery runbook

## Purpose

Restore stalled telemetry batches from quarantine without breaking one-way diode guarantees.

## Prerequisites

- Operator holds `ingest-admin` role in internal IdP
- Access to `ingest-orchestrator` dashboard (Zone B)
- Current schema bundle `telemetry-v3` installed

## Procedure

### Step 1 — Identify quarantined batch

1. Open dashboard **Ingest > Quarantine**.
2. Record `batch_id`, `failure_reason`, and `quarantine_timestamp`.

### Step 2 — Validate schema drift

1. Compare batch header `schema_version` with deployed contract.
2. If mismatch, escalate to platform team; do not release.

### Step 3 — Reprocess or purge

| Condition | Action |
|-----------|----------|
| Virus scan false positive | Mark `scan_override` with ticket reference |
| Schema valid, transient IO error | Click **Requeue** |
| Corrupt payload | Purge after dual approval |

## Verification

- Batch appears in **Processed** within 2 poll cycles
- Audit log contains `requeue_actor` and `batch_id`

## Related

- Parent architecture: [[PROJ-1108-data-diode-ingest]]
- Auth dependency: [[PROJ-1042-saml-bridge-auth]]
