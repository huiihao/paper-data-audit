# 图像复用、补充表格与数值结构检查

这套检查回答的是：**在公开可得的论文页面、图件和补充表格中，是否存在值得人工复核的
异常线索？** 它不回答“是否造假”，也不会自动生成 watchlist 条目。

## 为什么单独一套输出

数据可得性检查（`data/reports/`）与取证线索检查（`data/forensics/`）是两套独立报告：

- 数据可得性报告：论文是否给出可核验的公开数据/代码记录。
- 取证线索报告：论文的图件、补充表格与数值列是否存在重复、公式残留、随机数公式等
  机器信号。

把两者混在一张“嫌疑名单”里会误导公众。取证线索只进入
[`data/lists/forensics-flags.json`](../data/lists/forensics-flags.json)，状态固定为
`machine_signal_review`，并带明确的“非认定”声明；[`watchlist.json`](../data/lists/watchlist.json)
仍然只接受带证据包、联系方式和维护者复核的具体条目。

## 一、图片复用

### 抓取对象

- 论文正文图：`media.springernature.com/.../springer-static/image/...`，统一请求
  `lw1200` 尺寸。
- Extended Data 图：`.../springer-static/esm/...`。
- 只取与当前 DOI 后缀一致的图片；`MOESM` 补充文件、作者头像、期刊广告等被排除。
- 每篇论文默认最多 40 张图。

### 检查方法

| 方法 | 能发现 | 不能发现 |
| --- | --- | --- |
| SHA-256 精确哈希 | 字节完全相同的图片（同一论文内或不同论文之间） | 重新编码、缩放、裁剪 |
| 64-bit dHash | 整体布局近似、轻微缩放/压缩差异 | 子图、条带、局部翻转 |
| 64-bit pHash（DCT） | 整体结构近似、亮度/压缩差异 | 旋转、拉伸、局部拼接 |

近重复阈值（`DEFAULT_THRESHOLDS`）：

- `phash_max = 6`
- `dhash_max = 6`
- `aspect_log_max = 0.25`（纵横比差异的自然对数上限）
- `min_detail_stddev = 5.0`（纯色/近纯色低信息图片不参与近重复比较）

近重复只比较**不同论文**的图；同一论文内的比较写入该论文的报告。
没有 Pillow 时仍会做 SHA-256 精确检查，只是不产生感知哈希。感知哈希是可选依赖：

```bash
pip install pillow
```

### 输出与解读

- `image_exact_duplicate_within_paper`：同一论文内两张图字节完全相同。
- `image_near_duplicate_within_paper`：同一论文内 pHash/dHash 同时命中阈值。
- `image_exact_duplicate_cross_paper`：不同论文的图字节完全相同。
- `image_near_duplicate_cross_paper`：不同论文的图感知哈希同时命中阈值。
- `image_fetch_failed` / `image_too_large`：抓取失败或超过大小限制。

**重要限制**：整图哈希无法检测裁剪、旋转、子图复用、条带复用和对比度变化；
同一张示意图、图表模板或公共素材在不同论文中出现也可能是正当复用。命中时必须看
原始图、图注、论文说明、作者解释与期刊更正，不能据此下结论。

## 二、补充表格与 Excel 公式

### 抓取对象

从 Nature 文章页提取 `static-content.springer.com/esm/.../MediaObjects/...` 链接，
只下载并解析：

- `.xlsx` / `.xlsm`：用 Python 标准库 `zipfile` + XML 读取 OOXML 包；
- `.csv` / `.tsv`：读取前 5000 行；
- `.xls`：只记录“未解析”，不执行任何宏；
- PDF、视频、图片、压缩包：跳过。

单个附件默认上限 60 MB（`--max-mb` 可调）。

### 解析内容

- 工作表名称、可见性（`hidden` / `veryHidden`）；
- 隐藏行、隐藏列、工作表保护；
- 每个公式单元格的公式文本与缓存值；
- 随机数相关函数：`RAND`、`RANDBETWEEN`、`RANDARRAY`、`RANDOM`、
  `RANDOMBETWEEN`、`RANDNORM`、`RANDPOISSON`、`RANDEXP`、`RANDNORMAL`；
- 外部链接、VBA 宏（`vbaProject.bin`）、定义名称；
- 每个工作表最多读取 5000 个数值单元格（跨列合计上限），做简单结构检查；同一工作表
  至少两列有数据时，还会跨列查找重复的连续数值块。

不执行宏、不计算公式、不打开 Excel、不修改工作簿。

### 信号

| 信号 | 含义 | 优先级 |
| --- | --- | --- |
| `supplement_formula_rng` | 补充工作表里仍有随机数公式（如 `=RANDBETWEEN(...)`），可能说明提交值由公式生成或未清理 | high |
| `supplement_formula_derived_values` | 只有单个单元格引用加常量/四则运算的派生公式，例如 `=A1+0.3`、`=A1*2`、`=(A1-1)/4`，或直接 `=A1` | low |
| `supplement_formula_present` | 有普通公式残留（也可能是正常的计算模板） | info |
| `supplement_hidden_sheets` | 存在隐藏工作表 | low |
| `supplement_hidden_rows_columns` | 存在隐藏行/列 | low |
| `supplement_external_links` | 引用外部工作簿 | low |
| `supplement_macro_enabled` | 含 VBA 工程 | low |
| `supplement_repeated_value_blocks` | 至少 5 个连续数值组成的数据块在另一位置重复出现（同一列或同一表不同列之间），且含至少 3 个不同值、不是等差序列 | low |
| `supplement_digit_bias` | 末位数字卡方检验或 Benford 首位数字检验命中（详见下一节；仅作低优先级线索） | low |
| `supplement_numeric_anomalies` | 数值列出现常量、等差、重复值等结构（兜底信号） | low |

“Excel 表格没将造假数据如何获得的公式删除”在本项目中的对应检查是：
**直接读取公式文本**，尤其是随机数公式、填充公式和隐藏辅助列；这比只看最终数值
可靠。但公式残留本身不等于造假：模板、模拟、教学示例、数据脱敏、作者未清理草稿
都可能留下公式。需要结合论文、代码、作者说明和原始记录判断。

派生公式检测只识别**无函数、无字符串、无区域引用、只有一个单元格引用**的公式；
支持 `$A$1`、跨工作表引用（如 `Sheet1!A1+0.3`）以及 `+ - * / ^` 和括号。它会把
公式原文、缓存值、源单元格（如 `A1`）写入 `derived_formula_samples`。多个引用
（`=A1+B1`）、调用函数（`=SUM(...)`）、区间（`=A1:A5`）只算普通公式残留
（info）。派生公式本身是正常数据整理的常见做法（单位换算、缩放），所以只作为
low 优先级观察，不进入研究者级名单；只有随机数公式仍是 high。重复数值块同理：
大量表格存在共享坐标轴、归一化列或重复的索引值，当前实现把
`supplement_repeated_value_blocks` 也保留在逐篇报告的低优先级观察中，不用它给研究者
表单列“嫌疑”。

## 三、数值结构

对数值列做保守的启发式扫描，仅输出“看一眼”的线索：

- `constant`：至少 8 个数值全相同；
- `arithmetic_sequence`：至少 8 个数值且变化量恒定；
- `repeated_values`：至少 12 行、唯一值 3 个以上但不超过 25%、且最高频值至少出现
  `max(3, 25%)` 次；
- `repeated_value_block`：至少 5 个连续数值组成的块，在另一位置原样重复出现
  （要求两个位置不重叠；块内不同值数量至少 `max(3, min(5, 块长//2))`，且最高频值
  占比不超过 70%；整段单一或近乎单一重复值不算“块”；每列最多报告 3 组，比较次数
  上限 20000）。整列最高频值占比达到 50% 时跳过块检查，避免稀疏 0 矩阵（例如
  `p_val` 列或表达矩阵）产生大量空块误报。
  同一张 XLSX 工作表的不同列之间也会做同样的 5 连值索引检查，命中时
  finding 带 `scope: "cross_column"`、`columns` 与各自的 `positions`；这用于发现
  “把一块数值复制到另一列”的情况，同样只比较不同列，并要求块内不同值与最高频值
  占比满足上述条件。

数值列只读取**公式单元格以外的缓存数值**（公式单元格以文本形式记录在公式检查里），
并保留原始单元格/CSV 文本用于末位数字提取，避免先转成浮点数时丢失末位精度。

### 末位数字过频：卡方拟合优度检验

对“某一位数字出现太多”的直觉，对应的标准工具是**末位数字均匀性检验**（terminal
digit test），而不是 Benford 定律。若一个连续测量值被四舍五入到固定小数位，在
理想条件下末位数字 0–9 应各约占 10%。设观测 count 为 `O_0...O_9`，总数
`n = sum(O_d)`，则

```
chi2 = sum_d (O_d - n/10)^2 / (n/10)
```

在“末位均匀”的零假设下近似服从自由度 9 的卡方分布；代码用正则化不完全 Gamma
函数计算右侧 p 值。命中时输出 `terminal_digit_bias`、各数字 count、统计量与 p 值。

实现门槛（缺一不可）：

- 至少 50 个数值，且至少出现 7 种不同的末位数字；
- 所有值来自**原始十进制文本**（CSV/TSV 字符串或 XLSX 原始值文本），不接受二进制
  浮点数；不匹配科学计数法（如 `6.10E-296`）；
- 所有值的小数位宽度**相同**且不超过 8 位。R/CSV 写出时常常省略尾随零
  （`1.230` 变成 `1.23`），此时末位 0 永远不会出现，对 0–9 均匀分布做检验会得到
  极端假阳性；所以变精度列直接跳过；
- 精确为 0 的值不超过 10%（`p_val` 等列大量 0 会天然破坏末位均匀）；
- `alpha = 1e-4`。

例如固定 3 位小数时，`1.230` 出现 41 次、其余数字各 1 次、共 50 行时，末位 0 的
count 为 41，chi-square 很大，p 远小于 `1e-4`。

要注意：

1. 这不是“概率小到几乎不可能”的定理，而是一个**拟合优度检验**；一个具体数字的
   出现次数服从二项分布，卡方把所有 10 个数字合在一起看。
2. 末位均匀也不是对所有数据都成立的定律：只有固定精度、连续测量、无系统性取整时
   才近似成立；仪器分辨率、只保留一位小数、`0.5` 步长、四舍五入到 5 的倍数等都会
   让某些末位偏多。
3. 代码没有做多重比较校正；扫描很多列时，即使 `alpha=1e-4`，也可能出现假阳性。
4. 幂律、对数变换、标准化后截断、只保留有效数字、仪器量化或人工取整都会改变
   末位分布；命中只表示“请检查这列是怎么产生的”。

### Benford 首位数字定律

用户可能想找的另一个定理是 **Benford's law**，但它说的是**首位有效数字**：
对跨多个数量级的正数集合，首位数字 d（1–9）的理论概率约为

```
P(d) = log10(1 + 1/d)
```

代码对 `>= 100` 个正数、`max/min >= 10` 且至少出现 8 种首位数字的列做卡方检验
（期望频数 `n * P(d)`，自由度 8，`alpha = 1e-4`），命中时输出
`benford_leading_digit_bias`。全为整数的稠密序列（例如 1..500 或行号/排名/ID，
唯一值占比 ≥50% 或 `max-min+1 <= 2*unique`）会跳过，避免把自然整数序列当财务数据。
Benford 不适用于末位数字，也不适用于范围很窄、人为取整、经过变换或并非自然跨越
数量级的数据。

### 结论边界

这类模式可能是真实重复测量、取整、实验设计或数据清理；没有统计建模和原始数据时，
不能把它们当作“随机数生成”或造假证据。统计检验只能把某列排到人工复核队列，
不能证明造假；项目不会仅凭这些信号自动把论文写入 `watchlist`。

## 四、跨论文与名单

```bash
# 1. 逐篇抓图、抓附件、解析
python scripts/cli.py forensics --workers 4

# 2. 跨论文图片比较，并生成机器线索名单
python scripts/cli.py forensics-report

# 3. 校验
python scripts/cli.py validate
```

每篇论文输出到
`data/forensics/<institution-id>/<researcher-id>/<与报告同名>.json`；跨论文结果写入
`data/forensics/<institution-id>/image-similarity.json`；研究者级线索写入
`data/lists/forensics-flags.json`。

`forensics-flags.json` 顶层的 `coverage` 记录已扫描论文与范围内论文数、
`scanned_by_researcher`（每位研究者已扫描论文数）。覆盖不完整时 `complete` 为
`false`，**不能**把未出现在名单中理解为“已检查且无信号”：先看
`scanned_by_researcher`，为 0 表示尚未扫描。逐篇报告中的 `papers_checked` 也只统计
已扫描论文。

`forensics-flags.json` 只收录 `review_priority` 为 `high` 或 `medium` 的论文
（随机数公式、`repeated_value_block`（含跨列）、图片精确/近重复命中）。
`low`/`info` 观察（末位/Benford 统计检验、普通公式残留、隐藏行、隐藏工作表、
单引用派生公式、数值等差/常量等）保留在逐篇取证报告中，但不会让研究者进入研究者级
名单。某位研究者出现只表示“至少一篇论文有机器信号”。它**不是**嫌疑名单，也不等于
数据可得性名单中的 `transparency_flags`。进入 `watchlist` 仍需按
[证据包规范](evidence-bundle.md) 与 [治理规则](../GOVERNANCE.md) 提交经过人工复核的
具体条目。

### Source Data 重点复核队列

`forensics-report` 还会生成
[`data/lists/source-data-review.json`](../data/lists/source-data-review.json)：
收录所有文章页明确标注为 **Source Data** 的附件所在论文（`source_data.files_found > 0`），
**包括没有任何机器信号的论文**。它不是嫌疑名单，而是“官方原始数据最值得优先看哪几篇”的
完整队列：

- 每篇取证报告新增 `source_data` 段：`status`、`files_found`、`files_inspected`、
  `files_skipped`、`files_failed`、`files[]`（label/filename/kind/status/bytes/
  sha256/signals/error）与 `signals`。
- 队列条目按该论文 Source Data 附件的最高信号 `review_priority` 排序（`high` 随机数
  公式、`medium` 重复数值块等、`low` 末位/Benford/隐藏行列/派生公式、`info` 普通公式）。
- `coverage` 记录已扫描论文/范围论文、含 Source Data 的论文数、附件数量与被检查/
  跳过/失败数，以及含 high/medium Source Data 信号的论文数。
- 队列基于标签中的 “Source Data” 文本识别；如果出版商改写标签、只放在不可下载的
  压缩包或页面结构变化，可能漏收。**未出现在队列中不等于没有 Source Data。**
- 查看顺序建议：先看 high/medium 条目，再按研究者/期刊抽查 low/info 条目；不要只因为
  某篇在队列里就认为它有问题。

### 人工排除（dismissed / cleared / rejected）

机器信号被人工核对认为不成立时，**不要删除原始信号**，而是在对应逐篇报告里记录
复核结论，保持证据链完整：

```json
"human_review": {
  "status": "dismissed",
  "reviewed_at": "2026-12-24T05:00:00Z",
  "reviewer": "maintainer",
  "reason": "两图共享版式与同一方法系列，但不是同一张图；官方分别提供 Source Data",
  "evidence": ["https://www.nature.com/articles/..."]
}
```

- `dismissed` / `cleared` / `rejected` 的论文不会再让研究者出现在
  `data/lists/forensics-flags.json`；逐篇报告仍保留 `signals` 与
  `review_priority`，方便追溯。
- 重新运行 `python scripts/cli.py forensics --force` 时，已记录的人工复核字段会
  被保留，不会被机器重扫覆盖。
- 记录后需重跑 `python scripts/cli.py forensics-report` 与
  `python scripts/cli.py validate`。

## 五、常见问题

### 1. 图片下载失败很多怎么办？

先看 `data/forensics/...json` 里的 `image_reuse.notes` 与单张图的 `error`。可能原因：
出版商限流、图片过大、网络超时。重跑时已有成功结果会跳过（`--force` 可重做）。

### 2. XLSX 解析失败怎么办？

看 `supplements.files[].error` 与 `status`。常见原因：加密工作簿、超大压缩包、
旧版 `.xls`、非标准 OOXML。解析失败不会被当作“没有公式”。

### 3. 有人要求删除一条线索？

按 [隐私规则](../PRIVACY.md) 与 [治理规则](../GOVERNANCE.md) 处理：先核对事实，
更正或撤下不成立的内容；机器线索本身也会在下一次重跑后被替换。人工复核结论
应记录在 `human_review` 字段中；不要直接删掉 `forensics-flags.json` 后手工改回，
校验会检查它与报告的一致性。

### 4. 为什么不做图片裁剪/旋转/拼接检测？

当前阶段优先做可复现、低误报的整图哈希与公式解析。更细的图像取证（子图匹配、
拼接检测、旋转不变特征、条带重复）需要独立工具、人工标注与误报评估，欢迎按
[CONTRIBUTING.md](../CONTRIBUTING.md) 讨论和贡献，但不应在未验证前把结果写成“造假证据”。
