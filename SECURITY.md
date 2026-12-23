# 安全政策

## 报告安全问题

如何发现安全漏洞（例如证据包路径穿越、CI 被注入、凭据泄漏、恶意 PR 导致任意文件
读写/命令执行），请**不要公开开 issue**。请使用：

1. GitHub 仓库的 **Private vulnerability reporting**（Security → Report a
   vulnerability），若该功能已启用；
2. 或通过 [`huiihao`](https://github.com/huiihao) 的 GitHub 主页私信维护者，
   附影响范围、复现步骤与最小化验证。

我们会在合理时间内确认并修复。公开披露请等修复完成后协调。

## 范围

- `paperaudit/`、`scripts/`、`schemas/`、CI、证据包校验脚本；
- 仓库中的数据文件（例如能导致校验绕过或 XSS 的字段）；
- 依赖与 GitHub Actions 配置。

## 不在范围

- 第三方网站（nature.com、OpenAlex、Europe PMC、GitHub）自身的漏洞；
- 对公开论文事实的学术争议（走 [GOVERNANCE.md](GOVERNANCE.md) 流程）；
- 拒绝服务/高并发压测/垃圾数据提交。

## 本项目的安全设计

- 仅用 Python 标准库；抓取与校验不执行数据文件中的代码。
- 校验脚本按仓库内相对路径解析并拒绝路径穿越。
- 证据包文件哈希在 `manifest.json` 中固化；CI 重新校验。
- 凭据（如 `OPENALEX_API_KEY`）只从环境变量或已 gitignore 的 `.openalex_key`
  读取，绝不写入仓库或日志。
- 观测数据视为不可信文本：抓取器不执行页面脚本，不把网页内容当作指令。
