# Contributing · 参与贡献

English and Chinese are welcome. Start with [a question or workflow](https://github.com/jack-chen-develop/opspilot/discussions), [a reproducible issue](https://github.com/jack-chen-develop/opspilot/issues/new/choose) or a small pull request. First time here? Pick a starter task in the [roadmap](ROADMAP.md).

欢迎用中文或英文提问。可以先描述一次真实巡检的目标、使用的客户端和卡住的步骤。首次贡献可从[路线图](ROADMAP.md)挑一个小任务。

## Local checks · 本地验证

Use Python 3.10 or 3.12 in a fresh virtual environment and Node.js 22.20+. Run only the checks relevant to your change. Use mocks or disposable test hosts. Never connect tests to production.

使用独立虚拟环境，按改动范围执行相应检查。用模拟数据或临时测试主机，避免连接生产环境。

```sh
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -v
cd web
npm ci
npm run build
```

## Before opening a PR · 提交前

- Explain one problem, the change and how you verified it. Include sanitized screenshots for UI changes.
- Cover new tools with input schema and permission tests. Check denial paths for remote writes.
- Keep both READMEs in sync. Leave release metadata to maintainers.

每个 PR 聚焦一个问题，注明测试结果。新增工具请覆盖参数校验、权限和拒绝路径。界面修改请附脱敏截图，文档改动请同步中英文版本。请勿提交密钥、主机清单、审计日志或数据库。
