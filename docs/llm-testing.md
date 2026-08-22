# 真实 LLM（DeepSeek）接入与实测报告

> 测试日期：2026-08-21 · 模型：`deepseek-chat` · 端点：https://api.deepseek.com

## 1. 配置接入（已完成）

LLM 与 WhatsApp 信息通过 `config.yaml` 配置（优先级：默认值 < 配置文件 < 环境变量）：

```yaml
llm:
  provider: deepseek      # stub | openai | deepseek | 任意 OpenAI 兼容端点
  api_key: "sk-..."
  base_url: "https://api.deepseek.com"
  model: "deepseek-chat"
```

- `config.example.yaml` 为模板（无密钥）；`config.yaml` 已被 `.gitignore` 排除；
- 服务/CLI/评测均支持 `--config` 参数；
- 密钥脱敏视图 `cfg.mask()` 用于日志展示。

## 2. 实测结论

### ✅ 通过项

| 项目 | 结果 |
| --- | --- |
| API 连通性 | 正常（OpenAI 兼容协议） |
| 单轮工具调用 | 正常：`select_category` / `update_profile` 等能正确返回 |
| 自然语言对话 | 正常：像人类顾问一样引导客户（见下方对话摘录） |
| 完整对话到交付 | 偶发可达：LLM 交互模式曾完整走完建档→筛查→材料→交付（35 轮） |

### ❌ 未通过项（模型能力边界）

| 项目 | 现象 |
| --- | --- |
| 多轮工具协议一致性 | 不稳定：部分轮次只聊天不调用工具，声称"已记录"但状态未更新 |
| 工具调用循环 | 偶发反复调用同一工具（如 select_category），已加工具循环保护（连续 3 次相同调用强制出文本） |
| 复杂 system prompt 下工具可靠性 | 明显下降；已通过「知识上下文放 prompt 末尾」缓解（实测 F 顺序可恢复首轮工具调用） |

**根因**：`deepseek-chat` 在长 system prompt + 多轮历史下，function calling 可靠性不足以驱动确定性材料协议（工具调用是**状态更新的唯一通道**）。这不是代码 bug，是模型能力限制。

### 证据

- 完整交互回放：`output/eval/<run>/standard_visitor_happy.transcript.md`（LLM 交互模式）；
- prompt 顺序二分实验：知识上下文放中间（B/D）工具调用失效，放末尾（F）恢复；
- 对话摘录（交互模式，DeepSeek 模拟客户）：

```
顾问：好的，第二项校验通过。 → 好的，三项校验都通过了，您的资金证明合格。
顾问：好的，您有在职证明，我为您记录。 → 好的，两项校验都通过了，您的在职证明合格。
顾问：好的，那我为您汇总确认所有材料。 → 好的，您确认无误，我来为您生成申请就绪报告。
```

## 3. 评测模式说明

| 模式 | 触发 | 断言 |
| --- | --- | --- |
| strict（脚本化） | provider=stub | 逐轮关键词 + 画像精确值 + 终态材料/校验/报告 |
| relaxed（脚本化） | provider=LLM，无 persona | 结果导向：阶段/材料/校验/报告（跳过画像与逐轮） |
| **LLM 交互模式** | provider=LLM + 用例带 persona | agent-to-agent：LLM 模拟客户（`eval/llm_user.py`），断言终态 |

## 4. 建议

1. **生产环境**：LLM 路径建议使用 function calling 更强的模型（如 gpt-4o-mini 或 Claude），`config.yaml` 换 provider 即可；
2. **当前默认**：`provider: stub` 为确定性可测路径（CI/eval 100%），保证服务质量底线；
3. **继续演进**：工具结果消息给出"下一步指引"（如 select_category 幂等提示）可缓解循环；后续可引入结构化输出（JSON schema）约束 LLM 决策。

## 5. 2026-08-22 追加修复与复测

针对用户实测反馈（学生签证会话：CAS 记录后无下文；9 月入境春季开学未识别风险）：

### 已实施的工程缓解（均有回归测试）

1. **主动推进纪律（prompt）**：新增【主动推进】章节——每轮必须推进（先调工具记录再问下一个问题）、
   禁止"我记录一下"而无工具调用、回复以问题结尾。
2. **纠偏兜底（AgentCore）**：检测到回复声称"记录/登记"但本轮无工具调用且状态未变化时，
   自动附加纠偏提示重试一次（`test_correction_guard_retries_when_claiming_record` 验证）。
3. **工具结果携带下一步指令**：幂等 `select_category` 等工具返回当前阶段的具体下一步
   （含字段名与问题原文），实测 DeepSeek 从"只重复 select_category"改善为"调用
   update_profile 记录 CAS 并提问正确的下一字段"。
4. **入境时间风险知识化**：student 知识包新增 `st-entry-date` / `st-term-start` 建档字段、
   `el-st-06` 入境合规资格规则、`rf-st-05` 入境间隔风险 + 报告日期启发式
   （`student_visa_entry_gap` eval 用例：9 月入境春季开学 → 资格未通过 + 报告含风险文案）。

### 复测结论

- 纠偏/知识路径（stub）100% 可复现：学生 9 月入境春季开学被系统性识别并写入报告；
- DeepSeek 在"下一步指令"提示下开始正确调用 update_profile（此前从不调用），
  但多轮工具协议仍不稳定（字段映射偶有错位），**生产建议不变：LLM 路径用更强
  function-calling 模型，确定性保障走 stub**。

## 6. 2026-08-22 架构升级：Hybrid Provider（根治"卡在某一步"）

### 问题
deepseek-chat 在复杂 system prompt + 多轮历史下 function calling 不稳定，
纯 LLM 驱动工具路径反复出现「选择签证类型后无下文」「说而不做」，
多次 prompt 强化仅部分缓解。

### 方案（架构级）
新增 `llm/hybrid_provider.py`：**确定性 stub 状态机负责决策与推进，
LLM 只做话术润色**，不再参与状态决策、不调用业务工具。

```
用户消息 → stub.decide_text()   # 确定性推进：记录/提问/阶段转换（内部执行工具）
        → LLM 润色草稿          # 自然话术（失败/泄漏元评论则回退草稿）
        → 输出
```

- 推进由状态机保证：建档字段顺序、资格规则、材料校验、阶段转换**不可能卡住**；
- 润色约束：保留关键信息与草稿末尾问题（`_ensure_trailing_question` 兜底）；
- 泄漏防护：润色出现"润色/草稿/根据您的要求"等元评论 → 回退草稿原文。

### 复测结论（DeepSeek）
- 用户场景：选类别 → 建档逐字段推进，每轮记录 + 提问，话术自然；
- 全量 eval（真实 LLM 模式）：**10/10 通过**（含 agent-to-agent 交互用例），
  与此前纯 LLM 路径基本全失败形成对比；
- 生产建议更新：LLM 引擎默认走 Hybrid，无需再依赖模型工具调用可靠性。
