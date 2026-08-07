---
jira_key: PROJ-1042
summary: Implement SAML bridge for air-gapped authentication zone
status: Done
issue_type: Story
components: Authentication, IAM
labels: air-gapped, security, interface_specification
document_class: interface_specification
---

# PROJ-1042: Implement SAML bridge for air-gapped authentication zone

## Description

Deploy a SAML 2.0 identity bridge between the DMZ relay and the internal IdP so operators can authenticate without outbound internet access.

## Interface Specification

| Endpoint | Direction | Protocol | Port | Notes |
|----------|-----------|----------|------|-------|
| `/saml/sso` | Inbound from relay | HTTPS | 443 | Metadata at `/saml/metadata` |
| `/saml/acs` | Internal callback | HTTPS | 8443 | Validates signed assertions only |
| `idp.internal.local` | Outbound | LDAPS | 636 | Read-only group membership |

### Request / Response Contract

- Assertion consumer expects `NameID` format `emailAddress`
- Session TTL: 8 hours, sliding renewal disabled in air-gapped mode
- Error codes: `AUTH-401` invalid signature, `AUTH-403` group not authorized

## Architecture

The bridge runs as a sidecar to `auth-gateway` in the **Zone B** Kubernetes namespace. No direct route exists from Zone B to external SaaS IdPs.

```
[Operator] -> [DMZ Relay] -> [SAML Bridge] -> [Internal IdP]
                                  |
                                  v
                            [Session Store - Redis]
```

## Acceptance Criteria

- [ ] SSO succeeds with test IdP metadata bundle
- [ ] Failed assertions are logged to `auth-audit` index
- [ ] No egress beyond approved relay hosts

## Verification

Integration test `TestSAMLBridgeAirGapped` in `auth-gateway/tests/integration/saml_test.go`.

## Risks

- Certificate rotation requires manual bundle import in air-gapped environments.
