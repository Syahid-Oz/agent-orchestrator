# Security Policy

## Reporting a Vulnerability

If you find a security issue, please report it privately. Do not open a
public issue.

Send a report to the maintainers with:
- A description of the issue
- Steps to reproduce
- The impact you expect

You will get a response as soon as possible. Fixes are released as patch
versions.

## Supported Versions

Only the latest version on the default branch is supported.

## Security Notes

- Guards (permissions, file access, shell safety) are application-level.
  They are not a full OS sandbox. See `docs/security.md`.
- The Docker sandbox shares the host kernel. It is not a complete
  isolation boundary against a malicious host kernel or Docker daemon.
- MCP authentication is opt-in for stdio deployments. Set
  `ORCH_MCP_TOKENS` for network-accessible deployments.
- The HTTP adapter runs in-process and does not provide OS-level
  isolation.

## Local Web UI

The optional web UI (`pip install -e ".[ui]"`) is read-only in Phase 1.

- Binds to 127.0.0.1 by default. Refuses 0.0.0.0 unless `--allow-remote`
  and an explicit auth token are provided.
- Requires an auth token on every request (header, bearer, or query).
- Sets security headers: CSP, X-Frame-Options, X-Content-Type-Options,
  Referrer-Policy, Permissions-Policy, COOP/CORP.
- Agent output is untrusted. The UI renders it with textContent and DOM
  APIs, never innerHTML. Server-side `escape_html` is provided for any
  HTML rendering.
- Responses redact keys and values that look like secrets (token, secret,
  password, api_key, etc.) and never include env var values.
- All Phase 1 endpoints are GET and do not change state.

Does not protect against:
- A user who leaks their auth token.
- Malicious content in agent output that is not a secret key but is still
  harmful if copied (the UI does not sanitize prose).
- Network attackers if the UI is bound to a public address with a weak
  or shared token.
- Browser extensions or local malware running as the same user.
- Secrets embedded in free-form text rather than keyed fields.
- Phase 2 actions (not yet built) will require permission checks and
  audit logging; the UI must never allow self-approval.
