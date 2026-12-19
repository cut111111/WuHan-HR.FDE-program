# 第十阶段：真实样本接入可执行清单

> 用法：按 §1 五项逐项打勾 → 勾满「脱敏自检」才允许登记授权 → 按 §2 顺序首跑 → 用 §3 表格留痕。
> 界面与接口同源：清单页字段 = `intake_items`（`status` / `desensitized` / `authorization_scope` / `confirmed_by`）。
> 合成/结构样本不得冒充真实案例；本清单只覆盖真实资料接入。

## 0. 硬门禁（先记住，不满足就传不上去）

| 门禁 | 触发条件 | 结果 |
|---|---|---|
| 未脱敏 | `desensitized=false` 就上传 | 422「未脱敏资料禁止上传：请先完成脱敏确认并登记确认人」 |
| 未授权 | `authorization_scope=none` 就上传 | 422「未授权资料禁止上传：请先登记授权范围与确认人」 |
| 未登记 | 上传带 `intake_item_key` 但清单项不存在 | 422「未登记该接入清单项，请先在企业详情登记脱敏与授权」 |
| 无确认人 | `status=provided` 或任意非 `none` 授权但 `confirmed_by` 为空 | 422「需填写确认人」 |
| 未脱敏却授权 | `authorization_scope!=none` 且 `desensitized=false` | 422「未脱敏资料不得授权使用」 |
| 自动触达 | 任何环节尝试自动发消息 | `auto_outreach_blocked`（block），A8 只出人工跟进建议 |

授权范围取值只有三种：`none`（不可上传）/ `internal`（仅内部，客户版导出需二次授权）/ `client`（可进客户版，逐张确认）。

---

## 1. 五项资料逐项清单

### 1.1 `delivery_project` 交付项目脱敏资料

- [ ] 资料已收集，格式为 txt / md / csv / PDF（PDF 需有文本层，扫描件会报 `needs_ocr`）
- [ ] 客户名替换为代号（如「客户A」「某制造集团」）
- [ ] 人名替换为角色（如「HR 主管」「财务经理」）
- [ ] 金额按比例缩放后注明「已缩放」，量级关系保留
- [ ] 地点降到城市级，无门牌/园区名
- [ ] 删除合同号、工号、联系方式、邮箱、微信号
- [ ] 全文搜索确认无残留真实主体名（Ctrl+F 客户原名、人名）
- [ ] 授权范围：`internal`（如需进客户版，另做二次脱敏后改 `client`）
- [ ] 确认人：项目负责人 ______（姓名 + 日期）

### 1.2 `product_manual` 产品手册与能力边界

- [ ] 已收集（手册/能力清单/禁用语清单）
- [ ] 删除未公开路线图、内部代号、未发布功能
- [ ] 保留能力边界原文与禁用表述原文（这两类**不许改写**，否则 A6 会说错话）
- [ ] 版本号与日期写明，避免用旧版做对外表述
- [ ] 授权范围：`client`
- [ ] 确认人：产品负责人 ______（姓名 + 日期）

### 1.3 `case_cards` 合格案例卡

- [ ] 已收集，逐张填写
- [ ] 每张卡的效果数字四项齐全：`baseline_value` / `baseline_source` / `after_value` / `number_source`
- [ ] 缺任一项 → 该卡**不写数字**（只写定性结论）
- [ ] 样本类案例标 `synthetic` 或 `structural`，确认不会进「可引用案例」
- [ ] 授权状态逐张写清（`client_approved` 才可进客户版）
- [ ] 授权范围：`client`（逐张确认）
- [ ] 确认人：交付负责人 ______（姓名 + 日期 + 确认张数）

### 1.4 `event_data` 活动报名与转化数据

- [ ] 已收集（CSV 优先）
- [ ] 手机号/邮箱/微信/身份证全部删除或哈希，且哈希不可逆推
- [ ] 只保留聚合字段：渠道、日期、报名数、到场数、成单数
- [ ] 抽 3 行确认无法回溯到具体个人
- [ ] 授权范围：`internal`
- [ ] 确认人：市场负责人 ______（姓名 + 日期）

### 1.5 `pricing_roles` 价格档位与内部角色名

- [ ] 已收集（价格档位表 / 角色分工）
- [ ] 内部角色名替换为职能名（如「解决方案顾问」），不留花名/工号
- [ ] 折扣底线保留区间并标注「非对外口径」
- [ ] 删除内部审批链人名与审批阈值细节
- [ ] 授权范围：`internal`（对外报价口径需另行确认）
- [ ] 确认人：商务负责人 ______（姓名 + 日期）

---

## 2. 上传与首跑顺序（每步人工确认后才进下一步）

### 2.0 登记清单项（上传前必做）

```powershell
# 以 delivery_project 为例；authorization_scope 取 internal/client
$body = '{"status":"provided","desensitized":true,"authorization_scope":"internal","confirmed_by":"项目负责人-张三-2026-12-20","note":"已按清单脱敏"}'
Invoke-RestMethod -Method Put -Uri "http://127.0.0.1:8000/enterprises/<ent_id>/intake-items/delivery_project" `
  -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body)) `
  -Headers @{ Authorization = "Bearer <token>" }
```

### 2.1 顺序表

| 步 | 资料 | 首跑单元 | 人工确认要点 | 通过后再进 |
|---|---|---|---|---|
| 1 | `delivery_project` | A1 证据卡 | quote 是否逐字、页码定位是否正确、有无把推测当事实 | 步 2 |
| 2 | `product_manual` | 能力台账 + A6 能力边界段 | 能力/禁用语与原文一致，无夸大 | 步 3 |
| 3 | `case_cards`（先 1 张） | A7 案例卡 | 数字四项齐全、授权状态正确、样本卡未进可引用 | 其余卡→步 4 |
| 4 | `event_data` | A8 线索 | 只有人工跟进建议，无自动触达 | 步 5 |
| 5 | `pricing_roles` | A6 商务口径段 | 无未授权价格承诺、折扣标注非对外 | 完整链路 |

单单元结果人工确认通过后，才允许跑一次完整 A1→A8；完整链路跑完按 §3 记基线，且 `run_kind=chain` 才计入合格链路（冒烟/守卫/重试不计）。

### 2.2 上传

```powershell
# multipart 上传，必须带 intake_item_key 才会走门禁
curl.exe -X POST "http://127.0.0.1:8000/files" -H "Authorization: Bearer <token>" `
  -F "enterprise_id=<ent_id>" -F "intake_item_key=delivery_project" -F "upload=@.\客户A-交付纪要-脱敏.txt"
```

上传后确认 `parse_status`：`text` / `pdf` 可直接跑；`needs_ocr` 表示扫描件无文本层，须先 OCR 或换文本版，**不要硬跑**。

---

## 3. 人工基线记录表（每条真实样本链一份，复制使用）

| 字段 | 填写内容 |
|---|---|
| chain_id | `real-<样本代号>-<YYYYMMDD>` |
| 样本代号 | 例：客户A-制造业-20261220 |
| 是否真实样本 | 是（合成样本不得填此项，须标 `synthetic_desensitized`） |
| 授权范围（逐项） | delivery_project=____ / product_manual=____ / case_cards=____ / event_data=____ / pricing_roles=____ |
| 确认人 | 每项姓名 + 日期 |
| 单元 | A1 / A2 / A3 / A4 / A5 / A6 / A7 / A8 |
| 耗时 / tokens / 估算成本 | 取 run 记录；成本标「估算」 |
| dropped / pending | 数量 + 具体条目（哪条被丢、为什么） |
| 门禁触发 | reason code + severity（block / client_only） |
| 人工抽样结论 | **人写的**：看了哪几条、结论是什么、是否可引用 |
| 能否进评测台账 | `run_kind=chain` 且人工抽样通过 → 计入；否则不计 |

### 3.1 三条合格链路达成条件（提醒）

- 3 条**不同脱敏样本**的完整 A1→A8 链路 + 人工抽样结论；
- 冒烟 / 守卫 / 重试 / 测试运行一律不计；
- 已达 3/3 后才做模型 A/B，A/B 不自动切换默认模型。

---

## 4. 当前状态

- 清单接口与上传门禁已就绪并有测试覆盖；本文件为可执行清单，**真实五项资料仍未提供**，未上传任何真实资料；
- 未用合成样本冒充真实试点；合成样本文件均标 `synthetic_desensitized`；
- 下一步等资料到位后从 §1.1 开始勾选。
