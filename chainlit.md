# 🛡️ OpsPilot · 多主机运维 Agent

基于 **MCP 协议 + SSH 长连接池 + 动态省 Token 路由** 构建的个人运维控制台。

### 快捷斜杠指令（零 Token 消耗）
- `/inspect [host_id]` — 执行完整日常巡检
- `/hosts` — 查看已配置的多主机清单
- `/memory` — 查看已沉淀的运维经验库（Runbooks）
- `/audit` — 查看最近 10 条操作审计日志
- `/think` — 切换深度思考开关
- `/reset` — 清空对话上下文以节省 Token
