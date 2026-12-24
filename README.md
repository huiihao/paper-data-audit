# paper-data-audit

对研究者的公开论文做**数据可得性（data availability）**的程序化核查，并对公开图件、
补充表格与数值结构做取证线索检查，生成可复核的白名单、透明度待核验名单、机器线索
名单与人工复核观察名单。

> [!IMPORTANT]
> **这不是学术不端认定平台。**
> - 自动结果只描述“论文的数据可用性声明能否被核验到公开仓库/附件”，**不能证明数据造假**。
> - `whitelist` 只表示在已检查的论文范围内未发现数据可得性问题，**不是科研诚信认证**。
> - `transparency_flags` 是机器信号（例如“数据可依请求获取”“链接失效”），**必须人工复核**。
> - `forensics-flags` 是图像重复、随机数公式、数值结构等取证线索，**不是造假结论**，
>   也不进入 `watchlist`。
> - `watchlist` 只存放经过维护者复核、带证据包、联系方式和回应机会的具体质疑。
> - 公开数据不包含个人邮箱、电话、照片或举报人身份。watchlist 中只写提交者**可公开**
>   的联系渠道（如 GitHub @handle）；私人联系方式由维护者通过 GitHub 私下处理，不入库。

## 当前范围

首批对象：**西湖大学生命科学学院**（[官方名册](https://sls.westlake.edu.cn/Our_Faculty/)）与
**西湖大学医学院**（[官方名册](https://medicine.westlake.edu.cn/Faculty/)）的公开教员名册，
含两院联合聘任人员。

- 名册抓取自两院公开页面（生命科学学院 98 位、联合聘任 21 位、医学院新增 24 位；以
  `roster.json` 当前内容为准）。
- 通过 OpenAlex 机构标识（ROR `https://ror.org/05hfa4n20`）匹配作者；匹配失败者进入
  `unresolved_authors`，不会被静默忽略或归入白名单。
- 论文范围：2015 年以来、OpenAlex 标记为 Nature Portfolio 的论文。
- 数据来源：OpenAlex、publisher（nature.com）的 Data/Code availability 声明，必要时
  回退到 Europe PMC 全文 XML。

完整状态以 `data/lists/` 和 `data/summaries/` 为准；`README` 不硬编码统计数字，避免过期。

## 它做什么 / 不做什么

**做：**

1. 拉取机构公开名册，并尽量可靠地把研究者映射到 OpenAlex 作者 ID。
2. 收集 Nature Portfolio **原始研究论文**（article / letter / data-paper；排除综述、更正、撤稿声明、新闻评论等）的 Data availability / Code availability 声明。
3. 把声明分类为：公开仓库、受控访问、依请求获取、仅附件、不适用、无法判断。
4. 只对**具体记录链接**（仓库记录 URL 或由登记号推导的链接）做可达性检查；UniProt、PDB 首页等“论文使用的通用资源”不算作论文自身数据的公开证据。结果保存成可追溯的 JSON 报告。
5. 生成机器名单，并支持社区通过 PR 提交更正与带证据的人工复核条目。
6. 在 CI 中校验 schema、统计一致性、证据包哈希与 PR 必备信息。
7. 抓取论文图件与补充表格，做图片精确/感知重复、XLSX 公式（随机数公式与
   `=A1+0.3` 类单引用派生公式）、数值重复块、末位数字卡方与 Benford 首位数字分诊，
   输出独立于数据可得性报告的机器线索。

**不做：**

- 不抓取、不推断、不评价“造假动机”。
- 不替代期刊、机构或资助方的正式调查。
- 不把图片相似度、随机数公式、数值结构等自动信号当作造假结论或自动加入 watchlist；
  它们只作为人工复核线索，须另行举证。
- 不公开个人邮箱、电话、照片、举报人身份等不必要个人信息。

## 名单与状态

| 文件 | 含义 |
| --- | --- |
| [`data/lists/whitelist.json`](data/lists/whitelist.json) | 目标论文全部为 `verified_public` / `controlled_access` / `not_applicable` |
| [`data/lists/transparency-flags.json`](data/lists/transparency-flags.json) | 至少一篇目标论文存在数据可得性缺口，需人工看 |
| [`data/lists/official-actions.json`](data/lists/official-actions.json) | 涉及撤稿等官方记录 |
| [`data/lists/insufficient-information.json`](data/lists/insufficient-information.json) | 检索失败、链接未核验、仅附件或尚未审计，信息不足 |
| [`data/lists/no-target-papers.json`](data/lists/no-target-papers.json) | 作者身份已确认，但 2015 年以来没有进入检查范围的论文（不代表没有论文） |
| [`data/lists/unresolved-authors.json`](data/lists/unresolved-authors.json) | 尚未能确认 OpenAlex 作者身份 |
| [`data/lists/watchlist.json`](data/lists/watchlist.json) | 人工复核并接受的证据条目，初始为空 |
| [`data/lists/forensics-flags.json`](data/lists/forensics-flags.json) | 图像/补充表格/数值结构机器线索，状态为 `machine_signal_review`，只收 high/medium（随机数公式、图片精确/近重复），**不是嫌疑名单** |
| [`data/lists/source-data-review.json`](data/lists/source-data-review.json) | 所有标注 Source Data 的论文的完整复核队列（含无信号论文），按 Source Data 信号优先级排序；**不是嫌疑名单** |

### 论文级状态

| `paper_status` | 含义 |
| --- | --- |
| `verified_public` | 声明指向公开仓库的具体记录或含登记号，至少一个具体记录链接可达，且没有“依请求获取”的附加条款 |
| `controlled_access` | 受控访问（如 dbGaP），链接未发现损坏 |
| `needs_review` | 依请求获取、部分依请求、声明缺失/含糊、链接损坏等 |
| `not_applicable` | 综述等不产出新数据的论文，或声明明确说无需数据 |
| `unverified` | 声明指向仓库但只有通用数据库首页、没有具体记录链接，或链接未通过可达性检查/未检查 |
| `not_checked` | 未能取到 publisher/Europe PMC 页面 |
| `supplementary_only` | 仅称数据在补充材料中，未提供可核验仓库 |
| `retracted` | OpenAlex 标记为撤稿 |

详细规则、已知误差与状态转换见 [docs/methodology.md](docs/methodology.md)。

## 快速开始

核心流程只依赖 Python 3.10+ 标准库，无需安装第三方包；只有图片感知哈希需要可选
依赖 Pillow。

```bash
git clone https://github.com/huiihao/paper-data-audit.git
cd paper-data-audit

python scripts/cli.py fetch-roster
python scripts/cli.py resolve-authors
python scripts/cli.py fetch-works
python scripts/cli.py audit
python scripts/cli.py build-lists
python scripts/cli.py validate
python -m unittest discover -s tests
```

可选的图像感知哈希需要 Pillow；不装 Pillow 时仍会做 SHA-256 精确检查并解析表格：

```bash
pip install pillow

python scripts/cli.py forensics --workers 4
python scripts/cli.py forensics-report
python scripts/cli.py validate
```

常用参数：

```bash
# 只跑某位研究者（id 来自 data/institutions/<inst>/roster.json）
python scripts/cli.py audit --researcher westlake-kunliang-guan

# 调试单篇论文
python scripts/cli.py show-paper westlake-kunliang-guan 10.1038/s41467-023-41585-z

# 只对某位研究者/某篇 DOI 做图件与补充表格分诊
python scripts/cli.py forensics --researcher westlake-kunliang-guan
python scripts/cli.py forensics --doi 10.1038/s41467-023-41585-z --force

# 查看某篇论文的图片与补充表格细节
cat data/forensics/westlake-university/<researcher-id>/<report-file>.json

# 人工确认 OpenAlex 身份后回填
python scripts/cli.py resolve-authors --set-author westlake-someone=A5012345678

# 给 OpenAlex 一个联系邮箱（礼貌池），也可用环境变量 OPENALEX_MAILTO
python scripts/cli.py --mailto you@example.org fetch-works

# 使用免费的 OpenAlex API Key（每日预算独立于共享 IP 免费额度）
# 在 https://openalex.org/ 注册后获取，写入环境变量即可自动附带
export OPENALEX_API_KEY=your-key-here
# 或者把 Key 单独写进仓库根目录的 .openalex_key（已 gitignore，不会被提交）

# 查看进度
python scripts/cli.py status
```

注意：

- 初次抓取会访问 OpenAlex、nature.com、Europe PMC 与仓库站点。请保持 `--workers` 为默认
  或更低，避免给对方服务造成压力。
- OpenAlex 无 Key 时按出口 IP 共享每日免费额度，可能返回 429
  `Insufficient budget`；此时错误信息会给出重置时间。配置 `OPENALEX_API_KEY`
  或等额度重置后重跑 `fetch-works`（已抓取的文件会跳过）。
- 自动审计会**覆盖**该研究者已有的报告与摘要后重写；`audit --max-papers N` 仅用于抽样
  调试，不应提交不完整结果。
- 网络/限流失败会产生 `not_checked` 与 `insufficient_information`，属于正常状态，重跑后
  可更新。

## 数据目录

```
data/
  institutions/<institution-id>/roster.json       # 名册与 OpenAlex 映射
  works/<institution-id>/<researcher-id>.json    # OpenAlex 论文池
  reports/<institution-id>/<researcher-id>/      # 每篇目标论文一份报告
  summaries/<institution-id>/<researcher-id>.json
  forensics/<institution-id>/<researcher-id>/    # 每篇论文的图片与补充表格线索
  forensics/<institution-id>/image-similarity.json
  lists/                                          # 自动生成的名单
  watchlist/                                      # 人工复核条目（初始为空）
  evidence/<watchlist-id>/                        # 证据包（文件 + manifest.json）
schemas/                                          # JSON Schema（校验器为仓内实现）
paperaudit/                                       # 核心库（纯标准库）
scripts/cli.py                                    # 命令行入口
tests/                                            # 单元测试
docs/                                             # 方法学、证据包规范
```

## 参与共建

欢迎以下 PR / issue：

1. **更正数据**：作者匹配错误、论文漏收、DAS 变化、链接状态更新。
2. **改进方法**：新出版商、新数据仓库、更稳健的声明解析；需补测试。
3. **提交人工复核条目**：必须包含具体 claim、可复现证据包、提交者 GitHub 与联系方式，
   并给被质疑者回应机会；流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。
4. **扩充机构**：先开 issue 讨论，再按同一 schema 增加机构，不要复制粘贴出第二套格式。

提交前请阅读：

- [CONTRIBUTING.md](CONTRIBUTING.md) — 贡献流程、PR checklist
- [GOVERNANCE.md](GOVERNANCE.md) — 维护者职责、证据门槛、回应与申诉
- [docs/evidence-bundle.md](docs/evidence-bundle.md) — 证据包格式与哈希
- [docs/forensics.md](docs/forensics.md) — 图片复用、Excel 公式与数值结构检查的边界
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — 行为准则
- [PRIVACY.md](PRIVACY.md) — 个人信息处理

## 许可

- 代码：MIT，见 [LICENSE](LICENSE)。
- 数据与文档：CC BY 4.0，见 [DATA_LICENSE](DATA_LICENSE)。

## English summary

`paper-data-audit` is a Python toolkit for auditing the **data availability**
of papers by a given institution, starting with the School of Life Sciences at
Westlake University. It resolves authors via OpenAlex, collects Nature
Portfolio data/code availability statements, checks repository links, and
adds a separate forensic triage layer: whole-figure exact/perceptual duplicate
checks, supplementary XLSX formula inspection (including leftover RAND /
RANDBETWEEN formulas), and conservative numeric-structure checks. It publishes
transparent machine-generated lists plus a human-reviewed, evidence-backed
watchlist. It is **not** a misconduct finder, and automated image, formula or
numeric signals are **not** findings of fabrication.
