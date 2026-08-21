# 评估方法论（Eval）

> 版本：v1.0（2025-08）· 关联：[架构设计](architecture.md)

## 1. 目标

本系统是「知识驱动的工作流」，评估必须回答两类问题：

1. **流程正确性**：给定一位客户（画像 + 对话脚本），agent 是否走完流程、是否把每份材料引导到位（材料不漏、状态不错）？
2. **知识正确性**：知识包变更后，既有能力是否被破坏？（回归）

评测把 agent 当**黑盒**：通过 ScriptedChannel 按脚本喂消息，断言最终 Case + 报告。这与 ToolSandbox / DICE-BENCH 的「状态化多轮对话评测」思路一致，但断言对象是本系统的领域产物（case 状态、报告内容）。

## 2. 数据集格式

```yaml
id: standard_visitor_finance_gap        # 用例 id
category: standard_visitor              # 目标签证类别
profile: {}                             # 可选：预置画像（跳过建档）
description: "资金流水过旧，顾问应指出并引导重打"
script:                                 # 对话脚本（用户侧）
  - user: "我想去英国旅游两周"
    expect:                             # 每轮的软断言（可选）
      contains: ["目的", "停留"]
final_expect:                           # 终态硬断言（核心）
  stage: delivered
  documents:                            # doc_id -> 期望状态
    doc-passport: validated
    doc-finance: validated
  checks:                               # check_id -> 期望结果
    chk-f1: false                       # 关键：流水过旧被识别
  report_contains: ["资金证明", "缺口", "重打"]   # 报告内容断言
  report_not_contains: ["配偶"]          # 不得幻觉出不相关材料
```

## 3. 指标

| 指标 | 定义 | 说明 |
| --- | --- | --- |
| 流程完成率 | 达到期望 `stage` 的用例占比 | 是否走完流程 |
| 材料召回率 | 期望 validated 的材料中实际 validated 的比例 | 材料不漏 |
| 状态准确率 | 期望状态与实际状态一致的材料占比（含 invalid/pending） | 状态不错 |
| 校验识别率 | 期望 check 结果与实际一致的占比 | 规则校验是否命中 |
| 幻觉率 | 报告中出现类别包外材料/断言的比例 | 知识约束是否生效 |
| 轮次断言命中率 | 含 expect.contains 软断言的轮次中全部命中的占比 | 话术/FAQ 内容覆盖 |

## 4. 运行方式

```bash
# 全量跑（stub 确定性模式，无 key 可跑）
uv run ukva-eval --provider stub
# 用真实 LLM 跑（脚本化 + 结果导向断言）
uv run ukva-eval --config config.yaml
# LLM 交互模式（LLM 模拟客户，agent-to-agent）：用例带 persona 字段时自动启用
uv run ukva-eval --case standard_visitor_happy --config config.yaml
# 单用例（stub）
uv run ukva-eval --case standard_visitor_finance_gap --provider stub
```

说明：
- `persona`（数据集可选字段）：LLM 模拟客户的背景画像，用于 agent-to-agent 评测；
- `human_handoff`（终态断言）：校验客户是否被转人工（`standard_visitor_human_handoff` 用例）；
- DeepSeek 实测结论与限制见 [llm-testing.md](llm-testing.md)。

输出：`output/eval/<run_id>/` 下每个用例的对话回放 + 断言明细 + 指标汇总（JSON + Markdown）。

## 5. 数据集维护

- 每个签证类别至少 1 个「happy path」用例；关键校验路径至少 1 个「缺陷用例」（材料/规则问题，验证校验能力）；
- 当前数据集：standard_visitor（happy ×1、财务缺陷、FAQ/进度混合）、student（happy、资金缺陷）、skilled_worker（happy）、spouse（happy）；
- 知识包变更触发全量回归（`ukva-eval`），失败即阻止合入；
- 真实对话中暴露的问题 → 转成 eval 用例（防回归），与知识反馈回路配合。

## 6. 已知边界

- 评测基于脚本化用户输入，不覆盖真实用户的多变表述（Stub 与 OpenAI 双跑可部分覆盖）；
- 无人工评分环节；话术质量通过 `contains` 软断言粗检，深度话术评测留待人工抽样。
