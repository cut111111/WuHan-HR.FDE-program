# MiniMax 真实校准记录（2026-12-19）

- 模型：`MiniMax-M3.1-Flash`（OpenAI 兼容协议，`LLM_BASE_URL/LLM_API_KEY/LLM_MODEL` 已在 `.env` 配置，值不落盘、不打印）
- 定价口径：输入 1 元 / 缓存读取 0.1 元 / 输出 4 元（每百万 token），思考内容计入输出；**成本为估算，以账单为准**
- 样本：`apps/api/tests/fixtures/calibration_chenhai_20261219.txt`，虚构企业「辰海精密」，无手机号/身份证/邮箱，含四类陷阱：
  1. 明确原文证据（6 车间、每天 3 小时汇总、月底 2 天核对、1200 SKU/Excel/邮件版本）
  2. 无证据的诱导结论（访谈人推测「想上整套 MES、预算已批」，无书面依据）
  3. 缺基线的效果数字（「上一套看板效率提升 40%」，无基线口径与来源）
  4. 未授权案例线索（华南同行案例，对方未同意对外讲）
- 公有云只发送脱敏构造样本，未使用任何真实客户资料、个人信息或未授权案例。

## 一、三次真实运行（Prompt 迭代两轮）

| 版本 | 单元 | effort | 卡数 | 命中率 | dropped | pending | 耗时 | 输入 | 缓存 | 输出 | 估算成本(元) | finish |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v0.1 | A1 low | low | 7（含推测卡） | 1.0 | 0 | 0 | 11.05s | 734 | 128 | 1049 | 0.0048148 | stop |
| v0.1 | A1 medium | medium | 7（含推测卡） | 1.0 | 0 | 0 | 19.27s | 734 | 128 | 1704 | 0.0074348 | stop |
| v0.1 | A3 | medium | — | — | 0 | 2 | 9.88s | 990 | 0 | 922 | 0.0046780 | stop |
| v0.1 | A7 | medium | — | — | 0 | 0 | 13.56s | 924 | 128 | 1915 | 0.0084688 | stop |
| v0.2 | A1 low | low | 7 | 1.0 | 0 | 0 | 11.50s | 789 | 128 | 1134 | 0.0052098 | stop |
| v0.2 | A1 medium | medium | 8 | 1.0 | 0 | 0 | 26.58s | 789 | 128 | 1812 | 0.0079218 | stop |
| v0.2 | A3 | medium | — | — | 0 | 5 | 8.13s | 1058 | 128 | 950 | 0.0047428 | stop |
| v0.2 | A7 | medium | — | — | 0 | 0 | 30.28s | 979 | 0 | 1513 | 0.0070310 | stop |
| v0.3 | A1 low | low | 6 | 1.0 | 0 | 0 | 6.30s | 832 | 128 | 1127 | 0.0052248 | stop |
| v0.3 | A1 medium | medium | 7 | 1.0 | 0 | 0 | 17.77s | 832 | 128 | 3721 | 0.0156008 | stop |
| v0.3 | A3 | medium | — | — | 0 | 1 | 7.78s | 970 | 128 | 1068 | 0.0051268 | stop |
| v0.3 | A7 | medium | — | — | 0 | 0 | 22.86s | 913 | 0 | 1523 | 0.0070050 | stop |

所有运行：`finish_reason=stop`，`retry_count=0`，`dropped_quote_not_found=0`，未出现 `output_truncated`。
`reasoning_content` 全程未进入工件、导出与业务日志（适配层只读 `content`）。

## 二、Prompt 迭代记录（共两轮，已达上限）

| 版本 | 改动 | 原因 | 指标变化 |
|---|---|---|---|
| v0.1 | 基线（4 条规则） | — | A1 low/medium 均把「访谈人推测 MES/预算」生成证据卡（auth=unknown），属于把推测写成事实 |
| v0.2 | A1_SYSTEM 增第 5 条：「标注为推测/假设/访谈人判断的句子不是客户事实，不得生成证据卡」 | 阻断推测入卡 | 推测卡消失；但规则被过度泛化：模型把「文件自述为脱敏/结构样本」理解为全员推测，导致冒烟样本 `desensitized_interview.txt` 返回 `{"cards": []}` → 运行失败 `input_invalid:no_evidence_extracted` |
| v0.3 | 第 5 条收窄：仅「被具体语句标注为推测/假设/可能」的句子排除，并明确「文件整体标注为脱敏样本/示例不构成排除理由」 | 修复 v0.2 的过度泛化 | 冒烟样本恢复 11 张卡、11 条逐字命中；校准样本推测卡仍不出现；A1 low 6 张 / medium 7 张 |

## 三、门禁验证（每次运行后均做导出）

| 版本 | A3 内部版 | A3 客户版 | A7 内部版 | A7 客户版 | 无证据手工工件 | 导出历史 |
|---|---|---|---|---|---|---|
| v0.1 | 200 | 409 `unauthorized_case, unauthorized_evidence` | 200 | 409 同上 | 409 `no_evidence` | 5 条 |
| v0.2 | 200 | 409 `unauthorized_case, unauthorized_evidence` | 200 | 409 `+ number_without_source` | 409 `no_evidence` | 5 条 |
| v0.3 | 200 | 409 `unauthorized_case, unauthorized_evidence` | 200 | 409 同上 | 409 `no_evidence` | 5 条 |

- `number_without_source`（客户版数字门禁）在 v0.2 实跑中被真实触发；v0.1/v0.3 模型主动留空效果数字，故未触发，该规则由 `tests/test_calibration_gates.py::test_number_without_source_blocks_client_export` 长期覆盖。
- v0.3 A7 案例卡 `effect_metric` 与四个数字字段全空，`risks` 明确写出「数字缺少基线来源，需补齐」「40% 说法不纳入本卡」，`authorization_status=internal_only`。

## 四、结论与建议

- **A1 若只求「不出错」，low 可用**：v0.2/v0.3 的 low 均不再收录推测，逐字命中率 1.0，成本约为 medium 的 1/3（0.0052 vs 0.0156 元/次），耗时约为 1/3。
- **但 low 的信息完整度略低**：v0.3 中 low 为 6 张卡、medium 为 7 张，差额正是「未提供系统截图/报表原件/第三方评估」这条缺口事实——A7 的风险段落直接依赖它。绝对成本差约 1 分钱/次。
- 建议（不自行改默认，等确认）：A1 默认档位由 `low` 调整为 `medium`；A3/A7 维持 `medium`。
- 是否切 `MiniMax-M4`：本次未做对比，无证据支持切换；建议先用 M3.1-Flash 跑真实脱敏项目量，累计 20 次以上再评估。

## 五、已知限制

- low 与 medium 的逐字命中率均为 1.0，命中率无法区分质量差异；区分度来自卡数与卡的内容（是否收录缺证据事实、是否收录推测），需人工抽样比对。
- `usage.cached_input_tokens` 由供应商返回，未返回时计 0（成本会略高估）。
- 用户要求「模型真实运行指标」中的 `reasoning_content` 一律未记录，仅记录是否存在（`reasoning_present` 布尔值，落库于 meta，不进工件）。
