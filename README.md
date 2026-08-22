# UK Visa Agent — 基于 WhatsApp 的英国签证顾问 Agent

一个像人类顾问一样工作的签证服务 Agent：通过 WhatsApp 与客户对话，引导客户**一步步准备并校验签证申请材料**，最终产出一份结构化的**申请就绪报告**（交付结果）。

系统的核心目标不只是「能聊天的 bot」，而是**将专家顾问的知识逐步沉淀为工程化过程**：所有领域规则以版本化、可审查的「知识包（Knowledge Package）」形式存在，Agent 的行为由知识驱动，专家反馈通过「知识飞轮」回流为知识变更。

## 功能特性

- 🗂️ **全流程顾问式对话**：建档 → 资格筛查 → 材料收集 → 逐项校验 → 汇总确认 → 交付报告
- 📋 **确定性材料校验**：每份材料带校验项（顾问话术 + 失败补救），不合格自动标记并引导重做
- 📄 **申请就绪报告**：逐项材料状态、缺口清单、风险提示、下一步行动（Markdown/HTML）
- 🧠 **知识工程化**：知识包 YAML + 语义版本 + review 状态 + changelog + 专家反馈回路
- 🔌 **可替换通道**：WhatsApp（Meta Cloud API）/ Web（客户自助页）/ CLI / 脚本化通道
- 🤖 **可替换 LLM**：OpenAI 兼容 Provider（DeepSeek 等）+ 确定性 Stub Provider（无 API key 也能全链路运行），`config.yaml` 配置驱动
- ⏱️ **时间纠错**：客户提到已过去的出行/入境日期（如 8 月说今年 7 月去）→ 先纠正再建档
- 🏛️ **官方条款参考库**：gov.uk 来源纳入知识包，90 天复审策略 + `audit-official-sources` 审计
- 👨‍⚖️ **专家介入**：客户可随时转人工顾问（human_handoff），进度保留、报告标注
- 📊 **进度可视化**：分类-阶段-状态三级结构，阶段感知状态标注（CLI / JSON API / HTML 页面）
- 🖥️ **客服控制台**（/console）· 🧑‍💻 **客户自助页面**（/app，不依赖 WhatsApp）
- 🧪 **评测体系**：脚本化数据集 + LLM 模拟客户交互评测 + 终态断言（材料召回率 / 状态准确率 / 幻觉率等）

## 快速开始

```bash
# 1. 安装
uv sync --extra dev

# 2. 本地交互演示（无需 API key / WhatsApp，确定性引擎）
uv run ukva-cli

# 3. 运行评测（默认 stub；无 --config 时不会读取本地 config.yaml）
uv run ukva-eval

# 4. 使用真实 LLM（DeepSeek 等）：复制模板并填写密钥
cp config.example.yaml config.yaml   # 填写 llm.api_key = sk-xxx, provider = deepseek
uv run ukva-cli chat --config config.yaml

# 5. 启动服务（webhook + JSON API + 三个前端页面）
uv run ukva-server --port 8000                    # 默认确定性引擎（stub）
uv run ukva-server --config config.yaml --port 8000   # 接入真实 LLM 聊天
```

### 前端页面（浏览器访问）

| 页面 | 地址 | 面向 | 功能 |
| --- | --- | --- | --- |
| 客户自助 | `http://127.0.0.1:8000/app` | 客户 | 网页咨询（不依赖 WhatsApp）+ 实时进度 + 一键转人工 |
| 客服控制台 | `http://127.0.0.1:8000/console` | 客服/QA | 客户列表、问题核心、阶段、待匹配材料、转人工 |
| 进度页 | `http://127.0.0.1:8000/progress/<contact>` | 客服 | 单客户进度可视化 |
| 进度 JSON | `GET /api/cases/<contact>/progress` | 开发者 | 三级进度结构 |

### 演示对话（确定性引擎）

```
你 > 我想去英国旅游两周
顾问 > 好的，为您办理standard_visitor。首先了解基本情况：您去英国的主要目的是什么？
你 > 旅游观光
顾问 > 计划在英国停留多久？
...
顾问 > 太棒了！所有必填材料都已校验通过。我为您汇总确认一下，没问题的话就为您生成申请就绪报告。
你 > 确认
顾问 > 好的，正在为您生成申请就绪报告……
```

报告输出在 `output/<case_id>/readiness_report.md`。

## 使用真实 LLM（DeepSeek / OpenAI 兼容）

```bash
# 1) 创建配置（config.yaml 已被 .gitignore 排除，不会误提交密钥）
cp config.example.yaml config.yaml

# 2) 填写：
#    llm.provider: deepseek | openai
#    llm.api_key:  sk-xxx
#    llm.base_url: https://api.deepseek.com   （deepseek 会自动补默认地址）
#    llm.model:    deepseek-chat

# 3) 各入口接入：
uv run ukva-cli chat --config config.yaml     # CLI 对话
uv run ukva-eval --config config.yaml          # 评测（含 LLM 模拟客户交互模式）
uv run ukva-server --config config.yaml        # Web/API 聊天走真实 LLM
```

| 能力 | 配置 | 说明 |
| --- | --- | --- |
| 真实 LLM | `config.yaml` 的 `llm.*`（或环境变量 `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`） | provider=deepseek 自动用 DeepSeek 端点；任意 OpenAI 兼容端点可配 |
| WhatsApp 收发 | `whatsapp.token` / `phone_number_id` / `verify_token` / `app_secret` | 未配置时 mock 模式（日志输出）；配置 app_secret 后 webhook 强制 HMAC 签名校验 |

> ⚠️ 引擎差异（QA 需知）：`stub`（确定性）流程严格、可复现，用于回归与演示；
> 真实 LLM（如 deepseek-chat）语言更自然，但多轮工具调用存在模型能力波动。
> 实测结论见 [docs/llm-testing.md](docs/llm-testing.md)。页面顶部会显示当前引擎。

## QA / 产品测试指南

### 0. 测试环境

```bash
uv sync --extra dev
uv run ukva-eval            # 冒烟：10 个用例应全部 PASS（100%）
uv run ukva-server          # 启动确定性引擎服务
# 浏览器打开 http://127.0.0.1:8000/app
```

### 1. 端到端流程测试（happy path，直接复制到 /app 聊天框）

```
我想去英国旅游两周
旅游观光
两周
下个月10号到24号
在职员工
我在一家科技公司做工程师
月收入两万左右
第一次申请
符合
符合
符合
有
是
有
是
足够
是
有
有
相符
有
有
确认
```

**预期**：右侧进度从"建档"推进到"已交付"；对话结束出现报告路径；`/progress/<会话ID>` 可查看完整进度。会话 ID 显示在 /app 页面底部。

### 2. 异常场景测试

| 场景 | 输入 | 预期 |
| --- | --- | --- |
| 时间纠错 | 建档时出行日期答"2024年7月" | 顾问提示"该日期已过去"，不记录错误值；更正后继续 |
| 材料不合格 | 资金校验问"31 天内开具"答"不是" | 材料标 ⚠️ 不合格，提示补救方式，重做后通过 |
| 材料缺失（暂缺） | 同一必填材料连续答 2 次"没有" | 标记"暂缺"，流程继续，报告列出缺口 |
| 专家介入 | 任意时刻输入"转人工" | 会话标记 👨‍⚖️ 已转人工，进度/对话保留 |
| FAQ 穿插 | 对话中问"出签要多久？" | 正常回答且不打断流程 |

### 3. 学生签证专项（含入境合规）

```
我想申请去英国读硕士
伦敦大学学院
已获得
硕士
学费加住宿一年四万英镑
存了四十五万人民币，存了三个月
雅思 6.5
无签证
九月份入境
春季才开学
符合 x5
不符合（入境间隔四个月）
...（后续材料全部答"有/是"）
确认
```

**预期**：资格筛查识别入境时间不合规并提示风险；最终报告"风险提示"包含入境间隔警告。

### 4. 引擎对比（QA）

- **确定性引擎**（默认）：`uv run ukva-server`——流程可复现，适合回归；
- **LLM 引擎**：`uv run ukva-server --config config.yaml`——回复更自然，用于体验与话术评估；
- 两者共享同一套知识包与状态机，页面顶部徽标会标明当前引擎。

### 5. 常用命令速查

```bash
uv run ukva-eval                        # 全部评测（确定性）
uv run ukva-eval --case <case_id>       # 单个用例
uv run ukva-cli progress --case <id>    # CLI 进度
uv run ukva-cli audit-official-sources  # gov.uk 来源复审（90 天周期）
uv run ukva-cli audit-feedback          # 未应用专家反馈
uv run ukva-cli export-feedback --case <id>   # 导出专家反馈
uv run ukva-cli ingest-feedback --file <yaml> # 反馈回灌（dry-run；--apply 写入）
```

### 6. 常见问题

- **页面聊天回复机械/生硬**：当前是确定性引擎；改用 `--config config.yaml` 启动即接入 LLM。
- **服务报"配置文件不存在"**：按提示创建 `config.yaml`（复制 `config.example.yaml`）。
- **端口占用**：`uv run ukva-server --port <其他端口>`。
- **评测慢**：确认没有意外加载 LLM 配置（无 `--config` 时默认 stub，秒级完成）。
- **会话 ID 丢了**：/app 用浏览器 localStorage 保存；清缓存会生成新会话。

## 项目结构

```
docs/                     架构 / 知识工程化 / 评估方法论（核心交付文档）
src/ukvisa_agent/
  models.py               领域模型（Case / DocumentItem / CheckResult）
  knowledge/              知识包加载、schema、检索
  llm/                    LLM Provider 抽象（Stub / OpenAI）
  agent/                  AgentCore（agentic loop）、prompts、工具
  orchestrator/           ConversationManager + SQLite SessionStore
  channel/                WhatsApp / CLI / Scripted 通道
  deliverable/            申请就绪报告生成
  eval/                   评测数据集 / runner / 指标
  app.py                  FastAPI 服务（webhook）
knowledge/                知识包（专家可编辑的工程资产）
data/eval/                评测数据集
tests/                    单元 + 集成测试
```

## 关键文档

- [架构设计](docs/architecture.md) — 分层架构、状态机、agentic loop、扩展性
- [知识工程化沉淀](docs/knowledge-engineering.md) — 知识包模型、专家反馈回路、治理清单
- [评估方法论](docs/eval.md) — 数据集格式、指标、运行方式

## 技术栈

Python 3.11+ · FastAPI · SQLite（stdlib）· PyYAML · OpenAI SDK（可选）· pytest

## Roadmap

- [ ] 真实文件上传与 OCR 校验（channel.media 已预留）
- [ ] 知识包 schema v2：风险条件显式 match 规则（数据驱动）
- [ ] 人工顾问接管（human_handoff）
- [ ] 更多签证类别与文档规则
- [ ] 真实 WhatsApp 端到端联调

## 免责声明

本项目用于工程演示与学习，报告由 AI 顾问基于知识库自动生成，不构成法律意见；请以英国政府官网（gov.uk）最新要求为准。
