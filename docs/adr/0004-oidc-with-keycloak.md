# ADR 0004: OIDC sign-in, Keycloak in development
Status: Proposed | Date: 2026-12-26

## Decision
The API accepts OIDC tokens and verifies signature, issuer, audience and expiry. Tenant, roles and departments come from token claims. Keycloak runs locally.

## Alternatives
Our own password login: we would have to secure passwords and resets.

## Consequences
One more local service. Each client provider (Entra ID, Google Workspace) needs claim mapping; do not assume it supplies tenant or department claims. Removed access lasts until the token expires, so keep tokens short-lived.
