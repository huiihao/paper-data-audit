# `data/evidence/`

本目录存放人工复核条目的证据包，每个条目一个子目录：

```
data/evidence/WL-2026-0001/
  README.md
  manifest.json
  ...
```

用 `python scripts/evidence_manifest.py seal data/evidence/WL-2026-0001 --bundle-id WL-2026-0001`
生成 `manifest.json`，提交前运行 `... check`。

不要提交：未授权全文、患者/私人信息、未发表数据、密码/令牌/API Key、
与质疑点无关的第三方个人资料。
