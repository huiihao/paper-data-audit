# 贡献指南

感谢你愿意帮助把这个项目做得更准确、更可复核。参与前请先读
[GOVERNANCE.md](GOVERNANCE.md)、[docs/evidence-bundle.md](docs/evidence-bundle.md)
与 [PRIVACY.md](PRIVACY.md)。

## 基本原则

1. **只提交可核验的事实与证据**，不提交人身攻击、动机猜测或未经证实的指控。
2. **区分机器信号与人工结论**：自动结果为 `needs_review`，不等于造假。
3. **隐私最小化**：不提交邮箱、电话、住址、患者信息、未公开数据、举报人身份。
4. **给被质疑者回应机会**：watchlist 条目由维护者联系并记录回应。
5. **可复现**：任何分析都要附数据、脚本、版本与运行方法。

## 环境

- Python 3.10+，只用标准库。
- 无需安装依赖；测试与校验命令：

```bash
python -m unittest discover -s tests
python scripts/cli.py validate
```

## 可以贡献什么

### A. 数据更正（不需要 watchlist 证据包）

- 名册变更：研究员新入职、离职、姓名/实验室更新。请附官方页面链接。
- 作者匹配错误：在 PR 说明正确的 OpenAlex 作者 ID、依据（个人页、Google Scholar、
  ORCID、机构页）以及避免同名误配的证据。
- 论文漏收/多收：附 DOI 与 OpenAlex/期刊页面。
- 声明或链接更新：说明检查日期、URL、HTTP 状态与截图（可选）。
- 代码/解析规则改进：必须补单测。

流程：

1. Fork 仓库，从 `main` 建分支。
2. 优先修改源数据或代码后重跑，而不是手改 `data/lists/`（名单由脚本生成）。
3. 若必须手改 `reports/` 或 `summaries/`，在 PR 中明确说明原因；维护者会判断是否
   接受，因为下次 `audit` 会覆盖这些文件。
4. 运行相关命令：

```bash
python scripts/cli.py build-lists
python scripts/cli.py validate
python -m unittest discover -s tests
```

### B. 方法/工具改进

欢迎：新出版商适配、DAS 解析、仓库识别、链接检查、性能与可测试性改进。
取证层（[docs/forensics.md](docs/forensics.md)）尤其欢迎：

- 图片复用检测的裁剪/旋转/子图匹配与误报评估（需附基准数据与单测）；
- 新的补充表格格式（如 `.xls`、加密工作簿）解析；
- 更多随机数公式（`RANDARRAY`、`RANDNORMAL` 等）与区域设置变体；
- 数值结构检查的统计验证。

请避免：

- 引入需要 API Key 才能测试的硬依赖；
- 为了“提高命中率”把模糊表述直接升级为负面状态；
- 在没有人工复核机制的情况下自动把论文加入 watchlist。
- 把图片相似度、公式残留或数值结构直接写成“造假证据”；这些只是待复核线索，
  必须按 [docs/forensics.md](docs/forensics.md) 的边界表述。

### C. 提交人工复核条目（watchlist）

**这是高门槛贡献。** 请先开 issue（模板：`watchlist-proposal`）简述论文、质疑点、
已有证据和是否已联系作者/期刊，维护者会分配 `WL-YYYY-NNNN` 编号并讨论是否进入 PR。
不要未经沟通直接发一个带真人姓名的 PR。

获得编号后：

1. 建目录 `data/evidence/<WL-ID>/`，按
   [docs/evidence-bundle.md](docs/evidence-bundle.md) 放材料。
2. 运行 `python scripts/evidence_manifest.py seal data/evidence/<WL-ID> --bundle-id <WL-ID>`。
3. 新建 `data/watchlist/<WL-ID>.json`，从模板
   [`templates/watchlist-entry.json`](templates/watchlist-entry.json) 复制
   （说明见 [docs/watchlist-entry-template.md](docs/watchlist-entry-template.md)）：
   - `researcher_id` 必须已在名册；
   - `status` 初始为 `under_review`；
   - `maintainer_review.decision` 必须为 `pending`；
   - `submitted_by.contact` 填**可公开**的联系渠道（GitHub @handle 即可），
     不要填私人邮箱/电话；
   - 每条 claim 都要有 `evidence_refs`，并指向证据包内真实文件。
4. 运行：

```bash
python scripts/evidence_manifest.py check data/evidence/<WL-ID>
python scripts/cli.py build-lists
python scripts/cli.py validate
python -m unittest discover -s tests
```

5. 开 PR，标题形如 `watchlist: WL-2026-0001 <researcher_id>`，正文逐条回答：
   - 具体质疑是什么（可证伪的陈述）；
   - 证据文件在哪、如何复现；
   - 是否已联系作者/期刊，结果如何；
   - 做了哪些反证检查；
   - 是否存在利益冲突；
   - 是否含敏感信息、如何脱敏。

维护者接受前，条目不会出现在 `data/lists/watchlist.json`。接受需要至少两位维护者
复核，并记录给作者的回应。**提交者无权自行把 `decision` 改为 `accepted`。**

### D. 扩充机构

先开 `new-institution` issue，说明：机构名、官方名册 URL、ROR、院系范围、数据使用
条款、是否含敏感个人信息。按现有 schema 增加：

```
data/institutions/<institution-id>/roster.json
data/works/<institution-id>/...
data/reports/<institution-id>/...
```

当前代码的机构抓取入口在 `paperaudit/westlake.py`，`pipeline.py` 的
`INSTITUTION_ID` 仍为单机构常量；扩充机构需要把这两处抽象成可配置项，并补测试。
欢迎先开 issue 讨论设计，避免直接提交半成品。

## PR Checklist

- [ ] 变更范围聚焦，没有无关格式化/大段重排。
- [ ] 数据/代码变更有可核验来源或测试。
- [ ] `python scripts/cli.py validate` 通过。
- [ ] `python -m unittest discover -s tests` 通过。
- [ ] 涉及 watchlist 时：证据包已 seal/check，有具体 claim、联系方式、反证检查与
      回应安排；不含私人信息或“造假”结论。
- [ ] 未提交 `.cache/`、`.test-tmp/`、临时日志或大文件。
- [ ] 已阅读并同意 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。

## 提交信息与评审

- 提交信息用祈使句说明“做了什么/为什么”，例如
  `fix: mark partial on-request statements as needs_review`。
- 维护者可能要求拆分 PR、补证据或降低措辞强度；这不是对贡献者动机的否定。
- 任何涉及具名个人的内容，维护者可要求移到私下渠道或暂缓公开。

## 安全问题

发现仓库/CI/证据流程的安全问题，请**不要**公开开 issue，按 [SECURITY.md](SECURITY.md)
中的方式私下报告。
