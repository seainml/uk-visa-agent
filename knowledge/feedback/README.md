# 专家反馈记录（知识飞轮输入）

本目录存放**真实对话的专家反馈记录**，是知识工程化沉淀（见 `docs/knowledge-engineering.md` §5）的输入资产。

## 流程

```bash
# 1. 会话结束（delivered）后，导出 case 为反馈模板（含对话原文摘录 + 报告摘录）
uv run ukva-cli export-feedback --case <case_id> --db data/sessions.db

# 2. 专家审查并填写：severity / root_cause / corrections
#    corrections 支持两种类型：
#      - faq_add:   {type: faq_add, q: ..., a: ..., keywords: [...]}
#      - check_fix: {type: check_fix, doc_id, check_id, field: ask|fail_hint|label, value}

# 3. 生成知识包变更（dry-run 预览）
uv run ukva-cli ingest-feedback --file knowledge/feedback/<case_id>.yaml

# 4. 确认后应用（自动 bump 版本 + changelog，反馈标记 applied）
uv run ukva-cli ingest-feedback --file knowledge/feedback/<case_id>.yaml --apply

# 5. 走 git PR 评审 → merge → 跑 eval 回归（uv run ukva-eval）
```

## 记录格式

```yaml
schema_version: 1
case_id: case-xxx
category: standard_visitor
severity: info_missing        # info_missing | rule_error | wording
root_cause: ""                # 专家填写：根因，避免只治标
excerpt: "..."                # 对话原文摘录（导出时自动生成）
report: "..."                 # 报告摘录（导出时自动生成）
status: open                  # open | applied
author: ""                    # 审查专家
corrections: []               # 知识变更建议
```

## 治理要求

- 每个反馈记录是**原始证据**，知识包是**结论**，两者一一对应可追溯；
- `ingest-feedback` 是**建议生成器**而非自动改写器：dry-run 预览 → 人工确认 → apply；
- 知识包变更必须通过 `ukva-eval` 回归后才可合入。
