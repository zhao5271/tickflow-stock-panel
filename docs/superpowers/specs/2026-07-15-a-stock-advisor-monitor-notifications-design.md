# A 股分析 Skill 监控通知设计

## 目标

让 `a-stock-advisor` 在用户明确要求后，将分析报告中的价格计划转换为 `tickflow-stock-panel` 监控规则，并复用面板已配置的飞书 Webhook 发送通知。

成功标准：

- 支持盘中即时触发和收盘确认触发。
- 一次请求可原子创建或更新多条规则。
- 相同股票、条件和触发方式重复执行时不产生重复规则。
- Skill 不读取、展示或接收飞书 Webhook 地址与签名密钥。
- 飞书未配置、面板不可用或规则非法时返回结构化错误，不留下部分规则。

## 非目标

- 不提交证券交易委托。
- 不由 Skill 自行托管定时任务或直接调用飞书 Webhook。
- 不在本次范围内实现短信、邮件等新通知渠道。
- 不自动为每次股票分析创建规则；必须由用户明确提出创建监控，并确认规则摘要。

## 用户流程

1. Skill 完成行情、关键位和持仓分析。
2. 用户明确提出“根据价格计划创建飞书监控”。
3. Skill 将自然语言转换为监控计划，展示标的、条件、触发方式、严重级别和冷却策略。
4. 用户确认后，Skill 调用 `a-stock monitor apply` 批量提交。
5. CLI 返回每条规则的 `created`、`updated` 或 `unchanged` 状态。
6. 面板监控引擎在条件命中时写入告警记录，并按规则的 `webhook_channels=["feishu"]` 异步推送。

未得到用户确认时，Skill 只能给出监控建议或执行只读的 `list`、`options`、`status`，不得创建、修改、启停或删除规则。

## 示例规则映射

对永鼎股份 `600105.SH` 的价格计划生成以下规则：

| 规则 | 条件 | 评估方式 | 触发策略 | 严重级别 |
| --- | --- | --- | --- | --- |
| 进入支撑区 | `close >= 46.58 AND close <= 47.56` | 盘中 | 由不满足变为满足 | info |
| 跌破第一支撑 | `close < 46.58` | 盘中 | 由不满足变为满足 | warn |
| 持有逻辑失效 | `close < 45.27` | 收盘 | 每交易日最多一次 | critical |
| 收复成本压力 | `close >= 49.07` | 盘中 | 由不满足变为满足 | info |
| 进入强修复区 | `close >= 50.58` | 盘中 | 由不满足变为满足 | info |
| 趋势修复确认 | `close >= 51.17 AND vol_ratio_5d >= 1.0` | 收盘 | 每交易日最多一次 | critical |

“在站稳 51.17 元前不建议补仓”不创建持续为真的负向规则，只创建“趋势修复确认”这一可行动的正向通知。

## 规则模型

在现有 `MonitorRule` 上增加：

```json
{
  "evaluation_mode": "intraday",
  "trigger_policy": "edge"
}
```

- `evaluation_mode`: `intraday | close`。缺省为 `intraday`，兼容现有规则。
- `trigger_policy`: `edge | daily`。缺省为 `edge`；Skill 生成的收盘规则使用 `daily`。
- `edge`: 条件从不满足变为满足时触发。首次评估只建立基线，不立即告警。
- `daily`: 在符合评估时段且条件满足时触发，同一规则、标的、交易日最多一次。

运行状态与规则定义分离，持久化在 `data/user_data/monitor_state.json`，按 `rule_id + symbol` 保存最近满足状态、最近评估交易日和最近触发交易日。进程重启后不得把持续满足的 `edge` 条件误判为新穿越。规则条件发生变化或规则被删除时，清除对应状态。

## 评估时机

### 盘中规则

继续由实时行情轮询后的 enriched 快照评估。这里的 `close` 表示最新成交价，通知文案明确标注“盘中价格”，避免被误解为正式收盘价。

### 收盘规则

由 15:30 盘后管道在当日最终日 K 和指标计算完成后评估。不得使用 15:00 前的盘中快照冒充收盘确认。若当日管道失败，不发送收盘确认通知，并记录可诊断警告；下次成功执行时只评估对应交易日数据。

## 后端 API

保留现有单条 CRUD，并增加：

- `GET /api/monitor-rules/notification-status`
  - 只返回 `feishu.configured`、`wecom.configured` 和监控引擎状态。
  - 不返回 Webhook URL 或签名密钥。
- `POST /api/monitor-rules/batch/validate`
  - 规范化并校验全部规则，返回预览和冲突，不写入。
- `POST /api/monitor-rules/batch`
  - 先校验全部规则和通知渠道，再原子写入。
  - 任一规则失败时不修改任何规则。
  - 全部写入后只同步一次监控引擎。

当规则包含 `feishu` 而飞书未配置时，批量接口返回 `CHANNEL_NOT_CONFIGURED`。已有规则不因配置暂时缺失而被删除或禁用。

## CLI 契约

新增命令组：

```bash
a-stock monitor status --json
a-stock monitor options --json
a-stock monitor list [--symbol 600105] --json
a-stock monitor validate --input monitor-plan.json --json
a-stock monitor apply --input monitor-plan.json --json
a-stock monitor enable <rule-id> --json
a-stock monitor disable <rule-id> --json
a-stock monitor delete <rule-id> --json
```

`validate` 和 `apply` 只通过 Docker 面板工作；面板不可用时返回 `PANEL_REQUIRED`，不提供直接写规则文件的降级路径。`apply` 的输入包含 `rules` 数组和一次性确认元数据，不包含飞书凭据。

规则 ID 使用确定性格式并限制在现有 40 字符约束内，例如：

```text
adv_600105_below_4527_close
adv_600105_above_5117_close
```

相同 ID 的再次提交执行 upsert，并返回 `updated` 或 `unchanged`，不产生副本。

## Skill 变更

在 `a-stock-advisor` 中加入监控路由：

1. 仅在用户提出监控、提醒或飞书通知时加载监控参考文档。
2. 从已核验的价格计划提取标的、条件、盘中/收盘语义和严重级别。
3. 对“站稳”“有效跌破”“放量”等模糊词显式转换：
   - “触及/进入”默认为盘中。
   - “收盘/有效/站稳”默认为收盘。
   - “放量”默认使用 `vol_ratio_5d >= 1.0`，并在确认摘要中展示。
4. 先调用 `monitor status` 和 `monitor validate`，向用户展示最终规则摘要。
5. 仅在用户确认后调用 `monitor apply`。
6. 报告创建、更新、未变更和失败数量，不宣称通知已送达；只有规则实际触发且 Webhook 返回成功才算送达。

详细 JSON 模式和示例放入 `references/monitoring.md`，保持 `SKILL.md` 简洁。

## 错误处理与安全

- `AUTH_REQUIRED`: 提示用户运行 `a-stock panel login`，不索取密码。
- `CHANNEL_NOT_CONFIGURED`: 提示用户在面板“设置 -> 实时监控 -> 飞书”中配置机器人。
- `PANEL_REQUIRED`: 不创建规则，不直接修改 `data/user_data/monitor_rules`。
- `INVALID_RULE`: 返回具体规则 ID、字段和校验原因。
- `BATCH_CONFLICT`: 不写入任何规则，返回冲突列表。
- 飞书投递失败不阻断告警落盘和 SSE；沿用现有异步重试与日志策略。
- CLI、Skill 输出和日志不得包含 Webhook URL、签名密钥或请求签名。

## 兼容与迁移

- 旧规则缺少新字段时按 `evaluation_mode=intraday` 读取，并保留原 cooldown 触发行为；通过 API 新建或再次编辑后写入 `trigger_policy=edge`。这样避免升级后现有规则突然改变通知语义。
- 不批量改写旧规则文件；规则下次被编辑时再写入默认字段。
- 保留 `webhook_enabled` 的现有兼容逻辑，Skill 只写 `webhook_channels`。
- 前端继续使用现有单条 CRUD；后续可选择接入批量接口，不作为本次交付前提。

## 测试

- 规则模型：新字段默认值、非法枚举、旧规则兼容。
- 盘中评估：首次只建基线、假到真触发、持续为真不重复、真到假后可再次触发。
- 收盘评估：仅最终日 K、同交易日最多一次、管道失败不误报、跨交易日可再次提醒。
- 状态持久化：重启不重复触发，规则更新和删除清理状态。
- 批量 API：全成功、单条失败全回滚、upsert 幂等、引擎只同步一次。
- 通知安全：飞书未配置拒绝创建，响应和日志不泄露凭据。
- CLI：JSON 输入输出、面板不可用、认证失败、列表过滤和 CRUD。
- Skill 前向验证：价格区间、突破、跌破、收盘确认、放量组合和重复创建请求。

## 验收场景

用户完成永鼎股份分析后提出“根据这个给我创建多个飞书监控”，Skill 展示六条规则。用户确认后，批量操作一次成功；再次提交相同计划时六条均为 `unchanged`。盘中首次进入 46.58 至 47.56 元区间只通知一次；收盘低于 45.27 元时发送重要通知；收盘高于 51.17 元且量比不低于 1.0 时发送趋势修复确认。整个过程不向 Skill 暴露飞书凭据。
