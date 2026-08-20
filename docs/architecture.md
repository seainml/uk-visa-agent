# UK Visa Agent — 架构设计文档

> 版本：v1.0（2025-08）
> 状态：reviewed
> 关联文档：[知识工程化沉淀设计](knowledge-engineering.md) · [评估方法论](eval.md)

## 1. 背景与目标

### 1.1 问题

英国签证申请（Standard Visitor、Skilled Worker、Student、Spouse 等）材料繁琐、规则细节多、拒签代价高。人工顾问的核心价值在于：**在对话中逐步摸清客户情况，逐项引导客户准备材料、校验材料合规性，最后产出一份「可提交」的材料包**。这个过程的难点不是回答单个问题，而是：

- 全程状态管理：客户说了什么、材料到哪一步了、还缺什么；
- 知识密度：每条规则（如银行流水需 31 天内出具、余额需覆盖行程）都必须准确；
- 交付质量：最终清单必须完整、无幻觉、有明确的行动指令。

### 1.2 目标

构建一个基于 WhatsApp 交互的签证顾问 Agent：

1. **像人类顾问一样**走完「建档 → 资格筛查 → 材料收集 → 材料校验 → 交付报告」全流程；
2. **交付结果**：每位客户产出一份结构化的申请就绪报告（逐项材料状态、缺口、风险、下一步）；
3. **知识工程化**（核心目标）：专家顾问的知识以「知识包（Knowledge Package）」的形式沉淀为版本化、可审查、可演进的工程资产，Agent 的行为由知识驱动，而非散落在 prompt 里；
4. **可扩展**：新签证类别、新规则、新渠道、新 LLM 供应商都可低成本接入；
5. **可评估**：用数据集对全流程做回归评测，防止知识演化破坏已有能力。

### 1.3 非目标（避免过度设计）

- 不做真实材料文件的 OCR/视觉校验（预留扩展点，第一版由客户/顾问在对话中确认材料状态）；
- 不接入签证申请官方系统（UKVI），只做「材料准备顾问」；
- 不做多租户 SaaS、不做复杂 RBAC；
- 不做自训练模型；知识演进靠「专家反馈 → 知识包变更」的工程流程，而非微调。

## 2. 设计原则（依据）

参考业界实践，本架构遵循以下原则：

| 原则 | 出处 | 在本项目中的体现 |
| --- | --- | --- |
| 用最简单的可行方案，别把 workflow 升级成 agent | [Anthropic: Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) | 对话主线是**状态机驱动的工作流**，LLM 只负责「自然语言理解 + 决策」，状态与规则由工程代码保证 |
| Augmented LLM：检索 + 工具 + 记忆 | Anthropic 同上 | 知识检索（retriever）、工具调用（记录材料状态）、会话记忆（SQLite case） |
| Agentic loop：模型 → 工具 → 观察 → 再决策 | [OpenAI: A Practical Guide to Building Agents](https://openai.com/business/guides-and-resources/a-practical-guide-to-building-ai-agents/) | AgentCore 的 `generate → execute_tool → loop` 循环，带迭代上限 |
| 尽早建立 evals，可靠性优先 | OpenAI 同上 | eval 数据集与核心功能同步开发，CI 可跑 |
| 状态化对话工具评测 | [ToolSandbox (Apple)](https://machinelearning.apple.com/research/toolsandbox-stateful-conversational-llm-benchmark)、[DICE-BENCH](https://aclanthology.org/2025.findings-acl.1375/) | 评测用例带对话脚本与终态断言，而非单轮问答 |

**架构哲学**：这是一个「知识驱动的对话工作流系统」，不是「自由发挥的通用 agent」。自由度只出现在 LLM 需要的地方（意图理解、话术生成、FAQ 回答），确定性出现在必须正确的地方（材料状态、规则校验、报告生成）。

## 3. 总体架构

```
┌──────────────────────────────────────────────────────────────────┐
│                          通道层 Channel                            │
│  WhatsAppAdapter（Meta Cloud API，可替换/可 mock）                  │
│  CliChannel（本地交互演示） · ScriptedChannel（测试/评测驱动）       │
└──────────────────────────────┬───────────────────────────────────┘
                               │ 规范化消息事件 (contact_id, text, attachments)
┌──────────────────────────────▼───────────────────────────────────┐
│                       编排层 Orchestrator                          │
│  ConversationManager：会话生命周期、消息路由                        │
│  SessionStore（SQLite）：case / profile / 消息 / 材料状态           │
└──────────────────────────────┬───────────────────────────────────┘
                               │ 组装上下文
┌──────────────────────────────▼───────────────────────────────────┐
│                        Agent 核心层                                │
│  AgentCore：agentic loop（generate → execute_tool → loop）         │
│  LLMProvider 抽象：OpenAIProvider（真实）· StubProvider（确定性/测试）│
│  Tools：search_knowledge / update_profile / update_document /      │
│         set_stage / ask_document / finish_report                   │
│  对话状态机：profile → screening → documents → review → delivered  │
└──────────────────────────────┬───────────────────────────────────┘
                               │ 检索/读取知识包
┌──────────────────────────────▼───────────────────────────────────┐
│                        知识层 Knowledge（核心资产）                 │
│  Knowledge Packages（YAML、版本化、review 状态、changelog）         │
│    └─ 签证类别包（eligibility / required_documents / checks / faq）│
│    └─ 文档规则包（跨类别通用规则，如翻译、格式）                     │
│  Retriever：关键词 + 类别过滤检索                                    │
│  专家反馈回路：feedback 记录 → 知识包变更（见 §6）                   │
└──────────────────────────────┬───────────────────────────────────┘
                               │ 读取 case
┌──────────────────────────────▼───────────────────────────────────┐
│                        交付层 Deliverable                          │
│  CaseReport：逐项材料状态 / 校验结果 / 缺口 / 风险 / 下一步          │
│  Renderer：Markdown / HTML                                        │
└──────────────────────────────────────────────────────────────────┘
        ┌──────────────────────────────────────────────┐
        │           评测层 Eval（旁路，不参与运行时）     │
        │  数据集（脚本化对话 + 终态断言）→ Runner → 指标  │
        └──────────────────────────────────────────────┘
```

### 3.1 依赖方向

- 上层依赖下层接口，下层不感知上层；
- `channel` → `orchestrator` → `agent` → `knowledge` / `deliverable`；
- `eval` 只依赖 `orchestrator + channel`（把 agent 当黑盒跑对话脚本），保证评测的是真实链路。

## 4. 核心设计

### 4.1 对话状态机（Deterministic 骨架）

对话被划分为五个阶段，阶段转换由 Agent 决策（`set_stage` 工具）触发，但阶段本身的定义、每个阶段要收集的字段、必须校验的检查项全部来自**知识包**（工程确定，LLM 不可自由发挥）：

| 阶段 | 目的 | 输入（知识驱动） |
| --- | --- | --- |
| `profile` | 建档：签证类别、目的、停留、职业、财务、婚姻/邀请等 | 类别包的 `profile_fields` |
| `screening` | 资格筛查：逐条确认 eligibility 规则 | 类别包的 `eligibility` |
| `documents` | 逐项收集材料并校验 | 类别包的 `required_documents[*].checks` |
| `review` | 汇总确认，处理缺口 | 当前 case 的缺口清单 |
| `delivered` | 交付就绪报告 | `CaseReport` |

会话中可随时回答 FAQ 类问题（不推进状态机），行为像真人顾问「边聊边办」。

### 4.2 Agentic Loop（LLM 自由度边界）

```
用户消息 → 组装 system prompt（注入知识包上下文 + case 快照）
   └─> loop (max 6 轮):
         llm.generate(system, messages, tools)
         ├─ 有 tool_calls → 执行工具 → 结果回填 messages → 继续
         └─ 有最终文本 → 输出回复
```

- **确定性部分**：工具实现（`update_document` 等）直接操作 SQLite case，规则校验逻辑在工具内用代码实现（读取知识包的 checks 定义）。
- **自由部分**：LLM 决定何时调用哪个工具、生成什么话术、如何回答 FAQ。
- **StubProvider**：无 API key 时使用的确定性实现，走同样的工具协议（关键词意图识别 → 查知识包 → 调工具），保证全链路可离线测试、CI 可跑。

### 4.3 通道抽象

```python
class ChannelAdapter(Protocol):
    def send(self, contact_id: str, text: str, media: list[str] | None = None) -> None: ...
```

- **WhatsAppAdapter**：调用 Meta WhatsApp Cloud API（Graph API `POST /{phone_number_id}/messages`），凭据走环境变量；第一版只发文本消息，媒体收发预留 `media` 参数（卡点，见 §7）。
- **CliChannel**：本地终端交互，开发/演示用。
- **ScriptedChannel**：按脚本喂消息并收集回复，测试与评测用。

### 4.4 数据模型（核心实体）

```
Case            — 一次咨询服务（contact_id 维度，含 stage / visa_category / profile）
DocumentItem    — 一份材料的收集与校验状态（status + check 结果字典）
Message         — 对话历史（role / text / ts / attachments）
KnowledgePackage— 知识包（schema_version / id / version / review_status / changelog /
                   eligibility / required_documents / faq / risk_flags）
```

状态枚举：
- 材料状态：`pending → collected → invalid → validated`
- 知识包审查状态：`draft → reviewed → deprecated`

## 5. 交付物引擎

`CaseReport` 由 case + 知识包确定性生成（不经过 LLM，保证报告结构稳定可断言）：

- 客户画像摘要（profile）
- 材料清单表格：每项材料的状态、校验结果（逐 check ✓/✗/待确认）、说明
- 缺口清单（gap list）：缺失材料、校验失败项，附带 `next_step` 行动指令
- 风险提示（risk_flags 命中项）
- 下一阶段指引

输出 Markdown，可选渲染 HTML；按 `case_id` 落盘到 `output/`。这就是「交付结果」的工程化产物——可存档、可复查、可被 eval 断言。

## 6. 知识工程化沉淀（核心目标）

> 详细设计见 [knowledge-engineering.md](knowledge-engineering.md)。此处给出架构层面的关键决策。

1. **知识即代码（Knowledge as Code）**：所有专家知识以 YAML 知识包存放于 `knowledge/`，有 `schema_version`、语义版本、`review_status`、`changelog`。知识变更走 git 评审流程（PR → review → merge），天然可追溯、可回滚。
2. **行为由知识驱动**：agent 的 system prompt 只含「角色 + 流程规则 + 工具说明」，**所有领域规则（材料、校验、FAQ）在运行时从知识包检索注入**。改知识包 = 改行为，无需改代码。
3. **校验项是知识的最小单元**：每条 `check` 自带 `ask`（顾问话术）与 `fail_hint`（失败时的补救指引），这是把顾问的「经验话术」工程化的落点。
4. **专家反馈回路（知识飞轮）**：
   - 运行时把「case + 对话 + 报告」沉淀为反馈记录（`knowledge/feedback/*.yaml`）；
   - 顾问审查后填写纠正意见（专家判断 → 建议的知识变更）；
   - `ukva-cli ingest-feedback` 将反馈转成知识包变更（新增 FAQ / 修正规则 / 版本 bump），变更再次走 git 评审；
   - 变更后跑 eval 回归，防止知识演化破坏已有流程。
5. **版本与兼容**：知识包版本号独立于代码版本；加载器校验 `schema_version`，未来 schema 升级走迁移函数。

## 7. 已知卡点与绕过策略

| 卡点 | 当前处理 | 后续解锁 |
| --- | --- | --- |
| WhatsApp 真实收发（需 Meta Business 账号、phone number、webhook 公网回调） | WhatsAppAdapter 已实现 Graph API 调用逻辑，默认走 mock/日志模式；本地用 CLI 与 Scripted 通道验证全流程 | 配置 `WHATSAPP_TOKEN` 等环境变量即可启用 |
| 真实文件上传与 OCR 校验 | 第一版由客户/顾问在对话中确认材料状态（`update_document`） | channel.media 参数已预留；接入文件存储 + 视觉模型 |
| LLM API key | StubProvider 确定性实现保证全链路可跑、可测 | `OPENAI_API_KEY` 存在时自动切换 OpenAIProvider |
| 英国官方规则持续变化 | 知识包 `last_reviewed` + 反馈回路推动定期复审 | 订阅 gov.uk 变更源，变更进入知识包评审 |

## 8. 可扩展性规划

- **新签证类别**：新增一个知识包 YAML（如 `spouse_visa.yaml`）→ 注册进 `_index.yaml` → 自动获得完整流程能力；
- **新渠道**：实现 `ChannelAdapter` 协议即可（Telegram/网页/邮件）；
- **新 LLM**：实现 `LLMProvider` 协议（OpenAI 兼容协议，任何兼容端点可直接用）；
- **新规则类型**：扩展知识包 schema（带迁移函数）；
- **人工接管**：`review` 阶段支持转人工顾问（预留 `human_handoff` 标记）；
- **规模化**：SessionStore 已按 contact 维度建索引，可平滑换 Postgres（SQL 层薄）。

## 9. 仓库结构

```
uk-visa-agent/
├── docs/                      # 架构与流程文档（本目录）
│   ├── architecture.md        # 本文档
│   ├── knowledge-engineering.md
│   └── eval.md
├── src/ukvisa_agent/
│   ├── models.py              # 领域模型（dataclass + 枚举）
│   ├── knowledge/             # 知识包加载 / schema / 检索
│   ├── llm/                   # LLMProvider 抽象 + OpenAI/Stub 实现
│   ├── agent/                 # AgentCore / prompts / tools / 状态机
│   ├── orchestrator/          # ConversationManager / SessionStore
│   ├── channel/               # ChannelAdapter + WhatsApp/CLI/Scripted
│   ├── deliverable/           # CaseReport / 渲染
│   ├── eval/                  # 数据集 / runner / 指标
│   └── app.py                 # FastAPI webhook 服务
├── knowledge/                 # 知识包（专家可编辑的工程资产）
│   ├── _index.yaml
│   ├── standard_visitor.yaml
│   ├── skilled_worker.yaml
│   ├── student_visa.yaml
│   ├── spouse_visa.yaml
│   ├── document_rules.yaml    # 跨类别通用文档规则
│   └── feedback/              # 专家反馈记录（知识飞轮输入）
├── data/eval/                 # 评测数据集
├── tests/                     # 单元 + 集成测试
└── pyproject.toml             # 入口：ukva-cli（对话/知识飞轮）· ukva-server · ukva-eval
```
