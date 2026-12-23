# `data/watchlist/`

本目录只放**已获维护者分配编号**、正在审核或已接受/已澄清的人工复核条目。
每个文件一个条目，文件名与 `id` 相同，例如 `WL-2026-0001.json`。

- 从 `templates/watchlist-entry.json` 复制，不要直接提交 `data/watchlist/TEMPLATE*`。
- 提交 PR 时 `maintainer_review.decision` 必须为 `pending`；只有维护者能改为
  `accepted` / `rejected`。
- 条目必须随附 `data/evidence/<id>/` 证据包（含 `manifest.json`）。
- 参见 [CONTRIBUTING.md](../../CONTRIBUTING.md) 与
  [docs/evidence-bundle.md](../../docs/evidence-bundle.md)。
