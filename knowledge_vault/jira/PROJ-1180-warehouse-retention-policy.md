---
jira_key: PROJ-1180
summary: Telemetry warehouse retention and purge policy
status: Open
issue_type: Task
components: Data Platform
labels: requirements, compliance
document_class: requirements
---

# PROJ-1180: Telemetry warehouse retention and purge policy

## Requirements

### Functional

- FR-1: Hot tier retains 90 days of raw telemetry events.
- FR-2: Warm tier aggregates rollups for 24 months.
- FR-3: Legal hold flag prevents purge regardless of tier.

### Non-Functional

- NFR-1: Purge jobs run only during maintenance window `SUN 02:00-06:00 UTC`.
- NFR-2: Purge audit records retained 7 years.

## Architecture Bearing

Warehouse partitions by `ingest_date` aligned with [[PROJ-1108-data-diode-ingest]] batch boundaries.

## Verification

- Test case `RET-01`: synthetic events purged after hot window
- Test case `RET-02`: legal hold blocks purge job

## Risk

Incorrect purge configuration is **high** impact; requires change board approval.
