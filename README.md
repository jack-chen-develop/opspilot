# OpsPilot — Inspect Linux hosts and Docker over SSH

[![M8ven Score](https://m8ven.ai/badge/mcp/jack-chen-develop-opspilot-pp6hzz?v=fc8c64221c325231368dcff6b109d76d)](https://m8ven.ai/mcp/jack-chen-develop-opspilot-pp6hzz?s=readme)
[![OpsPilot MCP Server – Glama](https://glama.ai/mcp/servers/jack-chen-develop/opspilot/badges/score.svg)](https://glama.ai/mcp/servers/jack-chen-develop/opspilot)
[![OpsPilot MCP on mcprush](https://mcprush.com/badge/opspilot-mcp/score.svg)](https://mcprush.com/to/opspilot-mcp?ref=badge)
[![Release](https://img.shields.io/github/v/release/jack-chen-develop/opspilot)](https://github.com/jack-chen-develop/opspilot/releases/latest)
[![CI](https://github.com/jack-chen-develop/opspilot/actions/workflows/mcp-tests.yml/badge.svg?branch=main)](https://github.com/jack-chen-develop/opspilot/actions/workflows/mcp-tests.yml)

<p align="center">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a>
</p>

**[Try the interactive demo](https://opspilot.dreambox.icu/)** · Investigate a 502 error, approve a simulated container restart and check the audit trail. Runs in your browser with sample data. No sign-in or SSH credentials required.

[![Investigate a 502, approve a simulated restart and review the audit trail](./docs/screenshots/demo-en.gif)](https://opspilot.dreambox.icu/)

**Which host is running out of disk space? Which container is using the most memory?** Ask in the web console, the CLI or an MCP client such as Cursor or Claude Desktop. OpsPilot runs locally and exposes 18 tools.

**Joint diagnostics (source build)** — Ask “Check CPU temperature, disk health and GPU memory against system load.” `diagnose_hardware` takes a read-only snapshot via SSH on Linux using standard shell utilities, procfs and sysfs. No remote Python or agent required. Basic readings include CPU temperature, disk capacity and read-only flags, and available DRM metrics. With timeout available, optional nvidia-smi and smartctl provide more detail (SMART requires awk and device access, checks up to eight drives and may wake them). Disk state alone cannot determine health. Missing probes report error, skipped devices report skipped, and unsupported values are null. The 85°C temperature, 80% CPU busy, 10% I/O wait and 95% VRAM thresholds are triage hints. A one-second CPU sample and sequential readings cannot establish causality or throttling. This is an on-demand check, not continuous alerting.

**Deep check** — Open the local Web Console via localhost or 127.0.0.1 and click Deep check on a host card. A read-only SSH check runs first. If tools are missing, review the target and fixed install command. Confirm once within three minutes to install only missing smartmontools, coreutils or gawk via apt-get, dnf or yum as root or with noninteractive sudo, then automatically recheck. Dependencies may be installed and services started. GPU drivers and device permissions are left alone. Cancel to skip installation. After a disconnect or timeout verify package state before retrying. Keep the console private.

[Download latest (.mcpb)](https://github.com/jack-chen-develop/opspilot/releases/latest/download/opspilot.mcpb) · [Build from source](#quick-start) · [Upgrade notes](CHANGELOG.md)

### Try one inspection

1. Open the bundle in an MCPB client with uv support. Ask **“Call `list_hosts` and show only host IDs.”** This reads the local inventory without opening SSH.
2. Configure a test host and [verify its SSH key](#ssh-trust-and-saved-credentials). Ask **“Check disk usage and Docker stats on my test host. Show the evidence and leave services running.”**
3. Standalone MCP denies arbitrary SSH commands and service or container restarts by default. OpsAgent requires approval for those three tools. Local runbook writes are available.

**Where did setup slow you down?** [Tell us your client and the step](https://github.com/jack-chen-develop/opspilot/issues/new/choose), or [suggest a check you still run by hand](https://github.com/jack-chen-develop/opspilot/discussions). If OpsPilot saved you time, a GitHub star helps others find it.

[Roadmap](ROADMAP.md) · [Contribute](CONTRIBUTING.md)

---

## Screenshots

| AI Ops Console (Streaming Inspection & Token Telemetry) | Multi-Host Inventory & SQLite Metric History |
|---|---|
| ![OpsPilot Console](./docs/screenshots/console.png) | ![OpsPilot Hosts](./docs/screenshots/hosts.png) |

---

## Key Features

- **Standard MCP Architecture (18 Built-in Tools)**: Native OpenAI SDK + official MCP SDK (`stdio` & `streamable-http`), zero heavy agent framework bloat.
- **72.8% fewer input tokens in one troubleshooting example** (see benchmark below)
  - Zero-LLM-cost **Dynamic Tool Routing** (only attaches 2–6 relevant tools per turn instead of all 18 schemas)
  - JSON Schema metadata stripping (`title` removal) + head/tail output folding
  - **Smart Context Compaction (`/compact` & auto-threshold)** using a configurable lightweight model — slashes tokens without losing session memory
- **Multi-Host SSH Connection Pool & SQLite History**:
  - Persistent pooled SSH sessions per `host_id` with keepalive & auto-reconnect (~100ms repeat calls)
  - Automatic metric snapshots stored in SQLite (`data/opspilot.db`) + `query_metric_history` trend tool
  - Read-only **MySQL & Redis diagnostics** over existing SSH tunnels (no public DB ports exposed)
- **4-Layer Production Security Guardrails**:
  1. **Automatic Secret Redaction (`redactor.py`)**: Scrubs private keys, API keys (`sk-...`), `Bearer` tokens, DB passwords, and secret env vars to `[REDACTED]` *before* any SSH output reaches an LLM.
  2. Path & systemd service whitelists + `shlex.quote` injection defense.
  3. Hard-coded destructive command blacklist (`rm -rf /`, `mkfs`, `dd`, fork bombs).
  4. **Human-in-the-loop approval** in OpsAgent for `run_ssh_command`, `restart_service`, and `restart_docker_container`, with an `audit.jsonl` log. Use OpsAgent for these three tools. Its private stdio server verifies a single-use approval bound to the tool and arguments, valid for 60 seconds. Standalone stdio and HTTP sessions deny these three operations by default. Local runbook writes remain available.
- **Modern Monochrome Web Console (`React + Vite + Tailwind + FastAPI`)**:
  - Linear/Vercel-inspired dark UI with **EN / 中文 i18n** toggle
  - **Built-in Web SSH Terminal (`xterm.js` + WebSocket PTY)**: Open a full interactive Linux shell (`vim`, `top`, `tail -f`) on any host right in the browser, with 1-click **"Send to AI"** to diagnose live terminal output
  - **Multi-Session Persistent Memory** (SQLite-backed conversations with auto-titling)
  - **Multi-Provider & API Key Manager** (hot-switch between GLM, DeepSeek, Qwen, Ollama, or custom OpenAI endpoints with masked keys & 1-click connectivity test)
- **Proactive Ops: Scheduled Inspection & Alert-to-RCA Webhook**:
  - Pydantic structured inspection (`GREEN / YELLOW / RED`) with Feishu / DingTalk / WeCom webhook alerts
  - `POST /api/webhook/alert` automatically investigates incoming monitoring alerts in a read-only session and pushes the RCA report
- **Self-Evolving Runbook Memory & Automated Eval Suite**:
  - Persists confirmed troubleshooting knowledge (`memory/runbooks.json`) and recalls it automatically
  - 9-case automated regression eval (`python main.py eval`) verifying tool choice, args, path guards, and HITL blocking

---

## Architecture

```mermaid
flowchart LR
    U[Web Dashboard / CLI / Alert Webhook] --> API[FastAPI + OpsAgent<br/>Dynamic Routing · Compaction · HITL]
    API <-->|MCP JSON-RPC| MCP[ops_agent.mcp_server<br/>18 Ops / DB / Memory Tools]
    API <-->|OpenAI Protocol| LLM[Multi-Provider LLMs<br/>GLM · DeepSeek · Qwen · Ollama]
    MCP --> RED[Secret Redactor<br/>Auto-Mask Keys & Passwords]
    RED <--> POOL[SSHConnectionPool<br/>Multi-Host Persistent Sessions]
    POOL <--> H1[Linux / Docker Hosts]
    API <--> DB[(SQLite: Sessions & Metrics)]
    MCP <--> RB[(Runbooks Memory)]
    API --> AU[(audit.jsonl)]
    API --> WH[Feishu / DingTalk / WeCom]
```

---

## Token Optimization Benchmark

Measured on a real troubleshooting query (`"之前我们排查过 caddy 报 502 的问题吗？怎么处理的？"` — *"Have we investigated a Caddy 502 error before? How was it resolved?"*, model: `glm-5.3-flash`):

| Metric | Before (All Tools) | After (Dynamic Routing + Slim Schema) | Delta |
|---|---:|---:|---:|
| Prompt Tokens | 5,046 | **1,370** | **-72.8%** |
| Total Tokens | 5,179 | **1,505** | **-70.9%** |
| 9-Case Eval Pass Rate | 100% | **100% (9/9)** | No loss |

---

## Quick Start

### Option A: Docker Compose (Full Web Console, no local Python/Node needed)

```bash
cp .env.example .env
cp config/hosts.example.json config/hosts.json
docker compose up -d --build
```

Open `http://127.0.0.1:8000` (bound to localhost by default; mount `~/.ssh/known_hosts` and keys in `docker-compose.yml` as needed).

### Upgrade and access

Back up SQLite before startup. The server migrates session titles and messages to encrypted storage. Back up `config/history.secret` separately or set `OPSPILOT_HISTORY_KEY_FILE`. Loss of this key makes history unreadable. Usage, metrics, audit logs and old backups are outside this migration.

Set a random `OPSPILOT_ADMIN_PASSWORD` (16+ characters) or read the generated `config/console.secret`. Restrict the config directory to the service account. Sessions expire after eight hours. Terminals expire after 15 minutes without input. Use one worker. Remote access requires an explicit password, `OPSPILOT_PUBLIC_ORIGIN=https://ops.example.com` and a trusted HTTPS proxy preserving host and scheme. Keep the backend private. Login throttling is per client IP (10 failures / 60s lockout, plus a higher global fallback cap); when running behind such a proxy, set `OPSPILOT_TRUST_PROXY=1` to throttle by the first `X-Forwarded-For` IP instead of the proxy address — leave it unset otherwise so forged proxy headers cannot bypass the limiter.

Enter prices in Costs before using models, including provider tests and summaries. Use zero rates for free models. Default estimated caps are CNY 1/task, 10/day and 100/month (server time). Calls reserve UTF-8 input bytes plus up to 2048 output tokens. Failed calls or missing usage keep their reservations. Set vendor-side limits for billing guarantees. Remote models require HTTPS. Bind environment references to their destination in trusted local configuration. Rebuild the UI and restart the backend after upgrading.


### Option B: Build from Source

Use Python 3.10 or 3.12 and Node.js 22.20+ for the web build.

### 1. Install Backend & Build Frontend
```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate

pip install -r requirements.txt

# Build the React Web Console
cd web
npm ci
npm run build
cd ..
```

### 2. Configure `.env` and `config/hosts.json`
```bash
cp .env.example .env
cp config/hosts.example.json config/hosts.json
```
- Fill in your initial LLM credentials and host SSH passwords in `.env` (or manage additional AI providers directly in the Web UI under **Models & Settings**).
- Configure your Linux hosts in `config/hosts.json` (reference password env var names via `password_env`, never plaintext).

### 3. Launch
```bash
# Modern Web Ops Console (http://localhost:8000)
python main.py web

# Interactive CLI Chat (/hosts /inspect /compact /memory /audit /tokens /think /reset)
python main.py chat

# One-shot structured inspection across all enabled hosts
python main.py inspect

# Scheduled daily inspection daemon
python main.py schedule --daily 09:00

# Run automated 9-case evaluation suite
python main.py eval
```

---

## Alert-to-RCA Webhook Example

Set OPSPILOT_WEBHOOK_SECRET to a random secret of at least 32 characters on both ends. Incoming alerts are disabled otherwise. Sign the exact bytes. Allow 120 seconds of clock skew, 10 signed requests per minute and one copy of each JSON payload per five minutes. Use a trusted signing relay if necessary. Use one worker. Replay state and throttling reset on restart.

```python
import hashlib, hmac, json, os, time, urllib.request

body = json.dumps({"host_id": "test-01", "alert_name": "HighDiskUsage",
                   "message": "Root disk above 80%"}).encode()
ts = str(int(time.time()))
secret = os.environ["OPSPILOT_WEBHOOK_SECRET"].encode()
sig = hmac.new(secret, ts.encode() + b"." + body, hashlib.sha256).hexdigest()
request = urllib.request.Request("http://127.0.0.1:8000/api/webhook/alert", body, {
    "Content-Type": "application/json", "X-OpsPilot-Timestamp": ts,
    "X-OpsPilot-Signature": sig})
with urllib.request.urlopen(request, timeout=10) as response:
    print(response.status)
```

---

## Use as a Standalone MCP Server

Run directly via `uvx` without cloning the repository:
```bash
uvx --from git+https://github.com/jack-chen-develop/opspilot opspilot-mcp
```

Or connect `ops_agent.mcp_server` from a local clone in **Cursor / Cherry Studio / LibreChat / Claude Desktop**:

```json
{
  "mcpServers": {
    "opspilot": {
      "command": "/path/to/opspilot/.venv/bin/python",
      "args": ["-m", "ops_agent.mcp_server"],
      "cwd": "/path/to/opspilot"
    }
  }
}
```
> On Windows, set `"command"` to `"C:/path/to/opspilot/.venv/Scripts/python.exe"` and `"cwd"` to `"C:/path/to/opspilot"`.

Or run in remote Streamable HTTP mode:
```bash
python main.py server --http
```

---

### 18 MCP tools

| Category | Tools |
|---|---|
| Hosts and metrics | `list_hosts`, `check_system_health`, `diagnose_hardware`, `list_processes`, `check_listening_ports`, `query_metric_history` |
| Services and logs | `check_service_status`, `read_remote_log` |
| Docker | `check_docker_status`, `check_docker_stats`, `read_docker_logs` |
| Databases | `diagnose_mysql`, `diagnose_redis` |
| Runbooks | `search_runbooks`, `save_runbook` |
| Agent approval required | `restart_service`, `restart_docker_container`, `run_ssh_command` |

### Install the MCP bundle

Download [opspilot.mcpb](https://github.com/jack-chen-develop/opspilot/releases/latest/download/opspilot.mcpb) and open it in a client supporting MCPB 0.4 with the uv runtime. The first launch downloads Python dependencies. No hosts or credentials are bundled. Set SSH_HOST, SSH_USER and SSH_KEY_PATH in the local server environment to enable remote checks. Use a dedicated account with minimal privileges. Standalone sessions cannot run custom commands or restart services or containers.

### SSH trust and saved credentials

Verify each host fingerprint independently before adding its key to the service account's `~/.ssh/known_hosts` or a mounted file specified by `OPSPILOT_KNOWN_HOSTS`. Unknown and changed keys are refused by the terminal, connection test and connection pool.

Prefer `password_env` and `api_key_env`. Saving direct credentials requires `OPSPILOT_KEY_FILE`, an absolute path to a private Fernet key outside the repository. On a trusted machine, create it once using the command below, restrict access to the service account (on Windows use a private folder with restricted ACLs), back it up separately and restart the service with the path configured. Never commit the key. Losing it makes encrypted entries unreadable.

Legacy plaintext files remain readable. After configuring the key, re-save both inventory and provider settings to encrypt existing values. Rotate old credentials if copies may have been exposed.

```python
import os
from pathlib import Path
from cryptography.fernet import Fernet

path = Path.home() / ".opspilot.key"
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
    f.write(Fernet.generate_key())
print(path)
```

## License

[MIT License](LICENSE)
