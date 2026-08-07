---
jira_key: PROJ-1108
summary: Data diode ingest pipeline for telemetry batches
status: In Progress
issue_type: Epic
components: Data Ingest, Platform
labels: architecture, air-gapped
document_class: architecture
---

# PROJ-1108: Data diode ingest pipeline for telemetry batches

## Summary

Define the architecture for one-way ingestion of telemetry batches from the low-side collection enclave into the analytics enclave.

## Architecture

### Components

| Component | Role | Zone |
|-----------|------|------|
| `collector-agent` | Batches and signs files | Zone A (low) |
| `diode-writer` | Writes to diode staging | Zone A |
| `diode-reader` | Polls staging, virus scan | Zone B |
| `ingest-orchestrator` | Validates schema, loads warehouse | Zone B |
| `telemetry-warehouse` | Long-term storage | Zone B |

### Data Flow

1. Collector emits NDJSON batches every 15 minutes.
2. Diode writer places files in `staging/outbox/` with SHA-256 sidecar.
3. Reader copies to `staging/inbox/` without ACK path.
4. Orchestrator runs schema validation against `telemetry-v3` contract.

## Requirements

- R1: Maximum batch size 512 MB uncompressed.
- R2: Schema version must be present in batch header.
- R3: Reject batches failing virus scan; quarantine for 30 days.

## Dependencies

- Depends on [[PROJ-1042-saml-bridge-auth]] for operator access to orchestrator UI.
- Blocks [[PROJ-1180-warehouse-retention-policy]].

## Workflow / Procedure

Operators use runbook `RB-INGEST-01` when batches stall in quarantine.

## Evidence

Pilot run on 2025-11-12 processed 1,204 batches with 0 schema failures (see attachment `pilot-results.ndjson` in source export).
