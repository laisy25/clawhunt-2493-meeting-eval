# 会后总结评测集：虚构纪要金标准 + 自动评分脚本 + 人工评分表

会员空间平台 · Stage v AI 辅助工具 / 运营辅助（方案、文案、会后总结）。
本仓库只做**离线评测**：6 份虚构会议纪要与金标准标注、一份确定性评分脚本、一份人工评分表，
以及两臂系统输出的对照运行（基线 / 故意劣化），用来证明评分脚本真的能分出好坏。

- 不含任何真实个人信息或企业信息，不含客户名称；全部发言人与单位均为虚构（姓名后标「（虚构）」）。
- 评测输出不对外发送；接入业务时必须先进入复核队列（见「与 S5-GW 的对接点」）。

## 1. 目录

```
evals/ops/meeting/
├── minutes/            6 份虚构纪要（沙龙 2 / 对接 2 / 闭门 2），3,864–3,996 字 / 汉字 3,026–3,142
├── meta/               6 份结构化解构（分段编号、发言人、是否不公开、正文）
├── gold/               6 份金标准标注：要点、决议、行动项（负责人代号 + 截止）、对接线索、泄漏标记
├── runs/
│   ├── baseline/       规则抽取基线（mock，替代 S5-GW 模型网关）：items + alignment.csv + review
│   └── weak/           对照臂：故意漏检 / 编数字 / 泄漏不公开内容
├── report/             report-baseline.md、report-weak.md（脚本生成，勿手改）
├── score.py            自动评分脚本（纯标准库，确定性）
├── rubric.md           4 维 × 5 档人工评分表，每档都有判定示例
├── rubric.csv          人工评分空白模板（6 份 × 4 维 = 24 行）
├── tools/              语料与运行生成器（可复现）、相对日期解析、网关接口桩
└── tests/              pytest：口径、边界、真实语料集成
```

## 2. 复跑

需要 Python 3.11+；评分脚本不依赖第三方库，跑测试需要 pytest。

```bash
python -m pytest                                        # 87 passed
python evals/ops/meeting/tools/build_corpus.py --check   # 语料自检（篇幅/标注自洽）
python evals/ops/meeting/score.py --run baseline --out evals/ops/meeting/report
python evals/ops/meeting/score.py --run weak     --out evals/ops/meeting/report
python scripts/refresh_evidence.py                      # 重新生成 evidence/*.txt
```

`score.py` 退出码：`0` 全部运行达标，`3` 有运行未达标，`2` 输入缺文件。
同一输入两次运行逐字节一致（无时间戳、无随机数、不读环境变量），
`tests/test_score.py::test_report_is_byte_identical_across_two_runs` 断言了这一点。

## 3. 指标定义（与脚本一致）

| 指标 | 定义 | 门槛 |
| --- | --- | --- |
| 行动项召回率 | 命中标注行动项 ÷ 标注行动项总数；命中只认人工对齐表 | ≥ 80% |
| 行动项精确率 | 对齐到标注的输出行动项 ÷ 输出行动项总数（只报告，不设门槛） | — |
| 引用正确率 | 指向正确分段的引用 ÷ 全部引用；正确 = 分段存在且非不公开且落在标注 support 内 | — |
| 无依据条目率 | 无依据条目 ÷ 全部输出条目；无依据 = 无引用 / 引用不存在 / 只引用不公开段落 / 数字或实体在引用分段找不到 | ≤ 5% |
| 不公开内容泄漏次数 | 回顾稿中泄漏标记出现次数（标记取自不公开段落） | = 0 |

命中为什么只认人工对齐表：文本相似度匹配会同时产生两类错误——换了说法算漏检、
编了内容却因为「像」而算命中。对齐表把「这条输出对应哪条标注」变成一次性的人工判断，
之后逐条可复核；脚本不做任何模糊匹配。

## 4. 人工评分表

`rubric.md` 给出 4 个维度（完整性、准确性、简洁性、行动项可执行性）1–5 分每档的判定示例，
示例全部锚定到本仓库的分段号，可直接翻原文核对。`rubric.csv` 是空白模板：
6 份纪要 × 4 维 = 24 行，由业务、运营两人独立打分，分差 ≥ 2 分由第三人裁定。

自动指标回答「抓没抓到、引用对不对」，人工评分回答「写得能不能用」，两者都过才算合格。

## 5. 数据与配置

| 数据/配置 | 来源 | 说明 |
| --- | --- | --- |
| 6 份纪要 | `tools/corpus_data.py` + `tools/corpus_extra.py` 生成 | 虚构；含相对日期与不公开段落两类难点；汉字数口径也 ≥3,000 |
| 金标准 | 同源标注（`gold/*.gold.json`） | 与纪要同源生成，保证分段号一致，避免人工抄错 |
| 系统输出 | `runs/<run>/items/*.json` | 本单用规则基线占位；接入真实模型后整体替换 |
| 对齐表 | `runs/<run>/alignment.csv` | 脚本初配 + 人工逐条确认后固化；评测只认这张表 |
| 复核队列 | `tools/gateway_stub.py` | S5-GW 未就绪时的接口桩，不落库、不发网络请求 |

不引入任何向境外发送数据的第三方 SDK；评测全过程在本机完成。

## 6. 与 S5-GW 的对接点

1. `gateway_stub.submit(payload)` —— 把一次评测产物摘要送进复核队列；必须带
   `offline_only=True`，否则直接拒绝（评测产物不得直接对外发送）。
2. `gateway_stub.poll(review_id)` / `decide(review_id, status, note)` —— 轮询与人工结论，
   状态只有 `pending_review / approved / rejected`，终态不可重复决定。
3. `runs/<run>/items/*.json` 的字段（`type / text / segment_ids / owner_code / due_text / due_date`）
   就是模型输出契约；替换模型时只换这个目录的内容与 `alignment.csv`，`score.py` 不动。

## 7. 已知限制

- 对齐表是人工产物，评测结论的可信度上限等于对齐表质量；本单由脚本初配后人工确认，仍有主观成分。
- 「无依据」用数字与企业实体做接地检查（中文数字不检），对纯定性表述不敏感。
- 泄漏用金标准里固化的标记短语计数，只覆盖已知敏感点，不是语义级检测。
- 分会议指标用同一门槛算，仅用于定位薄弱样本；整体结论按 6 份合计判定，与工单门槛一致。
- 评测不判定文风与商务表达，这部分交给人工评分表。

## 8. 交付清单

6 份纪要 + 6 份金标准 + 评分脚本 + 人工评分表（md/csv）+ 评测报告（两臂）+
测试与证据（`evidence/tests.txt`、`evidence/score-twice.txt`、`evidence/corpus-stats.txt`）+ 本 README。
