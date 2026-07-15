# A 股分析全局 Skill 与独立 CLI 设计

## 1. 背景与目标

新建独立项目 `a-stock-advisor`，提供全局命令 `a-stock` 和全局 Codex Skill `a-stock-advisor`。工具面向 A 股波段交易与持仓风控，结合 TickFlow Pro、AKShare、官方公告和现有 Docker 版 `tickflow-stock-panel`，输出可追溯的事实、推断、风险与条件式行动建议。

工具只在用户本机运行，通过网络读取行情和公开数据，不提供远程部署或公网服务。工具不登录券商、不提交委托、不承诺收益。

建议的新项目位置为：

```text
/Users/zhang/Desktop/me-project/a-stock-advisor
```

## 2. 核心原则

1. 数据正确性与核心功能优先于安全加固和架构纯度。
2. Docker 后端可用时优先使用其关键价位、策略、轮动、财务缓存和回测能力。
3. Docker 后端不可用时必须先自动尝试启动；启动失败后，基础数据能力降级为 TickFlow Pro 和 AKShare 直连。
4. Docker 专属能力不能伪造降级结果；不可用时明确报错。
5. Skill 全局安装，CLI 全局安装，不依赖调用时所在的工作目录。
6. 不维护两套相同算法：已有后端算法通过 API 复用，新项目只实现持仓风控、数据编排和必要的通用计算。

## 3. 成功标准

- 在任意 Codex 项目中都能触发 `a-stock-advisor` Skill。
- 在任意终端目录中都能调用 `a-stock`。
- 每次股票分析默认执行 `a-stock panel ensure`，后端未运行时自动拉起 Docker 容器。
- Docker 正常时能够使用现有项目的关键价位、财务、选股、市场概览、行业轮动和回测能力。
- Docker 启动失败时，行情、K 线、财务、公告和持仓分析仍可通过直连数据源执行。
- Skill 能从持仓截图提取股票、数量、可卖数量、成本、截图现价、现金和总资产，并标记不确定字段。
- 所有结果都包含数据来源、数据时间、抓取时间、降级状态和警告。
- 能对中钨高新、三维通信、生益科技等真实问题完成端到端试用。

## 4. 范围

### 4.1 首期包含

- A 股实时行情、五档、日 K、分钟 K 和复权信息。
- 利润表、资产负债表、现金流量表、核心财务指标和估值数据。
- 业绩预告、分红、停复牌、监管、公司公告和个股/板块新闻索引。
- Docker 面板的关键价位、选股、市场概览、行业轮动和回测能力。
- 持仓截图结构化、A 股 T+1 判断、仓位和集中度风险。
- Docker Desktop 和 Compose 服务的自动检查、启动、一次性重启和诊断。
- 单次命令、JSON 输出、默认 REPL、配置和健康检查。

### 4.2 首期不包含

- 券商账户登录、自动同步账户、自动下单或撤单。
- 由 CLI 直接完成 OCR；截图识别由 Skill 和 Codex 图像能力完成。
- 对港股、美股或期货提供完整交易建议。
- 公网部署、远程访问、TLS、多用户权限隔离或企业级密钥管理。
- 为当前 `tickflow-stock-panel` 增加新的 REST 路由或重构其内部实现。
- 用单一综合分数替代证据、风险和失效条件。
- 根据新闻情绪自动生成交易信号；新闻只作为带来源和时间的归因证据。

## 5. 总体架构

```text
用户问题或持仓截图
        |
        v
全局 a-stock-advisor Skill
  - 识别意图和截图
  - 先确保 Docker 后端可用
  - 编排数据和分析命令
  - 生成条件式报告
        |
        v
全局 a-stock CLI
  |
  +--> Docker 面板连接器（默认增强后端）
  |      http://127.0.0.1:3018
  |      关键价位 / 财务缓存 / 选股 / 轮动 / 回测
  |
  +--> TickFlow Pro 直连
  |      行情 / 五档 / K 线 / 财务 / 除权因子
  |
  +--> AKShare
  |      财报补充 / 公告与新闻索引 / 业绩预告 / 资金流 / 估值
  |
  `--> 官方来源核验
         交易所 / 巨潮资讯等原始链接
```

独立 CLI 是稳定入口，Docker 后端是默认启用的增强能力，不是所有基础命令的单点故障。

## 6. 独立项目结构

项目遵循 CLI-Anything harness 结构，同时保存 Skill 源码和安装脚本：

```text
a-stock-advisor/
├── docs/
│   └── superpowers/specs/
├── skills/
│   └── a-stock-advisor/
│       ├── SKILL.md
│       ├── agents/openai.yaml
│       └── references/
├── scripts/
│   └── install.sh
└── agent-harness/
    ├── A_STOCK_ADVISOR.md
    ├── TEST.md
    ├── setup.py
    └── cli_anything/a_stock_advisor/
        ├── README.md
        ├── __init__.py
        ├── __main__.py
        ├── a_stock_advisor_cli.py
        ├── core/
        │   ├── config.py
        │   ├── contracts.py
        │   ├── portfolio.py
        │   └── routing.py
        ├── providers/
        │   ├── tickflow.py
        │   ├── akshare.py
        │   └── panel.py
        └── tests/
            ├── test_core.py
            └── test_full_e2e.py
```

CLI 使用 Click；HTTP 连接使用 `httpx`；结构化模型使用 Pydantic。TickFlow 和 AKShare 适配器只负责数据获取与规范化，不产生投资结论。

## 7. Docker 面板连接器

### 7.1 默认配置

安装时写入以下本地配置，不在代码中硬编码用户目录：

```text
panel.base_url = http://127.0.0.1:3018
panel.compose_file = /Users/zhang/Desktop/me-project/tickflow-stock-panel/docker-compose.yml
panel.service = app
panel.container_name = TickFlow_Stock_Panel
panel.health_path = /health
```

Container ID 不进入配置，因为容器重建后会变化。Compose 文件和服务名是启动依据，容器名仅用于诊断显示。

### 7.2 `panel ensure` 流程

```text
GET http://127.0.0.1:3018/health
  |
  +-- 成功：返回 panel_available=true
  |
  `-- 失败
        |
        +-- Docker daemon 不可用（macOS）
        |     执行 open -a Docker
        |     最多等待 120 秒
        |
        +-- 执行
        |     docker compose -f <compose_file> up -d --no-build app
        |     最多等待后端健康 60 秒
        |
        +-- 容器运行但健康检查仍失败
        |     docker compose -f <compose_file> restart app
        |     只重启一次，再等待 60 秒
        |
        `-- 仍失败
              返回 PANEL_START_FAILED
              附 docker compose logs --tail 50 app 的摘要
```

默认不自动重新构建镜像，避免每次分析触发耗时构建。镜像缺失时返回 `PANEL_IMAGE_MISSING`；用户可显式执行 `a-stock panel ensure --build`。

基础命令在 `panel ensure` 最终失败后继续使用直连数据源，并返回警告。关键价位、选股、轮动和回测等面板专属命令返回 `PANEL_REQUIRED`，不得用简化算法冒充原结果。

### 7.3 面板认证

若面板未设置访问密码，本地 CLI 直接访问。若面板已经设置密码，提供 `a-stock panel login`，从 TTY 读取密码并保存 Session Cookie。Cookie 保存在用户配置目录；Unix 文件权限尽力设置为 `0600`，失败只警告、不阻断功能。不引入钥匙串或加密数据库。

### 7.4 复用的现有 API

- `/health`
- `/api/capabilities`
- `/api/stock-analysis/levels`
- `/api/stock-analysis/analyze`
- `/api/financials/*`
- `/api/screener/*`
- `/api/backtest/*`
- `/api/overview/market`
- `/api/rps/rotation`

首期只调用当前已经存在的 API。面板缺少通用单股行情、任意股票五档或公司事件接口时，CLI 使用直连数据源，不修改面板后端。

## 8. 数据源与路由

### 8.1 能力路由

| 能力 | 首选来源 | 降级来源 |
|---|---|---|
| 实时行情、五档 | TickFlow Pro 直连 | AKShare 仅作非盘中参考 |
| 日 K、分钟 K、复权 | Docker 面板缓存 | TickFlow Pro 直连 |
| 财务报表和指标 | Docker 面板缓存 | TickFlow Pro，再降级 AKShare |
| 公告、业绩预告、龙虎榜 | AKShare | 官方原始链接核验 |
| 个股和板块新闻 | AKShare 新闻索引 | Skill 使用公开网页核验 |
| 关键价位、AI 四维分析 | Docker 面板 | 无自动降级 |
| 选股、市场概览、行业轮动 | Docker 面板 | 无自动降级 |
| 回测 | Docker 面板 | 无自动降级 |
| 持仓与组合风险 | 独立 CLI | 无 |

即使某个命令最终使用直连数据源，默认流程仍先执行一次 `panel ensure`。用户只有显式传入 `--direct` 时才跳过 Docker 检查。

### 8.2 TickFlow Pro 配置

独立 CLI 单独配置一次 TickFlow Pro Key：

```bash
a-stock configure tickflow-key
```

Key 保存在本机用户配置中，环境变量 `TICKFLOW_API_KEY` 优先覆盖。本地单用户场景不引入额外加密存储，但 Key 不出现在命令行参数、日志或分析报告中。

### 8.3 AKShare 范围

首期规范化以下数据集：

- `financial_metrics`
- `income`
- `balance_sheet`
- `cash_flow`
- `performance_forecast`
- `announcements`
- `stock_news`
- `sector_news`
- `dragon_tiger`
- `capital_flow`
- `valuation`

AKShare 接口可能因上游页面变化失效。单个数据集失败只产生 `SOURCE_UNAVAILABLE`，不能把空表当成成功，也不能覆盖 TickFlow 的盘中行情。

### 8.4 来源冲突

不同来源不静默覆盖。比较前统一币种、单位和报告期；报告期或币种不同直接标记冲突。归一化金额相对差异不超过 `0.05%`、比率差异不超过 `1` 个基点时视为展示差异，超过容差则保留主值、替代值和冲突标记。

## 9. CLI 命令

```bash
# 配置与诊断
a-stock configure show --json
a-stock configure tickflow-key
a-stock health --json
a-stock capabilities --json

# Docker 面板
a-stock panel status --json
a-stock panel ensure --json
a-stock panel ensure --build --json
a-stock panel login
a-stock panel logs --tail 50 --json

# 基础数据
a-stock quote 002115 --json
a-stock depth 002115 --json
a-stock kline 002115 --period daily --limit 250 --json
a-stock financials 002115 --source auto --json
a-stock events 002115 --days 30 --json
a-stock news 002115 --days 7 --json
a-stock news --sector 有色金属 --days 3 --json

# Docker 增强分析
a-stock levels 002115 --json
a-stock analyze 002115 --json
a-stock screen --strategy pullback_to_support --json
a-stock rotation --json
a-stock backtest 002115 --strategy trend_breakout --start 2025-01-01 --json

# 持仓
a-stock portfolio analyze --input portfolio.json --json
a-stock portfolio risk --input portfolio.json --json
```

无子命令时进入 REPL。所有可由 Skill 调用的命令支持 `--json`。`--direct` 是全局选项，仅在用户明确指定时跳过 Docker 后端。

## 10. JSON 契约

```json
{
  "schema_version": "1.0",
  "ok": true,
  "command": "analyze",
  "symbol": "002115.SZ",
  "data": {},
  "meta": {
    "panel": {
      "available": true,
      "auto_started": false,
      "base_url": "http://127.0.0.1:3018"
    },
    "sources": [
      {"name": "tickflow", "role": "primary", "as_of": "2026-07-15T15:00:00+08:00"},
      {"name": "panel", "role": "enhancement", "as_of": "2026-07-15"}
    ],
    "market_time": "2026-07-15T15:00:00+08:00",
    "fetched_at": "2026-07-15T15:03:12+08:00",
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

- 股票代码统一为 `000001.SZ`、`600000.SH` 等格式。
- `schema_version` 首期固定为 `1.0`；破坏性变化升级主版本。
- 数值字段不混入中文单位；缺失值使用 `null`，不得当作零。
- `warnings` 固定为 `{code, message, source, retryable}`。
- `error` 固定为 `{code, message, retryable, details}`，成功时为 `null`。
- 混合数据使用 JSON Pointer 形式的 `meta.provenance` 标明字段来源。
- 非关键字段冲突保留 `ok: true` 和警告；无法形成可靠结果时才失败。
- 退出码：`0` 成功、`2` 参数错误、`3` 需要面板登录、`4` 本地依赖不可达、`5` 上游失败、`6` 数据不可用或关键冲突。

## 11. 持仓数据与 T+1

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

截图价格只作为截图时点证据，分析时重新获取带时间戳的行情。`available_quantity` 不能单独证明 T+1，判断顺序是：

1. 核验停牌、冻结和券商明确的可用数量。
2. 用交易日历判断买入日是否为当前交易日；只有当日买入因结算不可卖时才能归因为 T+1。
3. 上一交易日买入的普通 A 股在下一交易日通常应可卖；否则继续检查委托占用、冻结、停牌、特殊证券规则或券商状态。
4. 缺少成交日期、冻结数量或交易状态时，结论标记为“原因未确认”。

截图中无法可靠识别的字段使用 `null`，Skill 提示用户确认，不猜测。

## 12. Skill 工作流与报告

### 12.1 工作流

1. 明确股票代码、分析时点、问题类型和是否有持仓。
2. 有截图时提取字段并标记不确定项。
3. 执行 `a-stock panel ensure --json`；失败时记录降级原因。
4. 只调用回答问题需要的数据和分析命令。
5. 对重要公告、新闻归因或数据冲突使用原始链接核验；新闻发布时间必须与行情异动时间对齐。
6. 区分事实、计算结果、推断和未知项。
7. 输出条件式结论、触发条件、失效条件和持仓风险。

### 12.2 报告内容

- 数据来源、市场时间和 Docker 后端状态。
- 指数、行业相对强弱和成交环境。
- 趋势、量价、关键价位、财务、估值和公告证据。
- 仓位占比、浮盈亏、可卖数量、T+1 和集中度。
- 支持证据、反对证据和证据等级。
- 观察、等待买入、继续持有或考虑减仓的条件。
- 判断失效条件、数据缺失和模型局限。

不使用单一综合分数代替证据。价格条件必须来自当次数据，并附市场时间。

## 13. 错误与降级

- Docker Desktop 未运行：macOS 自动启动并等待。
- Compose 文件不存在：返回 `PANEL_CONFIG_INVALID`，基础命令继续直连。
- 镜像不存在：返回 `PANEL_IMAGE_MISSING`，除非用户显式传入 `--build`。
- 容器启动或一次重启后仍不健康：返回 `PANEL_START_FAILED` 和日志摘要。
- 面板需要登录：返回 `AUTH_REQUIRED`，提示用户执行 `a-stock panel login`。
- TickFlow 限流或无能力：允许的字段降级到 AKShare，并明确警告。
- AKShare 上游变化：对应数据集失败，不影响其他数据集。
- 新闻索引缺少原始链接或发布时间：只作为线索，不用于确定性归因。
- 非交易时段：返回最后市场时间，不描述为实时成交。
- 停牌：避免生成普通量价判断。
- 股票代码无效：拒绝继续分析。
- 截图字段不确定：不基于猜测计算仓位和盈亏。

## 14. 全局安装

新项目中的 `scripts/install.sh` 幂等执行：

1. 使用 `uv tool install --editable ./agent-harness --force` 安装 `a-stock`。
2. 使用 `skill-creator/scripts/init_skill.py` 生成的仓库内 Skill 作为唯一源码。
3. 原子同步到 `~/.codex/skills/a-stock-advisor`。
4. 写入当前 Docker Compose 文件、服务名和端口配置。
5. 验证 `a-stock health --json` 和 Skill 元数据。

不复制 Docker 数据目录、TickFlow Key、面板密码或 Session Cookie到 Skill 中。安全加固失败只警告，不阻断核心安装和分析功能。

## 15. 测试与验收

### 15.1 单元测试

- 股票代码规范化和非法代码。
- JSON 契约、警告、错误和退出码。
- 数据源优先级、冲突和降级。
- 新闻时间窗、原始链接和板块/个股关联规范化。
- 持仓市值、仓位、浮盈亏、集中度和 T+1 判断。
- Docker daemon、Compose 命令、健康等待和单次重启状态机。
- 面板 Session Cookie 和 401 映射。

### 15.2 稳定集成测试

- 模拟 TickFlow、AKShare、Docker CLI 和面板 HTTP，不依赖网络和交易时段。
- 通过安装后的 `a-stock` subprocess 验证 JSON，不只测试 Python 导入。
- 验证容器不可用时基础命令直连、面板专属命令明确失败。
- 验证 `--direct` 不调用 Docker。
- 验证无子命令进入 REPL。

### 15.3 可选实时测试

- `live` 测试显式启用，使用现有 TickFlow Pro Key 和本机 Docker 容器。
- 验证 `panel ensure` 能识别或启动 `app` 服务。
- 实时行情只断言结构和时间合理性，不断言固定价格。
- AKShare 各数据集独立报告结果。

### 15.4 Skill 前向试用

- “分析三维通信是否值得继续持有。”
- “生益科技现在是否适合买入？”
- “为什么我昨天下午买的中钨高新卖不了？”
- “根据这张持仓截图分析仓位风险。”
- “今天 A 股金属板块为什么下跌？”

每个报告必须包含来源、时间、Docker 状态、事实、推断、条件和风险，不执行交易动作。

## 16. 实施顺序

1. 在 `/Users/zhang/Desktop/me-project/a-stock-advisor` 创建独立 Git 项目并复制本规格。
2. 创建 CLI-Anything harness，完成配置、JSON 契约、REPL 和健康检查。
3. 实现 Docker 面板 `status/ensure/login/logs` 和自动启动状态机。
4. 实现 TickFlow Pro 与 AKShare 直连适配器和数据路由。
5. 接入面板现有关键价位、财务、选股、轮动和回测 API。
6. 实现持仓模型、交易日判断和组合风险。
7. 使用 `skill-creator` 创建 Skill，并编写分析工作流和参考资料。
8. 全局安装 CLI 与 Skill，完成稳定测试、可选实时测试和真实问题试用。

## 17. 风险与约束

- Docker Desktop 的启动时间和镜像状态可能变化，自动启动必须有超时且只重启一次。
- 当前面板 API 可能随版本变化，连接器需要通过 `/api/capabilities` 和契约测试识别兼容性。
- TickFlow、AKShare 和官方页面的许可、限流与可用性不同，所有报告以实际返回时间为准。
- 关键价位、策略和回测是历史数据计算结果，不代表未来收益。
- 工具面向可信的本机单用户环境，不为远程威胁模型延后或裁剪核心股票分析能力。
- 首期不修改当前 `tickflow-stock-panel`；只有现有 API 无法满足已确认的面板专属能力时，再单独设计后端变更。
