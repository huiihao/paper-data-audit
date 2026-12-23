# 证据包规范

`watchlist` 不是“观点墙”，只接受可复核的具体证据。**自动审计结果本身不能直接
作为 watchlist 条目**：自动结果最多说明“声明缺失/链接失效/依请求获取”，不能说明
数据造假。

## 什么可以提交

适合人工复核的例子（必须能落到具体论文、具体图表/数据/代码、具体可复现步骤）：

- 论文声明“数据在 GEO/SRA”，但登记号不存在、指向无关研究、或长期无法访问。
- 论文声明的数据文件/代码仓库缺失、内容与论文方法不符，且作者/期刊未更正。
- 图片、图表或数据表存在可复核的异常，并附上原始来源、对比方法与反证检查。
- 论文发表后，作者、期刊或机构已发布撤稿/更正/关注声明（以官方链接为准）。

**不接受**：

- 只有“看起来像”“感觉不对”的猜测；
- 没有具体论文、图表或数据对象的泛泛指控；
- 未经证实的匿名爆料、聊天记录截图、私人通信（除非已脱敏且与学术记录直接相关）；
- 人身攻击、动机臆测、与学术记录无关的私人信息；
- 大段受版权保护的论文全文、未公开的个人数据、需要授权的临床数据。

## 提交前先做的三件事

1. **核对官方页面**：DOI 页面、期刊 DAS、仓库记录、作者/期刊的更正或回应。
2. **检查反证**：是否只是链接临时失效？是否在补充材料/其他仓库？是否已被更正？
3. **尽量先联系作者或期刊**：记录联系日期与结果；若担心遭到报复或需要匿名，可在
   PR 中说明并由维护者代为联系。**公开条目在维护者接受前不会出现在名单里。**

## 目录结构

每个条目一个目录，路径写入 `evidence_bundle` 字段：

```
data/evidence/WL-2026-0001/
  README.md            # 摘要：论文、质疑点、材料清单、复现步骤、局限
  manifest.json        # 由脚本生成，列出所有文件的 sha256
  screenshots/         # 截图：带 URL、访问日期；不要只截局部
  files/               # 小体积原始文件（数据表、代码、声明 PDF 等）
  analysis/            # 分析脚本、对比图、计算过程
  correspondence/      # 与作者/期刊的往来（脱敏；注明日期）
```

体积控制：单条目建议 < 20 MB。大文件不要直接提交，改为提供公开 DOI/URL +
说明 + 可复核的哈希；必要时在 PR 中说明。

## watchlist 条目

```json
{
  "schema_version": "1.0",
  "id": "WL-2026-0001",
  "researcher_id": "westlake-someone",
  "status": "under_review",
  "claims": [
    {
      "paper_doi": "10.1038/s41586-0000-00000-0",
      "claim": "Figure 2 中两块代表不同实验条件的图像高度相似，详见 analysis/compare.md。",
      "evidence_refs": [
        "README.md",
        "analysis/compare.md",
        "screenshots/fig2-source.png"
      ]
    }
  ],
  "submitted_by": {
    "github": "contributor-handle",
    "contact": "@contributor-handle",
    "affiliation": "optional; omit if not comfortable"
  },
  "created_at": "2026-01-01T00:00:00Z",
  "evidence_bundle": "data/evidence/WL-2026-0001",
  "right_of_reply": {
    "notified_at": null,
    "response": null,
    "response_url": null
  },
  "maintainer_review": {
    "decision": "pending",
    "reviewer": null,
    "reviewed_at": null,
    "notes": null
  }
}
```

字段要求：

| 字段 | 要求 |
| --- | --- |
| `id` | `WL-YYYY-NNNN`，在 PR 中先到先得；维护者会检查冲突 |
| `researcher_id` | 必须存在于机构名册 |
| `claims[].paper_doi` | 具体论文 DOI |
| `claims[].claim` | 可证伪的具体陈述，不写“涉嫌造假”这类结论 |
| `claims[].evidence_refs` | 证据包内的相对路径，必须存在 |
| `submitted_by.github` | 提交者 GitHub 用户名 |
| `submitted_by.contact` | **可公开的**联系方式（GitHub @handle 即可）。不要写私人邮箱、电话、住址 |
| `evidence_bundle` | 相对仓库根目录的路径 |
| `right_of_reply` | 由维护者联系作者/期刊后填写；提交者初始留空 |
| `maintainer_review` | 提交 PR 时 `decision` 必须为 `pending`；只有维护者能改为 `accepted`/`rejected` |

`status` 枚举：`under_review`（审核中）、`evidence_verified`（证据重复验证通过，
仍不是造假认定）、`cleared`（已澄清/撤回）、`rejected`（证据不足）。

## 生成与校验 manifest

在 PR 前运行：

```bash
python scripts/evidence_manifest.py seal data/evidence/WL-2026-0001 --bundle-id WL-2026-0001
python scripts/evidence_manifest.py check data/evidence/WL-2026-0001
python scripts/cli.py validate
```

`seal` 会重算所有文件（不含 `manifest.json` 自身）的 sha256，并写入
`manifest.json`。`check` 会报告缺失、哈希不符或未列入 manifest 的文件。

手工计算哈希（Windows 可用 Python，跨平台一致）：

```bash
python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" path/to/file
```

CI 会拒绝：路径逃出证据包、缺失 manifest、sha256 不符、缺失 claim 引用的文件、
缺少联系方式、researcher_id 不存在。

## 隐私与安全

- 不要在公开仓库、截图或 commit 里暴露：私人邮箱、电话、住址、身份证号、
  未公开的患者/受试者信息、举报人身份、未授权数据。
- 若证据含敏感信息，先脱敏；无法脱敏则不要提交，联系维护者讨论离线渠道。
- `submitted_by.contact` 是可公开的联系渠道，不是隐私收集箱。需要匿名提交时，
  先开 issue 请维护者指定私下方式，不要伪造 GitHub 身份。
- 维护者在联系被质疑者时，不转发提交者私人信息。

## 维护者审核清单

- [ ] 每条 claim 都有具体论文、位置与证据文件。
- [ ] 证据文件可打开、哈希一致，分析脚本可运行，版本/日期可追溯。
- [ ] 做了反证检查：是否有更正、替代仓库、补充材料、版本差异。
- [ ] 已核对是否属于期刊/机构已处理的正式记录。
- [ ] 已通知被质疑者并给出合理回应时间（通常 14 天），保留回应渠道与记录。
- [ ] 提交者无相关利益冲突，或已披露。
- [ ] 不含不必要的个人信息；截图/通信已脱敏。
- [ ] 条目仅陈述证据与待解释问题，不写“造假”结论。
- [ ] 接受后在 PR 中更新 `maintainer_review` 与 `right_of_reply`。
