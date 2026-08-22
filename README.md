# UK Visa Agent — 基于 WhatsApp 的英国签证顾问 Agent

一个像人类顾问一样工作的签证服务 Agent：通过 WhatsApp 与客户对话，引导客户**一步步准备并校验签证申请材料**，最终产出一份结构化的**申请就绪报告**（交付结果）。

系统的核心目标不只是「能聊天的 bot」，而是**将专家顾问的知识逐步沉淀为工程化过程**：所有领域规则以版本化、可审查的「知识包（Knowledge Package）」形式存在，Agent 的行为由知识驱动，专家反馈通过「知识飞轮」回流为知识变更。

## 功能特性

- 🗂️ **全流程顾问式对话**：建档 → 资格筛查 → 材料收集 → 逐项校验 → 汇总确认 → 交付报告
- 📋 **确定性材料校验**：每份材料带校验项（顾问话术 + 失败补救），不合格自动标记并引导重做
- 📄 **申请就绪报告**：逐项材料状态、缺口清单、风险提示、下一步行动（Markdown/HTML）
- 🧠 **知识工程化**：知识包 YAML + 语义版本 + review 状态 + changelog + 专家反馈回路
- 🔌 **可替换通道**：WhatsApp（Meta Cloud API）/ CLI / 脚本化通道
- 🤖 **可替换 LLM**：OpenAI 兼容 Provider + 确定性 Stub Provider（无 API key 也能全链路运行），配置驱动（`config.yaml`）
- 🏛️ **官方条款参考库**：gov.uk 来源纳入知识包，90 天复审策略 + `audit-official-sources` 审计
- 👨‍⚖️ **专家介入**：客户可随时转人工顾问（human_handoff），进度保留、报告标注
- 📊 **进度可视化**：分类-阶段-状态三级结构（CLI / JSON API / HTML 页面）
- 🧪 **评测体系**：脚本化数据集 + LLM 模拟客户交互评测 + 终态断言（材料召回率 / 状态准确率 / 幻觉率等）

## 快速开始

```bash
# 1. 安装
uv sync --extra dev

# 2. 本地交互演示（无需 API key / WhatsApp）
uv run ukva-cli

# 3. 运行评测（默认 stub 确定性模式；无 --config 时不会读取本地 config.yaml）
uv run ukva-eval

# 4. 使用真实 LLM（DeepSeek 等）：复制 config.example.yaml 为 config.yaml 并填写密钥
cp config.example.yaml config.yaml   # 填写 llm.api_key 等
uv run ukva-cli chat --config config.yaml

# 5. 启动服务（webhook + JSON API + 进度可视化 + 客服控制台）
uv run ukva-server --port 8000
#   进度 JSON:  GET /api/cases/{contact}/progress
#   进度页面:   GET /progress/{contact}
#   客服控制台: GET /console        ← 本地交互前端（问题核心/阶段/待匹配/转人工）
#   客户自助页面: GET /app          ← 网页咨询（不依赖 WhatsApp）+ 进度可见

# 6. 知识治理
uv run ukva-cli audit-official-sources   # gov.uk 来源复审审计
uv run ukva-cli audit-feedback           # 未应用反馈
uv run ukva-cli progress --case <id>     # 办理进度可视化
```

### 演示对话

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

## 使用真实 LLM / WhatsApp

| 能力 | 配置 | 说明 |
| --- | --- | --- |
| 真实 LLM | `OPENAI_API_KEY`（可选 `OPENAI_BASE_URL`、`OPENAI_MODEL`） | 未配置时自动使用 Stub Provider |
| WhatsApp 收发 | `WHATSAPP_TOKEN`、`WHATSAPP_PHONE_NUMBER_ID`、`WHATSAPP_VERIFY_TOKEN` | 未配置时进入 mock 模式（日志输出） |

```bash
OPENAI_API_KEY=sk-... uv run ukva-cli --provider openai
OPENAI_API_KEY=sk-... uv run ukva-eval --provider openai
```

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
