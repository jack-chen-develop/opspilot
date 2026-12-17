# Changelog

## 0.1.1 — 2026-12-17

- Verify SSH host keys across pooled connections, connection tests and the terminal. Before upgrading, verify host fingerprints and provision known_hosts for the service account.
- Encrypt saved credentials. Prefer environment references or configure OPSPILOT_KEY_FILE and re-save existing credentials to migrate plaintext entries.
- Restrict file access and reduce sensitive details in errors.
- Update Python and web dependencies. Test both Python 3.10 and 3.12, the web build, Docker image and unpacked MCP bundle.

[Setup and migration](README.md#ssh-trust-and-saved-credentials) · [中文说明](README.zh-CN.md)

## 0.1.0 — 2026-12-15

- Initial standalone MCPB release with 17 tools.
