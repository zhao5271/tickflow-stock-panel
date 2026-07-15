# A 股分析 Skill 与 CLI 设计

## 1. 背景与目标

在现有 `tickflow-stock-panel` 的 FastAPI、行情、财务、策略和回测能力之上，增加一个机器可调用的 CLI，并创建全局 Codex Skill `a-stock-advisor`。Skill 面向 A 股波段交易和持仓风控，能够结合持仓截图、TickFlow Pro、AKShare 和官方公告数据，输出可追溯的事实、推断、风险与条件式行动建议。

本功能只在用户本机运行，通过网络读取行情和公开数据，但不提供远程部署或公网服务。本功能只提供分析辅助，不登录券商、不提交委托、不承诺收益。

## 2. 成功标准

- 在任意 Codex 项目中都能触发全局 `a-stock-advisor` Skill。
- 在任意工作目录都能通过全局 `tickflow-stock` 命令检查、启动和连接当前项目后端；后端启用访问密码时能使用持久化 CLI 会话。
- Skill 能将持仓截图整理为结构化持仓数据，并识别股票、数量、可卖数量、成本、现价、现金和总资产。
- CLI 能以稳定 JSON 返回行情、K 线、财务、事件、关键价位、策略、回测和持仓风险结果。
- TickFlow Pro 正常时作为行情和主要财务数据的首选来源；缺失或失败时按明确规则使用 AKShare 补充或降级。
- 所有分析都标明数据来源、市场时间、抓取时间、陈旧状态和警告。
- 输出买入、观察、持有、减仓的触发条件与失效条件，不输出确定性收益承诺。
- 能用中钨高新、三维通信、生益科技等真实问题完成端到端试用。

## 3. 范围

### 3.1 首期包含

- A 股个股行情、五档、日 K、分钟 K 和复权信息。
- 利润表、资产负债表、现金流量表、核心财务指标和股本信息。
- 业绩预告、分红、停复牌、监管和公司公告等事件数据。
- 现有项目的关键价位、内置策略、选股、回测、市场概览和行业轮动能力。
- 持仓截图解析后的风险计算，包括 A 股 T+1、单股仓位和集中度。
- 单次命令、JSON 输出、默认 REPL、认证、后端启停、健康检查和数据能力诊断。

### 3.2 首期不包含

- 券商账户登录、自动同步账户、自动下单或撤单。
- 由 CLI 直接完成 OCR；截图识别由 Skill 和 Codex 图像能力完成。
- 基于新闻情绪的自动交易信号。
- 用单一综合分数替代证据和风险条件。
- 对港股、美股或期货提供完整交易建议。
- 公网部署、远程访问、TLS 证书、多用户权限隔离或企业级密钥管理。

### 3.3 实施优先级

首期按“数据正确性与核心功能 > 本地使用便利性 > 最低安全基线”的顺序实施。安全措施不得引入与本地单用户场景不相称的依赖或阻塞行情、财务、事件、持仓和分析能力。除无法完成现有面板登录外，权限加固、文件模式设置或安全检查失败只产生警告，不作为核心命令失败条件。

## 4. 总体架构

```text
用户问题或持仓截图
        |
        v
全局 a-stock-advisor Skill
  - 识别意图和截图
  - 编排数据查询
  - 区分事实、推断和风险
  - 生成条件式分析报告
        |
        v
tickflow-stock CLI（稳定 JSON 契约）
        |
        v
现有 FastAPI 与项目计算能力
  - TickFlow Pro 客户端和能力探测
  - 可选 AKShare 内置插件
  - 策略、关键价位、回测、轮动
        |
        +--> TickFlow Pro
        +--> AKShare
        +--> 交易所/巨潮资讯等官方来源
```

各层职责保持单一：数据源提供事实，FastAPI 负责适配和计算，CLI 负责稳定的机器接口，Skill 负责分析编排与自然语言报告。CLI 不直接输出“必须买入”或“必然上涨”。

## 5. 数据源策略

### 5.1 优先级

1. TickFlow Pro：实时行情、五档、分钟及日 K、除权因子和主要财务指标。
2. AKShare：以可选内置 Python 插件提供财报明细、业绩预告、公司公告索引、行业、资金流、龙虎榜和估值数据；同时作为 TickFlow 缺失数据的降级来源。
3. 交易所、巨潮资讯等官方来源：公告、停复牌、监管信息和财报原文的最终核验来源。
4. 项目本地计算：技术指标、关键价位、策略筛选、回测和持仓风控。

盘中价格、五档和交易状态不得只依赖 AKShare。AKShare 接口可能因上游页面变化而失效，所有降级都必须产生警告。

AKShare 不加入后端基础依赖，而是新增 `backend/app/plugins/akshare/` 可选内置插件，复用现有 Python 插件的 `plugin.yaml`、`requirements.txt`、安装和状态检测机制。首期插件只暴露以下稳定数据集：

- `financial_metrics`
- `income`
- `balance_sheet`
- `cash_flow`
- `performance_forecast`
- `announcements`
- `dragon_tiger`
- `capital_flow`
- `valuation`

插件未安装或某个上游接口失效时，只影响对应数据集；`--source auto` 返回 `SOURCE_UNAVAILABLE` 警告并继续使用其他可用来源。不得因为安装了 AKShare 就覆盖 TickFlow 的实时行情结果。

### 5.2 冲突处理

不同来源的数据不静默覆盖。返回值保留主值、来源、报告期、替代值和冲突标记。比较前统一币种、单位和报告期；报告期或币种不同直接标记冲突。归一化后的金额相对差异不超过 `0.05%`、比率差异不超过 `1` 个基点时视为展示或四舍五入差异；其他字段默认要求完全一致。超过容差时标记冲突，由 Skill 在报告中披露。

```json
{
  "metric": "net_profit",
  "value": 1268000000,
  "period": "2026Q1",
  "source": "tickflow",
  "alternatives": [
    {"value": 1267900000, "source": "akshare"}
  ],
  "conflict": false
}
```

### 5.3 凭证与缓存

- TickFlow Token 沿用现有项目配置，不写入 Skill、命令参数、报告或日志。
- CLI 只连接本地 FastAPI，不复制鉴权实现。
- 缓存沿用后端现有机制；响应必须披露实际数据时间，不能用抓取时间冒充市场时间。
- 新同步的行情、财务和事件记录必须持久化 `source`、`source_as_of`、`fetched_at` 和适用的 `report_period`，确保从本地 Parquet 读取后仍能生成字段级来源。旧数据缺少来源列时返回 `LEGACY_PROVENANCE_UNKNOWN` 警告，不猜测来源。

### 5.4 面板认证

工具仅在本机使用，不额外设计远程认证协议。若现有面板未设置访问密码，CLI 直接访问本地 API；若面板已经设置密码，则复用现有登录接口。CLI 提供 `auth status`、`auth login` 和 `auth logout`：

- `auth login` 从 TTY 隐藏式读取密码，不要求用户把密码发给 Codex。
- 登录成功后将后端返回的 Session Cookie 保存在 `platformdirs` 用户配置目录；Unix 系统尽力设置为 `0600`，设置失败只返回警告、不阻断功能。不引入系统钥匙串、加密数据库或额外密钥管理。
- 后续 HTTP 请求自动携带 Cookie；收到 `401` 时返回 `AUTH_REQUIRED`，不得自动反复尝试密码。
- Skill 遇到 `AUTH_REQUIRED` 时只提示用户在自己的终端执行一次 `tickflow-stock auth login`，不要求用户把密码发给 Codex。
- `auth logout` 调用后端注销接口并删除本地会话文件。

## 6. CLI 设计

### 6.1 形态与安装

CLI 源码、测试和文档保留在仓库的 `agent-harness/` 中，使用 Click 构建，包装真实 FastAPI 后端，不重复实现业务算法。安装后提供主要命令 `tickflow-stock`，并保留 CLI-Anything 兼容入口 `cli-anything-tickflow-stock-panel`。无子命令时进入 REPL，所有子命令支持 `--json`；Skill 始终使用 JSON 模式。

CLI-Anything 目录遵循以下结构：

```text
agent-harness/
├── TICKFLOW_STOCK_PANEL.md
├── TEST.md
├── setup.py
└── cli_anything/tickflow_stock_panel/
    ├── README.md
    ├── __init__.py
    ├── __main__.py
    ├── tickflow_stock_panel_cli.py
    ├── core/
    ├── utils/
    └── tests/
        ├── test_core.py
        └── test_full_e2e.py
```

CLI 代码不写死仓库绝对路径。安装器通过 `tickflow-stock configure --project-root <path>` 将当前仓库路径写入用户配置，后端地址默认是与项目 `dev.sh` 一致的 `http://127.0.0.1:3018`。允许通过配置或 `TICKFLOW_STOCK_BASE_URL` 调整本地端口，但主机必须是 `127.0.0.1`、`localhost` 或 `::1`；不支持远程 URL。

`server start` 在 `<project_root>/backend` 中执行 `uv run uvicorn app.main:app --host 127.0.0.1 --port <配置端口>`，保存 PID、启动命令和日志位置，并等待 `/health` 就绪；已经运行时保持幂等。缺少 `uv`、项目目录或依赖时返回明确诊断。`server stop` 只停止由 CLI 启动且 PID 与启动命令校验匹配的进程，不终止用户手动启动的服务。Skill 首次发现连接失败时可调用一次 `server start`，启动失败后返回诊断，不循环重启。

### 6.2 命令分组

```bash
# 数据
tickflow-stock quote 002115 --json
tickflow-stock kline 002115 --period daily --limit 250 --json
tickflow-stock financials 002115 --source auto --json
tickflow-stock events 002115 --days 30 --json
tickflow-stock depth 002115 --json

# 分析
tickflow-stock analyze 002115 --json
tickflow-stock levels 002115 --json
tickflow-stock screen --strategy pullback_to_support --json
tickflow-stock backtest 002115 --strategy trend_breakout --start 2025-01-01 --json

# 持仓
tickflow-stock portfolio analyze --input portfolio.json --json
tickflow-stock portfolio risk --input portfolio.json --json

# 诊断
tickflow-stock data-check 002115 --json
tickflow-stock capabilities --json
tickflow-stock health --json

# 面板认证与后端生命周期
tickflow-stock auth status --json
tickflow-stock auth login
tickflow-stock auth logout --json
tickflow-stock server status --json
tickflow-stock server start --json
tickflow-stock server stop --json
```

首期命令优先映射已有、可验证的后端能力。为支持当前没有公开 REST 入口的能力，后端明确增加三个只读窄接口：

- `GET /api/market/quote?symbol=002115.SZ`：调用现有 TickFlow 行情能力并返回单只股票行情。
- `GET /api/market/depth?symbol=002115.SZ`：受 `DEPTH5` 能力门控，返回单只股票五档；无权限时不得用日 K 模拟。
- `GET /api/events?symbol=002115.SZ&types=announcement,forecast&start=2026-06-01&end=2026-07-15&source=auto`：读取 AKShare 事件索引，并保留公告原始链接供 Skill 使用官方来源核验。

`financials` 继续复用现有 `/api/financials/*`，但补充来源字段和 AKShare 插件降级。CLI 不创建第二套行情、财务或回测算法。

### 6.3 统一响应契约

```json
{
  "schema_version": "1.0",
  "ok": true,
  "command": "analyze",
  "symbol": "002115.SZ",
  "data": {},
  "meta": {
    "sources": [
      {"name": "tickflow", "role": "primary", "as_of": "2026-07-15T15:00:00+08:00"},
      {"name": "akshare", "role": "supplement", "as_of": "2026-07-15"}
    ],
    "market_time": "2026-07-15T15:00:00+08:00",
    "fetched_at": "2026-07-15T15:03:12+08:00",
    "adjustment": "qfq",
    "stale": false,
    "warnings": [],
    "provenance": {
      "/data/last_price": {"source": "tickflow", "as_of": "2026-07-15T15:00:00+08:00"}
    }
  },
  "error": null
}
```

契约要求：

- 股票代码规范为 `000001.SZ`、`600000.SH` 等市场代码。
- `schema_version` 首期固定为 `1.0`；破坏性字段变化必须升级主版本。
- 金额、价格、比率和数量使用 JSON 数值，不混入中文单位。
- 财务字段必须带报告期；缺失值使用 `null`，不得当作零。
- `market_time` 只适用于市场数据；财务或配置命令允许为 `null`，并通过报告期或 `as_of` 表达数据日期。
- `meta.sources` 只列出实际参与当前响应的数据源；混合数据用 JSON Pointer 形式的 `meta.provenance` 标明字段来源。
- `warnings` 元素固定为 `{code, message, source, retryable}`，用于表达降级、陈旧、冲突和部分缺失。
- `error` 在失败时固定为 `{code, message, retryable, details}`，成功时为 `null`。
- 业务失败仍输出合法 JSON，并使用稳定退出码：`0` 成功、`2` 参数错误、`3` 需要认证、`4` 后端不可达、`5` 上游失败、`6` 数据不可用或关键字段冲突。非关键字段冲突保留 `ok: true` 和警告；只有无法形成可靠结果的未解决冲突才使用退出码 `6`。

### 6.4 持仓输入

```json
{
  "cash": 50000,
  "total_assets": 180000,
  "position_as_of": "2026-07-15T15:00:00+08:00",
  "positions": [
    {
      "symbol": "002115.SZ",
      "quantity": 3000,
      "available_quantity": 0,
      "purchase_trade_date": "2026-07-15",
      "today_buy_quantity": 3000,
      "frozen_quantity": 0,
      "suspension_status": "trading",
      "cost_price": 18.42,
      "screenshot_market_price": 17.96
    }
  ]
}
```

截图中的现价保留为 `screenshot_market_price`，分析时优先查询带时间戳的新行情，避免把截图旧价格当成实时价格。`available_quantity` 与总持仓分开保存，但不能单独用于确定不可卖原因。判断顺序如下：

1. 先核验停牌、股份冻结和券商明确的可用数量。
2. 使用交易所交易日历判断 `purchase_trade_date` 是否为当前交易日；只有当日买入数量因结算不可卖时才能归因为 T+1。
3. 上一交易日买入的普通 A 股在下一交易日通常应可卖；若仍不可卖，必须继续检查停牌、冻结、委托占用、特殊证券规则或券商状态，不得只解释为 T+1。
4. 缺少成交日期、冻结数量或交易状态时，结论标记为“原因未确认”，只列可能原因和核验步骤。

截图中无法可靠识别的字段使用 `null`，Skill 必须提示用户确认，不能猜测。

## 7. 全局 Skill 设计

### 7.1 安装与源码

- 全局安装目录：`~/.codex/skills/a-stock-advisor`。
- 可版本化源码固定保留在当前仓库的 `skills/a-stock-advisor/`，通过 `skill-creator/scripts/init_skill.py` 初始化。
- 项目提供幂等安装脚本 `scripts/install_a_stock_advisor.sh`：以原子替换方式同步 Skill 到全局目录，使用 `uv tool install --editable ./agent-harness --force` 安装 CLI，并执行 `tickflow-stock configure --project-root <当前仓库>`。
- Skill 通过 PATH 调用 `tickflow-stock`，不依赖当前工作目录。
- Skill 目录包含 `SKILL.md`、`agents/openai.yaml` 和必要的 `references/`，不复制 TickFlow Token、面板密码或 Session Cookie。
- 仓库内源码是唯一事实来源；升级后重新运行安装脚本，不直接编辑全局副本。

### 7.2 触发场景

Skill 应覆盖以下请求：

- “分析三维通信是否值得继续持有。”
- “生益科技现在是否适合买入？”
- “为什么我昨天下午买的中钨高新卖不了？”
- “根据这张持仓截图分析仓位风险。”
- “今天 A 股金属板块为什么下跌？”

### 7.3 工作流

1. 明确股票代码、分析时点和用户问题类型。
2. 若有截图，提取字段并标记不确定项；涉及关键数值时要求用户确认。
3. 调用 `health`；后端未运行时最多尝试一次 `server start`，需要认证时提示用户在自己的终端完成 `auth login`。
4. 调用必要的数据命令，避免无目的地抓取全部数据。
5. 对重要公告或冲突数据使用官方来源核验。
6. 区分事实、计算结果、推断和未知项。
7. 根据持仓与市场环境形成条件式结论、失效条件和风险提示。
8. 在报告中列出数据时间和来源。

## 8. 分析与报告规则

不使用单一综合分数作为最终依据。报告采用证据矩阵，固定包含：

- 数据时间与来源。
- 市场状态：指数趋势、行业相对强弱和成交环境。
- 个股证据：趋势、量价、关键价位、财务变化、估值和公告事件。
- 持仓风险：仓位占比、浮盈亏、可卖数量、T+1 和集中度。
- 证据等级：强、一般、弱或数据不足。
- 条件式结论：观察、等待买入、继续持有或考虑减仓。
- 触发条件与失效条件。
- 数据冲突、缺失和模型局限。

示例：

```text
结论：观察，不追涨

支持证据：
- 日线仍在中期趋势上方
- 所属行业相对强度改善
- 最近一期经营现金流同比增长

主要风险：
- 当前距离支撑位较远
- 短期成交量放大但价格未突破
- 单只股票已占总资产 28%

计划条件：
- 放量突破 18.60 且行业强度维持，可重新评估小仓位介入
- 回落至 17.20 附近缩量企稳，可重新评估
- 收盘跌破 16.80，当前趋势判断失效
```

价格条件必须来自当次数据计算并附市场时间，示例数字不得固化进 Skill。

## 9. 错误处理

- 后端未启动：返回连接错误和启动指引，不静默绕过项目直接访问未知接口。
- TickFlow 限流或无能力：返回稳定警告代码；允许的命令按规则尝试 AKShare。
- AKShare 上游变化：返回数据源不可用，不把空表当作成功。
- 非交易时段：行情标记最后市场时间，不描述为实时成交。
- 停牌：明确停牌状态，避免生成普通量价判断。
- 股票代码歧义或无效：拒绝继续分析并要求有效代码。
- 财报缺失或报告期不一致：保留 `null` 和冲突信息，降低证据等级。
- 截图识别不确定：列出待确认字段，不基于猜测计算仓位和盈亏。

## 10. 测试与验收

### 10.1 单元测试

- 股票代码规范化和非法代码。
- 统一 JSON 契约及错误退出码。
- 财务报告期、数值单位、缺失值和冲突判定。
- 持仓市值、仓位、浮盈亏、集中度和 T+1 风险。
- 数据源优先级、降级和警告传播。
- 无密码本地访问、可选 Session Cookie、401 映射和退出码。
- 交易日、当日买入、停牌、冻结和未知原因的判定优先级。

本地文件权限等安全加固测试不得成为核心行情、财务、持仓和分析测试的前置条件；相关平台不支持时允许带警告通过。

### 10.2 稳定集成与端到端测试

- 使用 FastAPI 测试实例和模拟上游测试行情、财务、关键价位、分析、认证和健康检查，默认测试不依赖网络、会员凭证或交易时段。
- 通过已安装命令的 subprocess 验证 `--json`，而非只测试 Python 导入。
- 验证无参数启动 REPL，且一条命令模式不依赖交互状态。
- 模拟 TickFlow 不可用、AKShare 降级、后端未启动和数据陈旧。
- 使用脱敏持仓样例完成截图结构化数据到风险报告的完整流程。

### 10.3 可选实时测试

- 网络、TickFlow Pro 和 AKShare 测试统一标记为 `live`，默认不运行。
- 只有显式设置实时测试开关且环境中已有凭证时才运行，不在测试输出中打印凭证。
- 实时行情断言使用返回结构和时间合理性，不断言某个固定价格；非交易时段允许最后市场时间早于抓取时间。
- AKShare 实时测试按数据集独立报告，上游单项失败不掩盖其他结果。

### 10.4 Skill 验证

- 使用官方校验脚本检查 Skill 目录和元数据。
- 用中钨高新、三维通信、生益科技三个问题做前向试用。
- 检查报告是否标注事实、推断、来源、时间、条件和风险。
- 检查任何输出均不包含 Token，也不执行交易动作。

## 11. 实施顺序

1. 盘点现有 FastAPI 路由与数据契约，确定可直接复用的能力。
2. 创建 CLI-Anything harness，先实现配置、认证、后端生命周期、健康检查和统一 JSON 基础设施。
3. 增加单股行情、五档和事件窄接口，并接入 CLI。
4. 接入现有财务、分析、关键价位、筛选和回测能力。
5. 创建可选 AKShare 内置插件及数据冲突表达。
6. 实现持仓风险输入、交易日判断和原因不确定性处理。
7. 创建、安装并验证全局 `a-stock-advisor` Skill。
8. 完成单元、稳定集成、可选实时测试和真实问题试用。

## 12. 风险与约束

- TickFlow、AKShare 和官方页面的数据许可、限流及可用性不同，适配层不得假设长期稳定。
- 实时行情可能受会员能力、交易时段和网络影响，报告必须以实际时间为准。
- 关键价位和回测是历史数据计算结果，不代表未来收益。
- 工具仅面向可信的本机单用户环境，不覆盖公网暴露、远程攻击、多用户隔离或高强度凭证保护；CLI 只连接回环地址，由 CLI 启动的后端也只绑定回环地址。
- 不为超出本地单用户范围的安全增强延后或裁剪核心股票分析功能。
- 全局 Skill 依赖已安装 CLI 和可访问的本地后端；`health` 必须能定位这两类依赖问题。
- 只做与本目标直接相关的后端增量，不进行无关重构。
