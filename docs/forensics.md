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
- 每个工作表每列最多 5000 个数值，做简单结构检查。

不执行宏、不计算公式、不打开 Excel、不修改工作簿。

### 信号

| 信号 | 含义 | 优先级 |
| --- | --- | --- |
| `supplement_formula_rng` | 补充工作表里仍有随机数公式（如 `=RANDBETWEEN(...)`），可能说明提交值由公式生成或未清理 | high |
| `supplement_formula_present` | 有普通公式残留（也可能是正常的计算模板） | info |
| `supplement_hidden_sheets` | 存在隐藏工作表 | low |
| `supplement_hidden_rows_columns` | 存在隐藏行/列 | low |
| `supplement_external_links` | 引用外部工作簿 | low |
| `supplement_macro_enabled` | 含 VBA 工程 | low |
| `supplement_numeric_anomalies` | 数值列出现常量、等差、重复值等结构 | low |

“Excel 表格没将造假数据如何获得的公式删除”在本项目中的对应检查是：
**直接读取公式文本**，尤其是随机数公式、填充公式和隐藏辅助列；这比只看最终数值
可靠。但公式残留本身不等于造假：模板、模拟、教学示例、数据脱敏、作者未清理草稿
都可能留下公式。需要结合论文、代码、作者说明和原始记录判断。

## 三、数值结构

对数值列做保守的启发式扫描，仅输出“看一眼”的线索：

- `constant`：至少 8 个数值全相同；
- `arithmetic_sequence`：至少 8 个数值且变化量恒定；
- `repeated_values`：至少 12 行、唯一值 3 个以上但不超过 25%、且最高频值至少出现
  `max(3, 25%)` 次。

这类模式可能是真实重复测量、取整、实验设计或数据清理；没有统计建模和原始数据时，
不能把它们当作“随机数生成”或造假证据。项目不会仅凭这些信号自动把论文标成
`needs_review` 之外的任何结论。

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
（随机数公式、图片精确/近重复命中）。`low`/`info` 观察（普通公式残留、隐藏行、
隐藏工作表、数值等差/常量等）保留在逐篇取证报告中，但不会让研究者进入研究者级
名单。某位研究者出现只表示“至少一篇论文有机器信号”。它**不是**嫌疑名单，也不等于
数据可得性名单中的 `transparency_flags`。进入 `watchlist` 仍需按
[证据包规范](evidence-bundle.md) 与 [治理规则](../GOVERNANCE.md) 提交经过人工复核的
具体条目。

## 五、常见问题

### 1. 图片下载失败很多怎么办？

先看 `data/forensics/...json` 里的 `image_reuse.notes` 与单张图的 `error`。可能原因：
出版商限流、图片过大、网络超时。重跑时已有成功结果会跳过（`--force` 可重做）。

### 2. XLSX 解析失败怎么办？

看 `supplements.files[].error` 与 `status`。常见原因：加密工作簿、超大压缩包、
旧版 `.xls`、非标准 OOXML。解析失败不会被当作“没有公式”。

### 3. 有人要求删除一条线索？

按 [隐私规则](../PRIVACY.md) 与 [治理规则](../GOVERNANCE.md) 处理：先核对事实，
更正或撤下不成立的内容；机器线索本身也会在下一次重跑后被替换。不要直接删掉
`forensics-flags.json` 后手工改回，校验会检查它与报告的一致性。

### 4. 为什么不做图片裁剪/旋转/拼接检测？

当前阶段优先做可复现、低误报的整图哈希与公式解析。更细的图像取证（子图匹配、
拼接检测、旋转不变特征、条带重复）需要独立工具、人工标注与误报评估，欢迎按
[CONTRIBUTING.md](../CONTRIBUTING.md) 讨论和贡献，但不应在未验证前把结果写成“造假证据”。
