# OpsPilot — 用自然语言巡检 Linux 主机和 Docker 容器

[![M8ven Score](https://m8ven.ai/badge/mcp/jack-chen-develop-opspilot-pp6hzz?v=fc8c64221c325231368dcff6b109d76d)](https://m8ven.ai/mcp/jack-chen-develop-opspilot-pp6hzz?s=readme)
[![OpsPilot MCP Server – Glama](https://glama.ai/mcp/servers/jack-chen-develop/opspilot/badges/score.svg)](https://glama.ai/mcp/servers/jack-chen-develop/opspilot)
[![OpsPilot MCP on mcprush](https://mcprush.com/badge/opspilot-mcp/score.svg)](https://mcprush.com/to/opspilot-mcp?ref=badge)
[![Release](https://img.shields.io/github/v/release/jack-chen-develop/opspilot)](https://github.com/jack-chen-develop/opspilot/releases/latest)
[![CI](https://github.com/jack-chen-develop/opspilot/actions/workflows/mcp-tests.yml/badge.svg?branch=main)](https://github.com/jack-chen-develop/opspilot/actions/workflows/mcp-tests.yml)

<p align="center">
  <a href="./README.md">English</a> | <strong>简体中文</strong>
</p>

**[在线体验 Demo](https://opspilot.dreambox.icu/)** · 排查 502 故障，审批模拟容器重启，再查看审计记录。全程使用浏览器内的模拟数据，无需登录或提供 SSH 凭据。

[![排查 502 故障、批准模拟重启并查看审计记录](./docs/screenshots/demo-zh.gif)](https://opspilot.dreambox.icu/)

**哪台机器的磁盘快满了？哪个容器最占内存？** 在 Web 控制台、命令行或 Cursor、Claude Desktop 中直接提问。OpsPilot 可在本地运行，通过 SSH 巡检多台主机，提供 18 个 MCP 工具。

**联合诊断（源码版）** — 试问「检查主机的 CPU 温度、硬盘健康和 GPU 显存，结合系统负载分析卡顿」。`diagnose_hardware` 经 SSH 运行只读快照，远端只需常规 Linux shell 和系统接口，无需 Python、安装代理或 sudo。自动读取 CPU 温度、磁盘容量与只读状态、显卡驱动公开的 DRM 指标。有 timeout 时自动尝试 nvidia-smi 和 smartctl（还需 awk 和设备读取权限，最多 8 块盘，可能唤醒休眠盘）。未取得 SMART 时无法判断寿命。缺失工具、权限或传感器会标为 error，跳过设备标为 skipped，不支持的数值为 null。温度 85°C、CPU 忙碌 80%、I/O 等待 10%、显存 95% 是排查提示阈值。约一秒的 CPU 采样和依次读取的硬件指标不能证明因果或降频，不提供持续告警。

**一键深度检测** — 从本机 localhost 或 127.0.0.1 打开 Web 控制台，在主机卡片点击「深度检测」。系统先只读核对已启用的 SSH 主机。若工具齐全则直接检测，否则显示目标、缺失软件包和固定安装命令。3 分钟内确认一次后，以 root 或非交互 sudo 通过 apt-get、dnf 或 yum 安装缺失的 smartmontools、coreutils、gawk，再自动复检。包管理器可能安装依赖或启动服务，不安装 GPU 驱动，不修改设备权限。取消不安装。连接中断或超时后请先核实包管理器状态，系统不会自动重试安装。请勿将控制台暴露到公网。

[下载最新安装包](https://github.com/jack-chen-develop/opspilot/releases/latest/download/opspilot.mcpb) · [从源码启动](#-快速开始) · [升级说明](CHANGELOG.md)

### 零 Token 巡检和费用看板

在 OpsPilot 对话里发送 `/inspect 主机ID`，省略 ID 使用默认主机。`python main.py inspect` 和定时巡检也直接通过 SSH 采集数据，不调用模型。每核一分钟负载、内存和根分区使用率达到 80% 提醒，达到 95% 告警。非运行或不健康的容器会提醒，采集失败单独告警。需要硬件、日志或根因分析时，请在对话里明确提出专项排查，这可能产生模型费用。

1. 在控制台设置中配置主模型和备用模型，在「费用看板」按人民币每百万 Token 填写输入、输出价格。缓存价格留空时使用输入价。
2. 选择经济模型并保存。默认关闭。经济模型需配置密钥，输入和输出单价均不高于主模型且至少一项更低。关闭深度思考时，「主机列表」「磁盘使用率」「监听端口」等独立查询只发送系统指令、本轮问题和本轮工具数据给经济模型。其他问题走主模型。
3. 填写以前每台每次 AI 巡检的平均费用。成功的本地巡检按此基准估算节省。经济模型按相同输入、输出、缓存量对比请求时的主模型。基准和价格修改会重算历史。数据从本版本开始累计，保存在 SQLite，缺失用量或价格的部分不计入节省。看板覆盖内置 Agent、摘要和子 Agent，不含外部 MCP 客户端、供应商连接测试或未返回用量的中断请求。

### 试一次巡检

1. 用支持 uv 的 MCPB 客户端打开安装包，输入 **“调用 `list_hosts`，只显示主机 ID。”** 这一步只读取本地清单，无需连接 SSH。
2. 配置一台测试主机，通过可信渠道核对 SSH 指纹并将公钥加入 `known_hosts`。输入 **“检查测试机的磁盘占用和容器资源用量，列出判断依据，保持服务运行。”**
3. 独立 MCP 默认拒绝自定义 SSH 命令、服务重启和容器重启。在 OpsAgent 中，这三项操作需要人工审批。本地运维知识库仍可写入。

**第一次使用卡在哪一步？** [告诉我们客户端和卡住的步骤](https://github.com/jack-chen-develop/opspilot/issues/new/choose)，或[分享你每天还在手动做的巡检](https://github.com/jack-chen-develop/opspilot/discussions)。如果项目帮你省了时间，欢迎点个 Star。

[发展计划](ROADMAP.md) · [参与贡献](CONTRIBUTING.md)

---

## 📸 界面预览

| AI 运维控制台（流式巡检与实时 Token 统计） | 多主机资产面板 & SQLite 历史指标快照 |
|---|---|
| ![OpsPilot Console](./docs/screenshots/console.png) | ![OpsPilot Hosts](./docs/screenshots/hosts.png) |

---

## ✨ 核心特性

- **标准 MCP 架构（内置 18 个运维工具）**：原生 OpenAI SDK + 官方 MCP SDK 实现完整闭环（支持 `stdio` 本地通信与 `streamable-http` 远程模式），零重型框架黑盒。
- **单次排障示例中输入 Token 减少 72.8%**（详见下方实测）
  - 零额外 LLM 成本的**动态工具意图路由**（按当前问题只挂载 2~6 个相关工具，而非每轮塞入全量 18 份 Schema）
  - JSON Schema 冗余字段剥离（移除 `title` 等无用元数据）+ 工具返回首尾折叠
  - **智能上下文压缩（`/compact` + 自动阈值压缩）**：使用可配置的轻量小模型将早期冗长历史提炼为高密度摘要，大幅省 Token 又不失忆
- **多主机 SSH 长连接池 & SQLite 历史趋势**：
  - 按 `host_id` 复用 SSH 长连接（`keepalive` + 断线自动重连，同会话二次查询低至 ~100ms）
  - 每次主机探活自动将指标快照写入 SQLite（`data/opspilot.db`），支持 `query_metric_history` 查询近 N 天资源变化趋势
  - 内置 **MySQL / Redis 只读诊断工具**（直接复用 SSH 隧道，无需暴露数据库公网端口）
- **四道生产级安全防线**：
  1. **SSH 输出自动脱敏（`redactor.py`）**：在任何输出发往大模型前，自动将私钥块、API Key（`sk-...`）、`Bearer Token`、数据库连接串密码及常见密钥键值替换为 `[REDACTED]`；
  2. 路径白名单 & systemd 服务白名单 + `shlex.quote` 防命令注入；
  3. 高危毁灭性命令硬性黑名单（`rm -rf /`、`mkfs`、`dd`、Fork 炸弹等底层直接拦截）；
  4. **人工审批**。OpsAgent 对 `run_ssh_command`、`restart_service` 和 `restart_docker_container` 要求人工审批，并记录 `audit.jsonl`。请通过 OpsAgent 使用这三个工具。其专用 stdio 服务会核对工具名和参数，授权在 60 秒内仅可使用一次。独立 stdio 和 HTTP 服务默认拒绝这三类操作，仍可写入本地经验库。
- **现代极简 Web 运维控制台（React + Vite + Tailwind + FastAPI）**：
  - Linear / Vercel 风格暗黑极客界面，支持 **EN / 中文一键切换**
  - **内置原生 Web SSH 终端（`xterm.js` + WebSocket PTY）**：浏览器直连任意主机真实 Linux Shell（支持 `vim`、`top`、`tail -f`、切 Tab 后台保活），选中报错内容一键 **「发给 AI 诊断」**
  - **多会话持久化记忆**：基于 SQLite 自动保存每个会话的对话上下文、工具卡片与 Token 统计，刷新浏览器不丢失
  - **可视化主机资产与模型管理**：支持网页端直接增删改主机（含保存前 SSH 连通性测试）及多套 AI 供应商/API Key 热切换（支持 GLM、DeepSeek、通义千问、Ollama 等，Key 自动脱敏）
- **主动式运维：定时巡检 & 告警自动根因分析**：
  - Pydantic 强类型结构化巡检报告（`GREEN / YELLOW / RED`），支持飞书 / 钉钉 / 企业微信 Webhook 异常推送
  - `POST /api/webhook/alert` 接收外部监控告警，自动在独立只读会话中排查根因并推送报告
- **运维经验库自进化 & 自动化评测套件**：
  - 自动沉淀「现象 → 根因 → 方案」至 `memory/runbooks.json`，下次遇相似故障自动检索复用
  - 内置 9 道自动化回归评测题（`python main.py eval`），覆盖多主机、Docker、安全越权与人工审批拦截

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    U[Web 控制台 / CLI / 告警 Webhook] --> API[FastAPI + OpsAgent<br/>动态省Token路由 · 上下文压缩 · HITL审批]
    API <-->|MCP JSON-RPC| MCP[ops_agent.mcp_server<br/>18个运维 / DB / 记忆工具]
    API <-->|OpenAI 兼容协议| LLM[多模型供应商<br/>GLM · DeepSeek · Qwen · Ollama]
    MCP --> RED[Secret Redactor<br/>敏感密钥与密码自动脱敏]
    RED <--> POOL[SSHConnectionPool<br/>多主机长连接池]
    POOL <--> H1[Linux / Docker 主机集群]
    API <--> DB[(SQLite: 多会话记忆 & 指标趋势)]
    MCP <--> RB[(Runbooks 经验库)]
    API --> AU[(audit.jsonl 审计日志)]
    API --> WH[飞书 / 钉钉 / 企微 Webhook]
```

---

## 📊 Token 优化实测对比

以真实提问 `「之前我们排查过 caddy 报 502 的问题吗？怎么处理的？」` 为例（模型：`glm-5.3-flash`）：

| 指标 | 优化前（全量工具） | 优化后（动态路由 + Schema 瘦身） | 降幅 |
|---|---:|---:|---:|
| 单轮输入 Token | 5,046 | **1,370** | **↓ 72.8%** |
| 单轮总 Token | 5,179 | **1,505** | **↓ 70.9%** |
| 9 题 Eval 评测通过率 | 100% | **100% (9/9)** | 无损 |

---

## 🚀 快速开始

### 方式一：Docker Compose 一键启动完整 Web 控制台（无需本地安装 Python / Node）

```bash
cp .env.example .env
cp config/hosts.example.json config/hosts.json
docker compose up -d --build
```

启动后访问 `http://127.0.0.1:8000`（默认仅监听本机回环地址，可按需在 `docker-compose.yml` 中只读挂载 `~/.ssh/known_hosts` 和私钥）。

### 升级与安全设置

- 首次启动前备份 SQLite 数据库。服务启动时在事务中加密旧会话的标题、模型消息和界面消息。单独备份 `config/history.secret`，丢失后无法恢复加密会话。可通过 `OPSPILOT_HISTORY_KEY_FILE` 指定独立的密钥路径。用量、时间、巡检指标、审计和旧备份不在加密范围。
- 设置至少 16 字符的随机 `OPSPILOT_ADMIN_PASSWORD`，未设置时读取自动生成的 `config/console.secret`。限制配置目录仅服务账号可访问。每个标签页使用独立 Bearer 令牌，八小时过期，SSH 终端十五分钟无输入断开。单进程运行，重启后重新登录。远程部署必须显式设置密码及 `OPSPILOT_PUBLIC_ORIGIN=https://ops.example.com`，由可信 HTTPS 反向代理保留 Host 和协议，禁止直接暴露后端。不要把配置目录作为静态资源发布。
- 登录费用看板后填写模型价格，免费模型两项填 0。默认每任务 1 元、每天 10 元、每月 100 元，按服务器本地时间累计。每轮调用按 UTF-8 字节和最多 2048 个输出 Token 预留，失败或缺失用量保留额度。实际账单受供应商计费方式影响，建议同步设置供应商硬限额。所有内置模型调用（含测试和摘要）都需定价，外部 MCP 客户端自行计费。
- 远程模型仅支持 HTTPS，本机支持 HTTP。环境变量引用需先在受信任的本地配置文件中绑定对应地址。升级后请重新构建前端并重启后端。


### 方式二：从源码启动

建议使用 Python 3.10 或 3.12，构建 Web 前端请使用 Node.js 22.20 或更高版本。

### 1. 安装后端依赖并构建前端
```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate

pip install -r requirements.txt

# 构建 React 前端控制台
cd web
npm ci
npm run build
cd ..
```

### 2. 配置 `.env` 与主机清单
```bash
cp .env.example .env
cp config/hosts.example.json config/hosts.json
```
- 在 `.env` 中填入初始大模型 API Key 与主机 SSH 密码（启动 Web 后也可直接在「模型与设置」「主机资产」页面可视化增删改）。
- 在 `config/hosts.json` 中配置远程 Linux 主机。

### 3. 启动运行
```bash
# 启动现代 Web 运维控制台（默认 http://localhost:8000）
python main.py web

# 启动终端交互式对话（支持 /hosts /inspect /compact /memory /audit /tokens /think /reset）
python main.py chat

# 执行一次全主机结构化巡检（有异常时自动发 Webhook 推送）
python main.py inspect

# 启动定时巡检守护（每天 09:00 自动巡检）
python main.py schedule --daily 09:00

# 运行 9 题自动化评测回归
python main.py eval
```

---

## 🚨 Webhook 告警自动根因分析（Alert-to-RCA）示例

配置至少 32 个字符的随机 OPSPILOT_WEBHOOK_SECRET，未配置时拒绝入站告警。发送端和服务端使用同一个密钥。时间戳允许偏差 120 秒，相同 JSON 五分钟内去重，每分钟最多 10 次有效签名请求。监控工具无法签名时请使用可信转发器。单进程运行，重启会清除签名去重和限流状态。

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

## 🔌 作为独立 MCP Server 接入外部客户端

无需克隆仓库，可直接通过 `uvx` 一键启动：
```bash
uvx --from git+https://github.com/jack-chen-develop/opspilot opspilot-mcp
```

或从本地源码目录将本项目的 MCP Server 挂载到 **Cursor / Cherry Studio / LibreChat / Claude Desktop**：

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
> Windows 下请将 `"command"` 改为 `"C:/path/to/opspilot/.venv/Scripts/python.exe"`，`"cwd"` 改为 `"C:/path/to/opspilot"`。

如需以远程 Streamable HTTP 模式启动：
```bash
python main.py server --http
```

---

### 18 个 MCP 工具

| 分类 | 工具 |
|---|---|
| 主机与指标 | `list_hosts`, `check_system_health`, `diagnose_hardware`, `list_processes`, `check_listening_ports`, `query_metric_history` |
| 服务与日志 | `check_service_status`, `read_remote_log` |
| Docker | `check_docker_status`, `check_docker_stats`, `read_docker_logs` |
| 数据库 | `diagnose_mysql`, `diagnose_redis` |
| 运维知识库 | `search_runbooks`, `save_runbook` |
| 需 Agent 审批 | `restart_service`, `restart_docker_container`, `run_ssh_command` |

### 安装独立服务包

下载 [opspilot.mcpb](https://github.com/jack-chen-develop/opspilot/releases/latest/download/opspilot.mcpb)，用支持 MCPB 0.4 和 uv 运行时的客户端打开。首次启动需要联网下载依赖。包内不含主机配置或凭据。在本地服务环境中设置 SSH_HOST、SSH_USER 和 SSH_KEY_PATH 即可启用远程巡检，建议使用最小权限专用账号。独立模式不允许执行自定义命令、重启服务或容器。

### 主机信任与凭据迁移

先通过可信渠道核对主机指纹，再把已验证的公钥加入服务账号的 `~/.ssh/known_hosts`，也可以通过 `OPSPILOT_KNOWN_HOSTS` 指定额外的可信文件。连接池、连接测试和网页终端都会拒绝未知或已变更的主机密钥。

优先使用 `password_env` 和 `api_key_env`。直接保存密码或模型密钥时，将 `OPSPILOT_KEY_FILE` 设为仓库外的密钥文件绝对路径。可在可信机器上运行下方命令一次，生成密钥后限制为服务账号访问（Windows 使用权限受限的个人目录），单独备份并配置路径后重启。请勿提交密钥，丢失后无法解密已有凭据。

旧明文文件仍可读取。配置密钥后分别重新保存主机和供应商设置，已有凭据才会加密。若历史副本可能已泄露，请轮换凭据。

```python
import os
from pathlib import Path
from cryptography.fernet import Fernet

path = Path.home() / ".opspilot.key"
with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
    f.write(Fernet.generate_key())
print(path)
```

## 📄 开源协议

[MIT License](LICENSE)
