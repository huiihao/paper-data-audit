# 方法学：公开数据可得性审计

本文说明自动流程**如何**得出结论、结论的边界，以及人工复核应如何修正它。

## 1. 目标与范围

项目只回答一个可操作的问题：

> 对某位研究者在指定年份范围内、指定期刊系列的论文，期刊要求提供的
> “数据可用性声明（Data availability statement, DAS）”是否指向可公开访问、
> 可核验的数据或明确的受控访问途径？

数据可得性部分不判断数据本身是否真实、是否完整、是否支持论文结论，也不判断作者是否有
造假行为；独立的图像/表格/数值取证线索层见 [forensics.md](forensics.md)，只做事后分诊，
同样不判断造假。

当前实现范围：

- 机构：西湖大学（Westlake University，ROR `https://ror.org/05hfa4n20`）
- 院系：生命科学学院与医学院公开教员名册（含联合聘任人员；名册以 `roster.json` 为准）
- 期刊系列：OpenAlex 标记的 Nature Portfolio
- 年份：2015-01-01 起（可用 `--since` 修改）
- 论文类型：OpenAlex `type` 为 `article`；`review` 单列为 `not_applicable`

## 2. 流水线

### 2.1 名册（roster）

- 来源：生命科学学院公开 JSON 接口（`https://sls.westlake.edu.cn/Our_Faculty/json_401.json`）
  与医学院公开教员页面（`https://medicine.westlake.edu.cn/Faculty/` 及英文版）；两者按
  个人页面 slug / 姓名合并。
- 需要浏览器 User-Agent 与 `Referer`，否则服务器会返回 403。
- 只保留姓名、职称、院系、实验室、个人页面等公开学术信息。
- **不保存** 邮箱、照片等与数据可得性审计无关的个人信息。
- `researcher_id` 由个人页面 slug 生成，例如 `westlake-kunliang-guan`。
- 医学院只在名册中新增公开的学术身份、院系、职称与个人页面；不会因为“医学院”身份而
  改变论文纳入标准（仍为西湖大学 ROR 下的 Nature Portfolio 论文）。

### 2.2 作者身份解析（OpenAlex）

- 使用 OpenAlex `authors` 端点，按姓名搜索，并限制 `last_known_institutions.ror`
  为西湖大学。
- 候选的判定因素包括：姓名规范化后匹配、机构 ROR 匹配、工作数与主题。
- 置信度与原始候选保存在 `roster.json` 的 `openalex_match` 字段，供人工抽查。
- 解析结果会缓存；`--force` 才会重查。
- 无法可靠匹配者进入 `unresolved_authors`。**这不是负面评价**，只表示自动流程无法确认身份；
  人工可在核对后通过 `resolve-authors --set-author` 写入。

### 2.3 论文收集

- OpenAlex `works` 端点，过滤 `author.id`、`institutions.ror`、`from_publication_date`。
- 拉取后保存到 `data/works/<institution>/<researcher>.json`。
- 之后只审计 `is_nature_portfolio` 为真、且 OpenAlex 类型为 `article`/`letter`/`data-paper` 的
  原始研究论文；`review`、`erratum`、`retraction`、`editorial`、`other`（新闻/评论/简报）
  不进入审计目标。标题以 Author Correction / Publisher Correction / Retraction Note /
  Erratum / Editorial / News & Views / Matters Arising / Correspondence / Comment on /
  Reply to 开头的条目也会被排除——这些条目通常没有数据可得性声明，纳入会产生假阳性。
- “Nature Portfolio” 依据 OpenAlex 的 `host_organization_lineage_names` 是否包含
  `Nature Portfolio` 判定（覆盖 Nature、Nature Communications、Communications Biology、
  Cell Research 等 Springer Nature 系列期刊）。

### 2.4 读取声明

对每篇目标论文：

1. 由 DOI（`10.1038/...`）构造 `https://www.nature.com/articles/<suffix>`。
2. 抓取 HTML，提取 `<section data-title="Data availability">` 与
   `Code availability` 区块，去掉标题，保留正文与链接。
3. 若 publisher 页面无声明或抓取失败，尝试 Europe PMC：
   先按 DOI 搜索获得 PMCID，再取 `fullTextXML`，提取标题含 “data availability” 的 `<sec>`。
4. 记录每次尝试的 URL 与错误到 `retrieval_attempts`；记录最终来源到 `source`。

### 2.5 声明分类

分类器（`paperaudit/das.py`）是**规则式**的，优先级从高到低：

1. `controlled_access`：出现 dbGaP、EGA、`phs...`、controlled-access 等。
2. `public_repository`：出现已知仓库名（SRA/GEO/GenBank/DDBJ/GSA/ENA/PRIDE/
   MetaboLights/Zenodo/figshare/Dryad/OSF/PDB/CNGB/Mendeley/Dataverse/Code Ocean/
   Hugging Face/Kaggle 等），或声明链接指向已知仓库的具体记录。
3. `on_request`：出现 “upon reasonable request / from the corresponding author /
   available on request” 等。
4. `not_applicable`：出现 “not applicable / no new data were generated” 等。
5. `supplementary_only`：只提到 supplementary information / source data。
6. `unclear`：其余非空文本。
7. `missing`：文本为空或过短。

同时提取：

- 仓库名（`repositories`）与代码仓库（`code_repositories`）；
- 登记号（`accessions`），如 `GSE12345`、`PRJNA752796`、`DRA017669`、`EGAS...`；
- 由登记号自动构造的候选链接（`auto_links`）；
- 声明中所有链接 + 自动链接（`links`）；
- 只指向通用数据库首页的链接（`generic_resource_links`，如 UniProt、AlphaFold DB、
  InterPro、RCSB PDB 首页、NCBI 首页）；它们说明论文**使用了**这些资源，
  不证明论文**自己的**数据已公开，因此不作为公开数据证据，也不接受可达性检查。
- “依请求获取”子句是否存在（`on_request_clause`）。它可能与公开仓库并存，例如
  “RNA-seq 在 SRA，其余数据可向通讯作者索取”。

### 2.6 链接可达性

- 仅对 `public_repository` 与 `controlled_access` 的**具体记录链接**做检查：
  仓库具体记录 URL（如 `huggingface.co/<org>/<repo>`、`zenodo.org/records/<id>`、
  `ncbi.nlm.nih.gov/geo/...`、`github.com/<owner>/<repo>`）与由登记号推导的
  `auto_links`，最多 6 个。通用数据库首页不检查，也不计入验证。
- 排除 `nature.com` 自身链接（已在声明抓取阶段访问）。
- 用浏览器 User-Agent 发 GET，带 `Range: bytes=0-65535`，只读前 64 KiB；
  不缓存，避免把过期状态当现状。
- `reachable`：HTTP 2xx/3xx；`broken`：404/410 或其他非 401/403/429 的 4xx；
  其余（403、429、5xx、超时、TLS 错误）为 `unverified`。
- **限制**：HTTP 200 不代表数据集存在、可下载或与论文对应；部分仓库要求 JS 渲染，
  或对机器人返回 403；链接检查只是弱证据。

### 2.7 论文状态与优先级

| 条件 | `paper_status` | `review_priority` |
| --- | --- | --- |
| 撤稿（OpenAlex `is_retracted`） | `retracted` | `high` |
| 综述 | `not_applicable` | `info` |
| 无法抓取任何页面 | `not_checked` | `low` |
| 抓到了但无 DAS | `needs_review` | `medium` |
| `public_repository` + 无具体记录链接（含只有通用数据库链接） | `unverified` | `low` |
| `public_repository` + 未检查链接 | `unverified` | `low` |
| `public_repository` + 链接损坏 | `needs_review` | `high` |
| `public_repository` + 可达 + 无 on-request | `verified_public` | `info` |
| `public_repository` + 可达 + 有 on-request | `needs_review` | `low` |
| `public_repository` + 链接全部不可达/未知 | `unverified` | `low` |
| `controlled_access` + 链接损坏 | `needs_review` | `high` |
| `controlled_access` + 其他 | `controlled_access` | `info` |
| `on_request` | `needs_review` | `medium` |
| `supplementary_only` | `supplementary_only` | `low` |
| `not_applicable`（非综述） | `not_applicable` | `info` |
| `unclear` | `needs_review` | `low` |

关键设计：`verified_public` 只表示“声明指向公开仓库的具体记录或带登记号，且至少
一个具体记录链接可达，且没有 on-request 附加条款”。只引用 UniProt/PDB/AlphaFold
等通用资源首页的声明会得到 `unverified` + `repository_not_linked`，不会被算作
公开数据已验证。一旦出现 “all other data available upon request”，就会降为
`needs_review`，因为“部分数据可依请求获取”可能构成透明度缺口。

### 2.8 研究者状态

`summarize` 只看非综述的目标论文：

| 条件（按优先级） | `status` |
| --- | --- |
| 任一篇 `retracted` | `official_action` |
| 没有目标论文 | `no_target_papers` |
| 任一篇 `needs_review` | `needs_review` |
| 任一篇 `not_checked` / `unverified` / `supplementary_only` | `insufficient_information` |
| 全部为 `verified_public` / `controlled_access` / `not_applicable` | `transparent` |
| 其他 | `insufficient_information` |

`whitelist` 收录 `transparent`；`transparency_flags` 收录 `needs_review`；
`official_actions` 收录 `official_action`；`no_target_papers` 单独进入
`no-target-papers.json`（身份已确认但范围内无目标论文）；其余进入 `insufficient_information`。
未解析作者单独列入 `unresolved_authors`，不会被算进任何“清白”名单。

## 3. 信号（`signals`）

| 信号 | 含义 |
| --- | --- |
| `public_data_verified` | 公开仓库声明 + 可达链接 + 无 on-request |
| `link_reachable` | 至少一个链接返回可达 |
| `link_broken` | 至少一个链接返回明确损坏 |
| `link_unverified` | 至少一个链接无法确认 |
| `links_not_checked` | 本次运行关闭了链接检查 |
| `partial_on_request_clause` | 存在公开仓库，但同时有 on-request 条款 |
| `data_on_request` | 声明整体为依请求获取 |
| `das_missing` | 抓到了页面但未找到非空数据声明 |
| `retrieval_failed` | 未能抓取任何声明来源 |
| `statement_unclear` | 声明存在但无法按规则归类 |
| `data_not_applicable` | 声明称不适用 |
| `supplementary_only` | 只称数据在补充材料 |
| `controlled_access` | 声明指向受控访问 |
| `review_article` | 综述，非目标论文 |
| `retracted` | 被撤稿 |
| `no_doi` | 论文缺 DOI |
| `no_link_to_verify` | 说有公开仓库但没有可检查链接 |
| `repository_not_linked` | 只提到/链接到通用资源首页，没有具体记录或登记号 |

## 4. 已知局限

1. **规则不是理解**：同义表述、隐含仓库、补充材料中的真实登记号可能被漏判。
2. **DAS 不是数据**：声明写错、仓库被删、数据受 embargo、链接需要登录，都会造成误判。
3. **作者身份**：OpenAlex 可能有同名、合并错误或遗漏；`unresolved_authors` 与
   `openalex_match` 必须由人工抽查。
4. **机构归属**：只统计 OpenAlex 中带有西湖大学 ROR 的论文；离职、兼职、合作署名可能
   导致归属争议。
5. **期刊范围**：只覆盖 Nature Portfolio，不代表其他期刊；Nature 系列中不同期刊的
   数据政策也有差异。
6. **时间**：链接状态是检查时点的快照，不是永久结论。
7. **覆盖不完整**：`--max-papers`、网络失败、未解析作者都会造成覆盖缺口；缺口不等于
   问题，也不等于没问题。
8. **低优先级机器信号会被社区放大**：因此名单页必须保留 caveat，并优先人工复核。

## 5. 人工复核与修正

- 任何研究者/论文的 `human_review`、`review_status` 都从 `machine_only` 开始。
- 更正数据错误：直接改 JSON 并说明依据（PR 中给出官方页面或 DOI）。
- 质疑研究者：**不要**直接改自动名单或 `watchlist`；必须走
  [evidence-bundle.md](evidence-bundle.md) 的证据包流程。
- 维护者接受 watchlist 条目前，应完成：可复现性检查、反证检查、利益冲突披露、
  给被质疑者回应机会、隐私最小化。
- 争议解决与撤回机制见 [../GOVERNANCE.md](../GOVERNANCE.md)。

## 6. 取证线索（图像、补充表格、数值）

数据可得性审计之外，另有独立的取证分诊层，完整规则见
[forensics.md](forensics.md)。要点：

- **图片来源**：Nature 文章页的正文图与 Extended Data 图，统一 `lw1200` 尺寸，
  按 DOI 过滤，默认每篇最多 40 张。
- **图片方法**：SHA-256 精确重复；可选 Pillow 时加入 64-bit dHash 与 pHash，
  只比较不同论文的整图；裁剪、旋转、子图/条带复用不在当前检测范围。
- **补充表格**：下载并解析 `.xlsx`/`.xlsm` 的 OOXML 内容，读取公式文本而非执行宏；
  额外记录隐藏工作表/行列、外部链接、VBA、随机数公式（`RAND`、`RANDBETWEEN` 等）
  以及单引用常量算术派生公式（如 `=A1+0.3`，`supplement_formula_derived_values`，
  low；正常归一化也可能产生）。多引用、函数、区域公式只作为普通残留（info）。
  `.xls` 只记录未解析，PDF/视频等跳过。
- **数值结构**：对 XLSX 数值列和 CSV/TSV 做常量、等差、重复值、重复数值块等保守
检查；重复块（`repeated_value_block`，至少 5 个连续数值、块内不同值数量满足
`max(3, min(5, 块长//2))`、最高频值占比≤70%、整列最高频值占比<50%，且不是等差
序列，同一列原位重复或同一表不同列之间重复）为 low（共享坐标轴/索引列很常见，
故不进入研究者级机器名单）。
- **数字分布**：仅对固定小数位宽、纯十进制、零占比≤10% 的原始数值文本做末位数字
  卡方检验（`terminal_digit_bias`，≥50 行、≥7 种末位、`alpha=1e-4`），避免 R 省略
  尾随零导致的假阳性；Benford 首位数字检验（`benford_leading_digit_bias`，≥100 个
  正数、`max/min≥10`、≥8 种首位数字，跳过稠密整数序列）只用于首位数字。两者均只
  输出机器线索；末位均匀性不是普适定理，Benford 要求数据跨多个数量级。
  详见 [forensics.md](forensics.md)。
- **输出隔离**：逐篇取证结果在 `data/forensics/<institution-id>/`，跨论文图片比较在
  `image-similarity.json`，研究者级机器线索只在 `data/lists/forensics-flags.json`；
  不会自动写入 `watchlist`，也不改变数据可得性报告的 `paper_status`。
- **信号强度**：`supplement_formula_rng` 为 high；图片精确/近重复（含跨论文）为
  medium；重复数值块（含跨列）、派生公式、数字分布偏差、隐藏行、外链、常量/等差/
  重复值等为 low；仅用于决定人工复核顺序。
