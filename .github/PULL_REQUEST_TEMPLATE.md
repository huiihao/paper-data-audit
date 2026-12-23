## 本 PR 做了什么

<!-- 一两句说明；关联 issue 请写 Closes #123。 -->

## 类型

- [ ] 数据更正（名册/作者匹配/论文/声明/链接）
- [ ] 代码、测试或解析规则
- [ ] 文档/治理
- [ ] 人工复核条目（watchlist；需先有维护者分配的 WL 编号）
- [ ] 其他

## 证据与来源

<!-- 官方页面、DOI、OpenAlex 作者 ID、截图/运行命令等。 -->

## 针对 watchlist PR

- WL 编号：
- 具体可证伪的质疑点：
- 证据包路径与 manifest 校验结果：
- 是否已联系作者/期刊、通知时间与回应：
- 已做的反证检查（更正/撤稿、替代数据源、版本/方法差异）：
- 利益冲突披露：
- 是否含敏感个人信息、如何脱敏：

## 自检

- [ ] `python -m unittest discover -s tests` 通过
- [ ] `python scripts/cli.py validate` 通过
- [ ] 没有提交 `.cache/`、`.test-tmp/`、日志、密钥或私人信息
- [ ] watchlist 条目在审核中时 `maintainer_review.decision` 仍为 `pending`
- [ ] 涉及真人姓名/机构时措辞克制、结论与证据强度相称
