# Roadmap · 发展计划

These are proposals. [Tell us which workflow matters to you](https://github.com/jack-chen-develop/opspilot/discussions) and include your client and the command you run manually today.

以下是候选方向，欢迎在讨论区说明你使用的客户端，以及最想省掉的一步手工操作。

## First contributions · 适合首次贡献

- **Setup docs** — Test the MCPB install on one client and document the first successful `list_hosts` call with a redacted screenshot. 为一个客户端补充安装到首次调用的图文步骤。
- **SSH troubleshooting** — Document how to distinguish an unknown key from a changed key, including independent fingerprint verification. 补充主机密钥未知与变更的排查示例，保留严格校验。

## Next experiments · 待验证

- **Demo inventory** — Explore a local fixture with two fictional hosts so newcomers can try inspection without SSH credentials. 探索无需真实凭据的双主机演示。
- **SDK compatibility** — Verify tool schemas, approvals and both transports before switching to MCP 2.x. 升级前验证参数、审批和两种传输方式。
- **Web performance** — Measure initial load before and after lazy-loading the terminal. 评估终端按需加载的收益。
