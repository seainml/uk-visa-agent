# 知识工程化沉淀设计

> 版本：v1.0（2025-08）· 关联：[架构设计](architecture.md)

## 1. 目标

这个系统的核心目标不是「做一个能聊天的 bot」，而是**把专家顾问的知识逐步沉淀为可演进、可审计、可回归的工程化过程**。本文定义知识如何建模、如何进入系统、如何被审查、如何演化。

## 2. 知识分层模型

```
┌──────────────────────────────────────────────────────────┐
│ L3 反馈层：专家对真实对话/报告的纠正（feedback 记录）        │
├──────────────────────────────────────────────────────────┤
│ L2 知识包层：签证类别包 / 跨类别文档规则包 / FAQ            │
│   （YAML + 语义版本 + review_status + changelog）          │
├──────────────────────────────────────────────────────────┤
│ L1 元数据层：schema_version、索引（_index.yaml）、加载器     │
├──────────────────────────────────────────────────────────┤
│ L0 运行时：Case / DocumentItem / CheckResult（实例数据）    │
└──────────────────────────────────────────────────────────┘
```

- L2 是**专家直接编辑的工程资产**，走 git 评审；
- L3 是 L2 的演化输入，顾问在系统外审查对话、在系统内提交反馈；
- L0 是运行时实例，绝不与知识定义混淆。

## 3. 知识包 Schema（L2）

```yaml
schema_version: 1
id: standard_visitor            # 稳定 id，被 case 引用
name: 标准访客签证
version: 1.2.0                  # 语义化版本
last_reviewed: 2025-01-15
review_status: reviewed         # draft | reviewed | deprecated
changelog:                      # 每条变更留痕（审计要求）
  - version: 1.2.0
    date: 2025-01-15
    change: "..."
    author: "..."
profile_fields:                 # 建档阶段收集的字段（含话术）
  - id: purpose
    ask: "您去英国的主要目的是？"
  - id: duration
    ask: "计划停留多久？"
eligibility:                    # 资格筛查规则
  - id: el-01
    question: "计划停留时长"
    accept: "不超过 6 个月"
    fail_hint: "超过 6 个月需考虑其他签证类型"
required_documents:             # 核心：材料清单
  - id: doc-finance
    name: 资金证明
    type: bank_statement
    required: true
    checks:                     # 校验项 = 顾问经验的最小工程化单元
      - id: chk-f1
        label: 31 天内出具
        ask: "银行流水是否在最近 31 天内出具？"
        fail_hint: "请重新去银行打印最新流水"
      - id: chk-f2
        label: 余额充足
        ask: "账户余额是否足以覆盖行程花费？"
        fail_hint: "建议补充定期存款或担保信"
faq:
  - q: "出签要多久"
    a: "标准访客签证通常 3 周内出结果，可付费加急。"
    keywords: [processing, 出签, 时间, 多久]
risk_flags:                     # 顾问的「直觉」显式化
  - id: rf-01
    condition: "首次申请且无出境记录"
    note: "建议提供在职证明与更多资产证明"
```

**设计要点**：

1. **一条 check = 一句顾问话术 + 一条失败补救**。这是把「顾问经验」落到工程里的最小可审查单元：专家审知识包时，审的就是这些话术与规则。
2. **knowledge as code**：知识包是文本文件，进 git，评审 = PR review，历史 = git log，回滚 = revert。
3. **行为绑定**：agent 的运行时行为由知识包驱动（见架构 §4），知识包错了行为就错了——所以知识包必须有 `review_status` 与 `last_reviewed` 防呆。

## 4. 跨类别通用规则

`document_rules.yaml` 放所有类别共享的规则（避免重复）：

- 翻译要求：非英文材料需正规翻译件并附译者声明；
- 文件格式：PDF/JPG，单文件 ≤ 5MB；
- 真实性：提供虚假材料将导致拒签并影响后续申请；
- 财务通则：流水需体现稳定收入与结余，避免临期大额入账。

类别包内的 `checks` 通过 `ref: document_rules#rule-id` 引用通用规则，或用本地覆盖。加载器负责解析引用。

## 5. 专家反馈回路（知识飞轮）

```
真实对话/报告（会话结束后手动导出，`ukva-cli export-feedback`）
        │  ukva-cli export-feedback --case <case_id> --db data/sessions.db
        ▼
feedback 记录（knowledge/feedback/<case_id>.yaml）
        │  顾问审查并填写 correction
        ▼
ukva-cli ingest-feedback --file <feedback_file> --apply
        │  工具解析 correction：
        │    - 新增/修正 FAQ 条目
        │    - 修正 check 的 ask/fail_hint
        │    - 修正 eligibility / risk_flags
        │    - 自动 bump 知识包版本 + 写 changelog
        ▼
知识包变更 → git PR → 专家 review → merge
        ▼
eval 回归（ukva-eval）→ 通过 → 知识库新版本生效
```

**闭环保障**：

- 反馈记录是**原始证据**（对话摘录 + 顾问纠正），知识包是**结论**，两者一一对应可追溯；
- 每个反馈记录需填写 `severity`（信息缺失 / 规则错误 / 话术不当）与 `root_cause`，防止只治标不治本；
- `ingest-feedback` 是**建议生成器**而非自动改写器：它产出知识包 diff 供顾问确认，避免 AI 单方面改知识；
- 知识包变更必须过 eval，未过回归的变更不允许合入。

## 6. 知识治理清单（防呆）

| 检查 | 机制 |
| --- | --- |
| 知识包版本唯一 | 加载器校验 version + changelog 一致性 |
| 过期知识提醒 | `last_reviewed` 超过 180 天 → CI 警告 |
| 类别包引用完整性 | 加载器校验 ref 指向存在 |
| 校验项 id 唯一 | 加载器校验全局唯一 |
| 知识变更可审计 | changelog 必填 author/date/change |
| 反馈必闭环 | `ukva-cli audit-feedback` 列出未应用（status: open）的反馈 |

## 7. 运行时可观测（支撑知识沉淀）

- 每条消息、每次工具调用、每个 check 结果都写入 case 记录；
- 会话结束（`delivered`）自动导出 `output/<case_id>/` 下：对话原文、报告、知识包版本快照；
- 这保证「顾问审查的是什么」和「系统当时依据什么知识」完全可复现。

## 8. 官方来源（gov.uk）参考库与更新策略

- **来源即条款**：每个知识包声明 `sources`（gov.uk 官方页面），规则内容以官网为准；知识包版本 bump 时必须核对并更新 `retrieved_at`。
- **复审周期**：每条来源默认 90 天复审一次（`review_interval_days` 可调）；
- **审计命令**：`uv run ukva-cli audit-official-sources` 列出到期来源（🔴），并提示核对官网后更新知识包；
- **加载防护**：loader 在加载时对超期来源发出警告（不阻断，作为 CI 提醒）；
- **变更流程**：核对官网发现规则变化 → 修改知识包 → bump 版本 + changelog 注明变更来源与日期 → PR 评审 → eval 回归。

## 9. 与通用 agent 实践的差异（为什么这样设计）


通用 agent 把知识塞进 prompt 或靠 RAG 自由发挥；本系统要求：

- 知识**结构化**（YAML schema 而非自由文本），因为要断言、要 diff、要评审；
- 知识**版本化**，因为这是「持续沉淀」而非一次性注入；
- 知识**驱动状态机**，保证 100% 会话都走完整流程（材料不会漏），这是顾问服务的底线质量；
- LLM 的灵活性只用于自然语言理解与话术，不用于规则本身。
