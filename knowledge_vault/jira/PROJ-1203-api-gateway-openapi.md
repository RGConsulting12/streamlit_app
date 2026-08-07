---
jira_key: PROJ-1203
summary: Internal API gateway OpenAPI surface for application registry
status: Done
issue_type: Technical Task
components: API Gateway, Application Registry
labels: interface, openapi
document_class: interface_specification
---

# PROJ-1203: Internal API gateway OpenAPI surface

## Interface Specification

Base URL (Zone B): `https://api.internal.local/registry/v1`

### Operations

#### `GET /applications`

Returns registered air-gapped applications and ownership metadata.

```json
{
  "items": [
    {
      "id": "app-telemetry-ingest",
      "name": "Telemetry Ingest",
      "owner": "platform-team",
      "zone": "B",
      "dependencies": ["auth-gateway", "telemetry-warehouse"]
    }
  ]
}
```

#### `POST /applications`

Creates registry entry. Requires mTLS client cert issued by internal CA.

## Architecture

Gateway terminates mTLS and forwards JWT from [[PROJ-1042-saml-bridge-auth]] to backend services.

## Test Verification

Contract tests in `registry-api/tests/openapi_contract_test.py` — 14 operations covered.
