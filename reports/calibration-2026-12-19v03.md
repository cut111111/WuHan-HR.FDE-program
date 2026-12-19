# MiniMax 校准记录（2026-12-19，v0.3）

- 样本：calibration_chenhai_20261219.txt（脱敏构造）
- 模型：MiniMax-M3.1-Flash

| 单元 | effort | max_tokens | finish | 耗时(s) | in | cached | out | 估算成本(CNY) | 命中率 | dropped | pending | retries |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A1 | low | 8000 | stop | 6.30 | 832 | 128 | 1127 | 0.0052248 | 1.0 | 0 | 0 | 0 |
| A1 | medium | 8000 | stop | 17.77 | 832 | 128 | 3721 | 0.0156008 | 1.0 | 0 | 0 | 0 |
| A3 | medium | 12000 | stop | 7.78 | 970 | 128 | 1068 | 0.0051268 | None | 0 | 1 | 0 |
| A7 | medium | 12000 | stop | 22.86 | 913 | 0 | 1523 | 0.007005 | None | 0 | 0 | 0 |

成本为按公开单价估算，以账单为准；usage 缺失记为未知。

## 门禁与导出

- A3: internal=200 client=409 codes=['unauthorized_case', 'unauthorized_evidence'] auth=internal_only
- A7: internal=200 client=409 codes=['unauthorized_case', 'unauthorized_evidence'] auth=internal_only
- manual_no_evidence: internal=409 client=None codes=['no_evidence'] auth=internal_only

## 检查项

- [x] 样本上传到 RustFS :: sha=b1bd395c7ac4 parse=text
- [x] A1 入队 queued :: run_id=333ce1ba
- [x] A1 入队 queued :: run_id=cf80ce73
- [x] A1 low 产出证据卡 :: cards=6
- [x] A1 medium 产出证据卡 :: cards=7
- [x] A3 入队 queued :: run_id=f42b52d0
- [x] A7 入队 queued :: run_id=ba80bbff
- [x] A3 内部版导出 :: status=200
- [x] A7 内部版导出 :: status=200
- [x] 无证据结论被门禁拦截 :: status=409 codes=['no_evidence']
- [x] 导出历史有记录 :: records=5
