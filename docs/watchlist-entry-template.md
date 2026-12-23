# 人工复核条目模板说明

可从 [`templates/watchlist-entry.json`](../templates/watchlist-entry.json) 复制，
把 `id` 改为维护者分配的编号（`WL-YYYY-NNNN`），并同步修改 `evidence_bundle`。

填写要点：

- `claims[].claim`：一条一个可证伪的具体问题，写明论文内位置与所需解释；
  不要写“data fabrication”或“造假”等结论性指控。
- `claims[].evidence_refs`：相对证据包目录的路径，必须真实存在且最好写入
  `manifest.json`。
- `submitted_by.contact`：**可公开**的联系渠道（GitHub @handle 即可）。
- `right_of_reply`：给作者的回应留位置；公开前至少等待 14 天。
- `evidence_bundle` 使用仓库相对路径，不要写绝对路径或 `..`。

完整规则见 [GOVERNANCE.md](../GOVERNANCE.md) 与
[docs/evidence-bundle.md](evidence-bundle.md)。
