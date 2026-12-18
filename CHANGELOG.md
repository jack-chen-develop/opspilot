# Changelog

## 0.2.0 — 2026-12-18

### Hardware diagnostics over SSH

- Use the new read-only `diagnose_hardware` tool to compare CPU temperatures, SMART and NVMe health, GPU utilization, VRAM and power with CPU load and I/O wait.
- Collect basic readings without installing Python or an agent on the remote host. Missing sensors and permissions are reported separately from hardware faults.

### Web Console

- Open **Hosts → Hardware health** to switch between hosts, refresh on demand or opt into one-minute refreshes. A separate example shows simulated readings.
- **Deep check** previews the host, command and missing packages. After confirmation, OpsPilot installs supported utilities through apt-get, dnf or yum and checks again. This local-only action requires root or noninteractive sudo. GPU drivers are left unchanged.
- Updated host and model selectors support keyboard navigation.

### Installation

Download `opspilot.mcpb` for the 18-tool MCP server. For the dashboard, use the [Web Console setup](https://github.com/jack-chen-develop/opspilot/blob/v0.2.0/README.md) · [中文说明](https://github.com/jack-chen-develop/opspilot/blob/v0.2.0/README.zh-CN.md).

Hardware visibility depends on the host, drivers and device permissions. SMART queries may wake sleeping drives.

## 0.1.1 — 2026-12-17

- Verify SSH host keys across pooled connections, connection tests and the terminal. Before upgrading, verify host fingerprints and provision known_hosts for the service account.
- Encrypt saved credentials. Prefer environment references or configure OPSPILOT_KEY_FILE and re-save existing credentials to migrate plaintext entries.
- Restrict file access and reduce sensitive details in errors.
- Update Python and web dependencies. Test both Python 3.10 and 3.12, the web build, Docker image and unpacked MCP bundle.

[Setup and migration](README.md#ssh-trust-and-saved-credentials) · [中文说明](README.zh-CN.md)

## 0.1.0 — 2026-12-15

- Initial standalone MCPB release with 17 tools.
