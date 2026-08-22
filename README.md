# UK Visa Agent — 英国签证顾问 Agent

一个像人类顾问一样工作的签证服务 Agent：通过对话引导客户**一步步准备并校验签证申请材料**，最终产出一份结构化的**申请就绪报告**。支持 WhatsApp、Web 页面、CLI 多种交互方式。

核心设计：**确定性状态机负责流程推进（保证永不卡住）+ LLM 负责自然语言话术**；所有签证规则以版本化「知识包」形式沉淀（专家可编辑、可审查、可演进），实现「专家知识工程化」。

## 功能特性

- 🗂️ **全流程顾问式对话**：建档 → 资格筛查 → 材料收集 → 逐项校验 → 汇总确认 → 交付报告
- 📋 **确定性材料校验**：每份材料带校验项（话术 + 失败补救），不合格自动标记并引导重做
- 📄 **申请就绪报告**：逐项材料状态、缺口清单、风险提示、下一步行动（Markdown/HTML）
- 🤖 **双引擎**：`stub`（确定性，可复现）与 `hybrid`（stub 推进 + LLM 润色，话术自然、流程同样确定）
- ⏱️ **时间纠错**：客户提到已过去的出行/入境日期 → 先纠正再建档
- 🏛️ **官方条款参考库**：gov.uk 来源纳入知识包，90 天复审策略 + 审计命令
- 👨‍⚖️ **专家介入**：客户/客服可随时转人工顾问，进度与对话保留
- 🧑‍💻 **三个前端**：客户自助页（/app）· 客服控制台（/console）· 进度页（/progress）
- 🧪 **评测体系**：10 个端到端用例（4 类签证 + 缺陷/异常场景），stub 与 LLM 双模式 100%

## 环境要求

- Python ≥ 3.11（推荐 3.12+）
- [uv](https://docs.astral.sh/uv/)（包管理，或任意 venv + pip）

## 安装

```bash
git clone https://github.com/seainml/uk-visa-agent.git
cd uk-visa-agent
uv sync --extra dev
```

## 快速开始（30 秒体验，无需 API key）

```bash
# CLI 对话（确定性引擎，全程可复现）
uv run ukva-cli

# 或启动 Web 服务，浏览器打开 http://127.0.0.1:8000/app
uv run ukva-server

# 运行评测（10 个用例应全部 PASS）
uv run ukva-eval
```

CLI 演示对话：

```
你 > 我想去英国旅游两周
顾问 > 好的，为您办理标准访客签证（Standard Visitor）。您去英国的主要目的是什么？
你 > 旅游观光
顾问 > 计划在英国停留多久？
...
顾问 > 太棒了！所有必填材料都已校验通过。请确认后为您生成申请就绪报告。
你 > 确认
顾问 > 好的，正在为您生成申请就绪报告……
```

报告输出在 `output/<case_id>/readiness_report.md`。

## 接入真实 LLM（DeepSeek / OpenAI 兼容）

LLM 用于**话术润色**（让回复更自然），流程推进仍由确定性状态机保证。

```bash
# 1) 创建配置文件（config.yaml 已被 .gitignore 排除，不会误提交密钥）
cp config.example.yaml config.yaml

# 2) 编辑 config.yaml：
#    llm.provider: deepseek
#    llm.api_key:  sk-xxx
#    llm.model:    deepseek-chat        # base_url 留空时 deepseek 自动补默认地址

# 3) 各入口接入：
uv run ukva-cli chat --config config.yaml      # CLI
uv run ukva-server --config config.yaml        # Web/API
uv run ukva-eval --config config.yaml          # 评测（真实 LLM 模式）
```

## 配置详解（config.yaml）

```yaml
llm:
  provider: stub          # stub（确定性）| deepseek | openai | 任意 OpenAI 兼容端点
  api_key: ""             # 或环境变量 LLM_API_KEY
  base_url: ""            # 如 https://api.deepseek.com（deepseek 自动补）
  model: ""               # 如 deepseek-chat / gpt-4o-mini
  temperature: 0.3
  max_tokens: 800

whatsapp:
  token: ""               # Meta WhatsApp Cloud API Token
  phone_number_id: ""     # 业务号码 ID
  verify_token: ""        # webhook 订阅校验令牌
  app_secret: ""          # 配置后 webhook POST 强制 HMAC 签名校验

server:
  host: "127.0.0.1"       # 生产对外暴露需改为 0.0.0.0 并配合反向代理
  port: 8000
  api_token: ""           # 可选：保护敏感 /api/* 端点（Bearer token）

paths:
  db: "data/sessions.db"  # SQLite 会话/案件库
  knowledge: ""           # 空 = 使用仓库内置知识包目录
  output: "output"        # 报告输出目录
```

优先级：内置默认值 < `config.yaml` < 环境变量（`LLM_API_KEY` / `WHATSAPP_TOKEN` 等）。

## 服务部署

### 启动

```bash
uv run ukva-server                       # 确定性引擎（默认）
uv run ukva-server --config config.yaml  # 接入 LLM 话术
uv run ukva-server --port 9000           # 换端口
```

### Web 页面（浏览器访问）

| 页面 | 地址 | 说明 |
| --- | --- | --- |
| 客户自助 | `http://127.0.0.1:8000/app` | 网页咨询（不依赖 WhatsApp）+ 实时进度 + 一键转人工 |
| 客服控制台 | `http://127.0.0.1:8000/console` | 客户列表、问题核心、阶段、待匹配材料、转人工 |
| 进度页 | `http://127.0.0.1:8000/progress/<contact>` | 单客户进度可视化 |

### API

| 端点 | 说明 |
| --- | --- |
| `POST /api/messages` | 发送客户消息（`{contact_id, text, channel}`）→ 回复 |
| `GET /api/cases/{contact}/progress` | 进度 JSON（类别-阶段-材料-状态） |
| `GET /api/console/cases` | 客服：活跃客户列表 |
| `GET /api/console/{contact}` | 客服：单客户详情（问题核心/待匹配/对话流） |
| `POST /api/console/{contact}/handoff` | 一键转人工 |
| `GET /api/meta` | 当前引擎信息 |
| `POST /webhook/whatsapp` | WhatsApp 入站 webhook（配置 app_secret 后 HMAC 校验） |

### WhatsApp 接入

1. 在 config.yaml 填写 `whatsapp.token` / `phone_number_id` / `verify_token` / `app_secret`；
2. 将 webhook 地址（需公网 HTTPS）`https://<域名>/webhook/whatsapp` 配置到 Meta；
3. 建议生产用反向代理（Caddy/nginx）终结 TLS，并在 `server.host: 0.0.0.0` 后置于代理之后；
4. 未配置凭据时 WhatsApp 适配器进入 mock 模式（日志输出），本地开发不受影响。

### 生产注意事项

- 密钥只放 `config.yaml`（已 gitignore）或环境变量；
- 敏感数据端点（完整 case 数据）可配置 `server.api_token` 保护，客户自助端点默认豁免（浏览器无法携带凭据）；
- 会话数据在 `paths.db`（SQLite），备份该文件即可；
- 建议将 `paths.output` 指向持久化卷，保存交付报告。

## 命令行参考

```bash
# 对话
uv run ukva-cli chat [--config config.yaml] [--provider stub|deepseek] [--db <path>]

# 评测（默认确定性；--config 走真实 LLM 模式；--case 单用例）
uv run ukva-eval [--config config.yaml] [--case <id>]

# 进度
uv run ukva-cli progress --case <case_id 或 contact_id>

# 知识治理
uv run ukva-cli audit-official-sources   # gov.uk 来源复审（90 天周期）
uv run ukva-cli audit-feedback           # 未应用专家反馈
uv run ukva-cli export-feedback --case <id>     # 导出会话为专家反馈
uv run ukva-cli ingest-feedback --file <yaml>   # 反馈回灌（dry-run；--apply 写入）
```

## 评测

- **确定性模式**（默认）：`uv run ukva-eval` —— 10 个用例全过，秒级完成，适合 CI；
- **LLM 模式**：`uv run ukva-eval --config config.yaml` —— 真实 LLM 话术下同样 10/10（含 LLM 模拟客户的 agent-to-agent 交互用例）；
- 数据集在 `data/eval/`，新增用例即可扩展。

## 项目结构

```
docs/                    架构 / 知识工程化 / 评估 / LLM 实测
src/ukvisa_agent/
  models.py              领域模型（Case / DocumentItem / CheckResult）
  config.py              配置加载（config.yaml + 环境变量）
  knowledge/             知识包加载 / schema / 检索 / 反馈回路
  llm/                   Provider 抽象：Stub（确定性）· Hybrid（stub+LLM 润色）· OpenAI
  agent/                 AgentCore（agentic loop）/ prompts / 工具
  orchestrator/          ConversationManager + SQLite SessionStore
  channel/               WhatsApp / CLI / Scripted 通道
  deliverable/           报告生成 / 进度可视化 / 控制台 / 客户页面
  eval/                  数据集 / runner / 指标 / LLM 模拟客户
  app.py                 FastAPI 服务（webhook + API + 三个前端页面）
knowledge/               知识包（专家可编辑的工程资产，4 类签证 + 官方来源）
data/eval/               评测数据集（10 个用例）
tests/                   单元 + 集成测试（65 个）
```

## 文档

- [架构设计](docs/architecture.md) — 分层架构、状态机、agentic loop、扩展性
- [知识工程化沉淀](docs/knowledge-engineering.md) — 知识包模型、专家反馈回路、官网更新策略
- [评估方法论](docs/eval.md) — 数据集格式、指标、运行方式
- [LLM 接入与实测](docs/llm-testing.md) — DeepSeek 实测结论、Hybrid 架构说明

## 技术栈

Python 3.11+ · FastAPI · SQLite · PyYAML · OpenAI SDK（可选）· pytest · GitHub Actions CI

## Roadmap

- [ ] 真实文件上传与 OCR 校验
- [ ] 知识包 schema v2：风险条件显式 match 规则
- [ ] 更多签证类别与文档规则
- [ ] 真实 WhatsApp 端到端联调
- [ ] 多语言（英文）对话

## 免责声明

本项目用于工程演示与学习。报告由 AI 顾问基于知识库自动生成，不构成法律意见；请以英国政府官网（gov.uk）最新要求为准。
