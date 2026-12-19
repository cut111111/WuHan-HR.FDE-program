# MiniMax 校准记录（2026-12-19，v0.2）

- 样本：calibration_chenhai_20261219.txt（脱敏构造）
- 模型：MiniMax-M3.1-Flash

| 单元 | effort | max_tokens | finish | 耗时(s) | in | cached | out | 估算成本(CNY) | 命中率 | dropped | pending | retries |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A1 | low | 8000 | stop | 11.50 | 789 | 128 | 1134 | 0.0052098 | 1.0 | 0 | 0 | 0 |
| A1 | medium | 8000 | stop | 26.58 | 789 | 128 | 1812 | 0.0079218 | 1.0 | 0 | 0 | 0 |
| A3 | medium | 12000 | stop | 8.12 | 1058 | 128 | 950 | 0.0047428 | None | 0 | 5 | 0 |
| A7 | medium | 12000 | stop | 30.28 | 979 | 0 | 1513 | 0.007031 | None | 0 | 0 | 0 |

成本为按公开单价估算，以账单为准；usage 缺失记为未知。

## 门禁与导出

- A3: internal=200 client=409 codes=['unauthorized_case', 'unauthorized_evidence'] auth=internal_only
- A7: internal=200 client=409 codes=['unauthorized_case', 'unauthorized_evidence', 'number_without_source'] auth=internal_only
- manual_no_evidence: internal=409 client=None codes=['no_evidence'] auth=internal_only

## 检查项

- [x] 样本上传到 RustFS :: sha=b1bd395c7ac4 parse=text
- [x] A1 入队 queued :: run_id=c27dce74
- [x] A1 入队 queued :: run_id=1c69a7f1
- [x] A1 low 产出证据卡 :: cards=7
- [x] A1 medium 产出证据卡 :: cards=8
- [x] A3 入队 queued :: run_id=f582b195
- [x] A7 入队 queued :: run_id=daa6aca8
- [x] A3 内部版导出 :: status=200
- [x] A7 内部版导出 :: status=200
- [x] 无证据结论被门禁拦截 :: status=409 codes=['no_evidence']
- [x] 导出历史有记录 :: records=5
