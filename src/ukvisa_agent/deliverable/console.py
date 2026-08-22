# ruff: noqa: E501  —— 本文件含 HTML 模板字符串，行长为内容属性
"""客服控制台：本地交互前端的数据组装与页面渲染。

展示：当前顾客问题核心、当前阶段、待匹配信息（缺口材料/未过校验），
并提供专家随时介入（转人工）入口。数据全部来自 case + 知识包，无额外存储。
"""

from __future__ import annotations

from typing import Any

from ..knowledge.loader import KnowledgeBase
from ..models import Case
from .progress import build_progress

STAGE_ORDER = ["profile", "screening", "documents", "review", "delivered"]


def case_summaries(cases: list[Case], kb: KnowledgeBase) -> list[dict[str, Any]]:
    """列表视图：活跃 case 摘要（contact、类别、阶段、转人工、更新时间）。"""
    out = []
    for case in cases:
        progress = build_progress(case, kb)
        out.append(
            {
                "contact_id": case.contact_id,
                "channel": case.channel,
                "case_id": case.case_id,
                "category": progress["category"]["name"],
                "stage_id": progress["stage"]["id"],
                "stage_label": next(
                    (s["label"] for s in progress["stages"] if s["id"] == progress["stage"]["id"]), ""
                ),
                "docs_validated": progress["summary"]["docs_validated"],
                "docs_total": progress["summary"]["docs_total"],
                "gaps": progress["summary"]["gaps"],
                "human_handoff": case.human_handoff,
                "updated_at": case.updated_at,
                "last_user_msg": _last_user_message(case),
            }
        )
    return out


def console_detail(case: Case, kb: KnowledgeBase) -> dict[str, Any]:
    """单 case 详情：对话流 + 进度 + 待匹配信息 + 问题核心。"""
    progress = build_progress(case, kb)
    messages = [
        {"role": m.role.value, "text": m.text, "ts": m.ts} for m in case.messages[-50:]
    ]
    # 待匹配信息：缺口材料 + 未通过的校验项
    pending_docs = []
    for d in progress["documents"]:
        if d["required"] and d["status"] != "validated":
            failed_checks = [c for c in d["checks"] if c["passed"] is False]
            pending_docs.append(
                {
                    "doc_id": d["doc_id"],
                    "name": d["name"],
                    "status": d["status"],
                    "mark": d["mark"],
                    "failed_checks": [c["check_id"] for c in failed_checks],
                }
            )
    return {
        "contact_id": case.contact_id,
        "case_id": case.case_id,
        "human_handoff": case.human_handoff,
        "question_core": _last_user_message(case),  # 当前问题核心 = 最近一条客户消息
        "stage": progress["stage"],
        "stages": progress["stages"],
        "category": progress["category"],
        "summary": progress["summary"],
        "documents": progress["documents"],
        "pending_docs": pending_docs,
        "messages": messages,
    }


def _last_user_message(case: Case) -> str:
    for m in reversed(case.messages):
        if m.role.value == "user":
            return m.text
    return ""


def render_console_page() -> str:
    """控制台页面（单 HTML，原生 JS 轮询 + 转人工按钮）。"""
    return """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>UK Visa 客服控制台</title>
<style>
body{font-family:-apple-system,'PingFang SC',sans-serif;margin:0;background:#f5f6f8;color:#333}
header{background:#1f2937;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{font-size:18px;margin:0}
#layout{display:flex;gap:16px;padding:16px 24px;align-items:flex-start}
#cases{width:340px;flex-shrink:0}
#detail{flex:1;min-width:0}
.card{background:#fff;border-radius:10px;box-shadow:0 1px 3px rgba(0,0,0,.08);padding:16px;margin-bottom:12px}
.case-item{cursor:pointer;border-left:4px solid transparent;padding:10px 12px;border-radius:8px;transition:.15s}
.case-item:hover{background:#f0f4ff}
.case-item.active{border-left-color:#3b82f6;background:#eff6ff}
.case-item .meta{font-size:12px;color:#666;margin-top:4px}
.badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;margin-left:6px}
.badge.handoff{background:#fee2e2;color:#b91c1c}
.badge.gap{background:#fef3c7;color:#92400e}
.badge.done{background:#dcfce7;color:#166534}
.stage-bar{display:flex;gap:6px;margin:10px 0;flex-wrap:wrap}
.stage-box{border:2px solid #d1d5db;border-radius:8px;padding:6px 10px;font-size:13px;background:#f9fafb;color:#9ca3af}
.stage-box.done{border-color:#4caf50;background:#e8f5e9;color:#2e7d32}
.stage-box.current{border-color:#ff9800;background:#fff3e0;color:#e65100;font-weight:600}
#chat{max-height:420px;overflow-y:auto;background:#f9fafb;border-radius:8px;padding:12px}
.msg{margin:8px 0;padding:8px 12px;border-radius:10px;max-width:85%;font-size:14px;white-space:pre-wrap}
.msg.user{margin-left:auto;background:#3b82f6;color:#fff}
.msg.assistant{background:#e5e7eb}
.pending-item{display:flex;align-items:center;gap:8px;padding:6px 0;font-size:14px}
.pending-item .status{font-size:12px;padding:2px 6px;border-radius:6px}
button{background:#ef4444;color:#fff;border:0;border-radius:8px;padding:8px 16px;cursor:pointer;font-size:14px}
button:disabled{background:#fca5a5;cursor:not-allowed}
button.secondary{background:#6b7280}
h2{font-size:16px;margin:0 0 10px}
.empty{color:#9ca3af;text-align:center;padding:30px}
#thinking{color:#2563eb;font-size:13px;margin:6px 0;display:none}
</style></head><body>
<header><h1>🛎️ UK Visa 客服控制台</h1><span id="clock" style="font-size:12px"></span> <span id="engine" style="font-size:12px;color:#93c5fd"></span></header>
<div id="layout">
  <div id="cases" class="card"><h2>客户列表</h2><div id="case-list"><div class="empty">加载中…</div></div></div>
  <div id="detail"><div class="empty" style="padding:60px">← 从左侧选择一个客户查看办理进度</div></div>
</div>
<script>
let current = null;
const $ = (id) => document.getElementById(id);
const esc = (s) => { const d=document.createElement('div'); d.textContent=s??''; return d.innerHTML; };

async function loadCases(keepSelection) {
  const res = await fetch('/api/console/cases');
  const data = await res.json();
  $('engine').textContent = data.provider === 'stub' ? '引擎: 确定性(stub) ✅' : '引擎: ' + (data.provider||'?') + ' (LLM，工具调用可能不稳定)';
  const list = $('case-list');
  if (!data.cases.length) { list.innerHTML = '<div class="empty">暂无客户</div>'; return; }
  list.innerHTML = data.cases.map(c => `
    <div class="case-item ${c.contact_id===current?'active':''}" onclick="openCase('${esc(c.contact_id)}')">
      <b>${esc(c.contact_id)}</b>
      ${c.human_handoff?'<span class="badge handoff">👨‍⚖️已转人工</span>':''}
      ${c.gaps>0?'<span class="badge gap">缺'+c.gaps+'</span>':''}
      ${c.gaps===0&&c.stage_id==='delivered'?'<span class="badge done">✅已交付</span>':''}
      <div class="meta">${esc(c.category||'未选择')} · ${esc(c.stage_label)} · 材料 ${c.docs_validated}/${c.docs_total}</div>
      <div class="meta">最近: ${esc((c.last_user_msg||'').slice(0,40))}</div>
    </div>`).join('');
  if (current) openCase(current, true);
}

async function openCase(contact, silent) {
  current = contact;
  const res = await fetch('/api/console/'+encodeURIComponent(contact));
  const d = await res.json();
  if (!d.detail) { $('detail').innerHTML = '<div class="empty">未找到该客户</div>'; return; }
  const p = d.detail;
  const stageBoxes = p.stages.map(s => {
    const mark = s.status==='current' ? '▶ ' : (s.status==='done' ? '✅ ' : '');
    return '<div class="stage-box ' + s.status + '">' + mark + esc(s.label) + '</div>';
  }).join('');
  const chat = p.messages.map(m =>
    `<div class="msg ${m.role}">${esc(m.text)}</div>`).join('') || '<div class="empty">暂无对话</div>';
  const pending = p.pending_docs.length ? p.pending_docs.map(dd => `
    <div class="pending-item">${dd.mark} <b>${esc(dd.name)}</b>
      <span class="status" style="background:${dd.status==='invalid'?'#fee2e2;color:#b91c1c':'#fef3c7;color:#92400e'}">${dd.status==='invalid'?'不合格需重做':'待提供'}</span>
      ${dd.failed_checks.length?`<span style="font-size:12px;color:#b91c1c">未过: ${dd.failed_checks.map(esc).join(', ')}</span>`:''}
    </div>`).join('') : '<div style="color:#166534">' + esc(p.status_label||'🎉 必填材料已齐') + '</div>';
  $('detail').innerHTML = `
    <div class="card"><h2>${esc(p.category.name||'未选择类别')} · ${esc(p.contact_id)}</h2>
      <div class="stage-bar">${stageBoxes}</div>
      <div style="font-size:13px;color:#666">材料 ${p.summary.docs_validated}/${p.summary.docs_total} 校验通过 · 校验项 ${p.summary.checks_passed}/${p.summary.checks_total}${p.human_handoff?' · <span style="color:#b91c1c">👨‍⚖️已转人工</span>':''}</div>
    </div>
    <div class="card"><h2>🧭 当前问题核心</h2><div style="background:#eff6ff;border-radius:8px;padding:10px 12px">${esc(p.question_core||'（客户尚未发送消息）')}</div></div>
    <div class="card"><h2>📋 待匹配信息（缺口）</h2>${pending}</div>
    <div class="card"><h2>💬 对话流</h2><div id="chat">${chat}</div></div>
    <div class="card">
      <button id="handoff-btn" ${p.human_handoff?'disabled':''} onclick="handoff('${esc(p.contact_id)}')">${p.human_handoff?'已转人工':'👨‍⚖️ 转人工介入'}</button>
      <span style="font-size:12px;color:#666;margin-left:10px">转人工后：会话标记待人工跟进，进度与对话完整保留</span>
    </div>`;
  $('detail').scrollTop = 0;
  if (!silent) $('chat')?.scrollTo(0, $('chat').scrollHeight);
}

async function handoff(contact) {
  const btn = $('handoff-btn'); btn.disabled = true; btn.textContent = '处理中…';
  await fetch('/api/console/'+encodeURIComponent(contact)+'/handoff', {method:'POST'});
  btn.textContent = '✅ 已转人工'; btn.disabled = true;
  loadCases(true);
}

async function refresh() {
  $('clock').textContent = new Date().toLocaleTimeString();
  await loadCases();
  if (current) await openCase(current, true);
}
setInterval(refresh, 3000);
refresh();
</script></body></html>"""
