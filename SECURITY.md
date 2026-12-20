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
