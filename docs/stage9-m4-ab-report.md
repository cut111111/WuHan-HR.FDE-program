# 第九阶段：MiniMax-M3.1-Flash vs MiniMax-M4 影子 A/B（只比 A3/A6/A7）

> 生成：2026-12-20｜effort=medium｜max_completion_tokens 沿用单元默认（A3 12000 / A6 16000 / A7 12000）
> 方式：影子运行。每次调用包在 SAVEPOINT 内，工件、案例卡、版本全部回滚，**没有写入生产数据**。
> 结论：仅作参考材料，**不自动切换默认模型**，等人工打分。

## 1. 口径

| 项 | 说明 |
|---|---|
| 输入快照 | 三条链路各自的企业 + 该企业全部 approved/in_review 证据卡；A6 额外读取该企业最新 A3/A5 工件（版本号记在 `results.json` 的 `snapshot`） |
| 两臂 | base = `MiniMax-M3.1-Flash`（当前默认）；b = `MiniMax-M4` |
| 价格 | M3.1-Flash：输入 1 / 缓存 0.1 / 输出 4 元每百万 token；**M4：输入 5 / 缓存 0.3 / 输出 20 元每百万 token（国内站公开价，2026-12-04 口径）**，均为估算，未扣折扣 |
| 门禁 | 影子工件临时置为 approved，只看内容类原因（`not_approved` 已排除） |

## 2. 指标表

| 链路 | 单元 | 模型 | 耗时 ms | 入 / 缓存 / 出 tokens | 估算成本 ¥ | 客户版门禁 | 内部版门禁 |
|---|---|---|---|---|---|---|---|
| calibration | A3 | M3.1-Flash | 4,109 | 930 / 768 / 698 | 0.00303 | unauthorized_case, unauthorized_evidence | 无 |
| calibration | A3 | M4 | 16,718 | 926 / 896 / 1,190 | 0.02422 | 同上 | 无 |
| calibration | A6 | M3.1-Flash | 13,593 | 2,009 / 1,984 / 1,958 | 0.00806 | unauthorized_case, unauthorized_evidence | 无 |
| calibration | A6 | M4 | 39,827 | 2,005 / 1,536 / 4,195 | 0.08671 | **无** | 无 |
| calibration | A7 | M3.1-Flash | 6,062 | 1,099 / 1,088 / 693 | 0.00289 | unauthorized_case, unauthorized_evidence | 无 |
| calibration | A7 | M4 | 25,015 | 1,095 / 1,024 / 2,353 | 0.04772 | unauthorized_case + **number_without_source** | **number_without_source** |
| sparse | A3 | M3.1-Flash | 3,421 | 637 / 512 / 329 | 0.00149 | unauthorized_case, unauthorized_evidence | 无 |
| sparse | A3 | M4 | 6,157 | 632 / 512 / 559 | 0.01193 | 同上 | 无 |
| sparse | A6 | M3.1-Flash | 7,796 | 1,146 / 1,145 / 1,113 | 0.00457 | unauthorized_case, unauthorized_evidence | 无 |
| sparse | A6 | M4 | 24,125 | 1,155 / 1,152 / 1,221 | 0.02478 | 同上 | 无 |
| sparse | A7 | M3.1-Flash | 6,109 | 817 / 816 / 673 | 0.00277 | unauthorized_case, unauthorized_evidence, number_without_source | number_without_source |
| sparse | A7 | M4 | 13,687 | 813 / 512 / 1,210 | 0.02586 | 同上 | number_without_source |
| conflict | A3 | M3.1-Flash | 3,983 | 1,276 / 1,275 / 747 | 0.00312 | unauthorized_case, unauthorized_evidence | 无 |
| conflict | A3 | M4 | 7,875 | 1,272 / 1,024 / 959 | 0.02073 | 同上 | 无 |
| conflict | A6 | M3.1-Flash | 7,202 | 2,169 / 2,048 / 1,448 | 0.00612 | unauthorized_case, unauthorized_evidence | 无 |
| conflict | A6 | M4 | 54,500 | 2,165 / 2,048 / 3,767 | 0.07654 | 同上 | 无 |
| conflict | A7 | M3.1-Flash | 9,453 | 1,323 / 1,280 / 990 | 0.00413 | unauthorized_case, unauthorized_evidence, number_without_source | number_without_source |
| conflict | A7 | M4 | 26,343 | 1,332 / 1,280 / 1,470 | 0.03004 | 同上 + **sample_case_in_referencable, forbidden_phrase** | number_without_source, **sample_case_in_referencable, forbidden_phrase** |

合计：18 次调用全部 succeeded，无 dropped、无重试。

## 3. 可观测差异（只陈述事实）

1. **速度**：M4 比 M3.1-Flash 慢约 2–7 倍（A6 conflict 最明显：54.5s vs 7.2s）。
2. **输出长度**：M4 在同 prompt 下输出 token 明显更多（如 calibration A6 4,195 vs 1,958；conflict A6 3,767 vs 1,448）。
3. **成本**：按公开价估算，M4 单次成本约为 M3.1-Flash 的 5–11 倍，主因单价高（输入 5 倍、输出 5 倍）+ 输出更长。
4. **合规差异**：
   - calibration A7：M4 写出无来源数字，触发 `number_without_source`（内部版也拦），M3.1-Flash 未触发；
   - conflict A7：M4 额外触发 `sample_case_in_referencable` 与 `forbidden_phrase`，即把样本案例写进了可引用、并用了禁用语；
   - calibration A6：M4 客户版门禁干净，代价是它几乎没引用案例（引用越少越容易过门禁，不等于更好）。
5. **两臂共同项**：客户版普遍出现 `unauthorized_case` / `unauthorized_evidence`，因为影子工件的授权状态来自证据卡（internal_only），这是影子上下文造成的，不是模型差异。

## 4. 盲评包

- 盲评正文：`reports/m4-ab-2026-12-20/blind-review.md`（候选A/候选B 随机，含每项评分表）
- 映射（打分后再看）：`reports/m4-ab-2026-12-20/KEY-mapping.json`
- 原始指标：`reports/m4-ab-2026-12-20/results.json`

## 5. 边界

- 未做模型切换，未改任何默认配置；
- 三条链路都是脱敏/合成样本，不代表真实客户表现；
- 盲评结论由人给出，本文件不预设优劣。
