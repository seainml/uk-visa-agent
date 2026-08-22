# ruff: noqa: E501  —— 本文件含 HTML 模板字符串，行长为内容属性
"""客户自助页面（/app）：不依赖 WhatsApp 的网页咨询 + 进度可见。

- 左侧：与顾问的网页聊天（POST /api/messages，channel=web）
- 右侧：办理进度（类别-阶段-材料状态）+ 一键转人工
- 客户身份由浏览器 localStorage 生成 UUID（无需登录，demo 级设计）
"""

from __future__ import annotations

APP_PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>UK Visa 在线咨询</title>
<style>
body{font-family:-apple-system,'PingFang SC',sans-serif;margin:0;background:#f5f6f8;color:#333}
header{background:#1f2937;color:#fff;padding:14px 24px;display:flex;justify-content:space-between;align-items:center}
header h1{font-size:18px;margin:0}
#layout{display:flex;gap:16px;padding:16px 24px;align-items:flex-start}
#chat-card{flex:1;min-width:0}
#side{width:340px;flex-shrink:0}
.card{background:#fff;border-radius:10px;box-shadow:0 1px 3px rgba(0,0,0,.08);padding:16px;margin-bottom:12px}
#chat{height:440px;overflow-y:auto;background:#f9fafb;border-radius:8px;padding:12px;display:flex;flex-direction:column}
.msg{margin:6px 0;padding:8px 12px;border-radius:10px;max-width:80%;font-size:14px;white-space:pre-wrap}
.msg.user{align-self:flex-end;background:#3b82f6;color:#fff}
.msg.assistant{align-self:flex-start;background:#e5e7eb}
#input-row{display:flex;gap:8px;margin-top:10px}
#input{flex:1;padding:10px;border:1px solid #d1d5db;border-radius:8px;font-size:14px}
button{background:#2563eb;color:#fff;border:0;border-radius:8px;padding:10px 18px;cursor:pointer;font-size:14px}
button.handoff{background:#ef4444}
button:disabled{background:#9ca3af;cursor:not-allowed}
.stage-bar{display:flex;gap:4px;flex-wrap:wrap;margin:8px 0}
.stage-box{border:2px solid #d1d5db;border-radius:8px;padding:4px 8px;font-size:12px;background:#f9fafb;color:#9ca3af}
.stage-box.done{border-color:#4caf50;background:#e8f5e9;color:#2e7d32}
.stage-box.current{border-color:#ff9800;background:#fff3e0;color:#e65100;font-weight:600}
.doc{display:flex;align-items:center;gap:6px;font-size:13px;padding:4px 0}
.doc .st{font-size:11px;padding:1px 6px;border-radius:6px;background:#f3f4f6}
.doc .st.ok{background:#dcfce7;color:#166534}
.doc .st.bad{background:#fee2e2;color:#b91c1c}
.doc .st.wait{background:#fef3c7;color:#92400e}
#thinking{color:#2563eb;font-size:13px;margin:4px 0;display:none}
#contact{font-size:12px;color:#9ca3af;margin-top:8px;word-break:break-all}
h2{font-size:15px;margin:0 0 8px}
</style></head><body>
<header><h1>🇬🇧 UK Visa 在线咨询</h1><span id="engine" style="font-size:12px;color:#93c5fd"></span></header>
<div id="layout">
  <div id="chat-card" class="card">
    <h2>💬 与签证顾问对话</h2>
    <div id="chat"><div class="empty" style="color:#9ca3af">您好！我是英国签证顾问，请问您想申请哪种签证？</div></div>
    <div id="thinking">⏳ 顾问正在处理，请稍候…</div>
    <div id="input-row">
      <input id="input" placeholder="输入消息…（例如：我想去英国旅游）" autocomplete="off">
      <button onclick="sendMsg()">发送</button>
    </div>
    <div id="contact"></div>
  </div>
  <div id="side">
    <div class="card"><h2>📊 我的办理进度</h2><div id="progress"><div style="color:#9ca3af">等待开始咨询…</div></div></div>
    <div class="card">
      <button class="handoff" id="handoff-btn" onclick="handoff()">👨‍⚖️ 需要人工顾问</button>
      <div style="font-size:12px;color:#666;margin-top:8px">转人工后，人工顾问可查看您的全部对话与材料进度。</div>
    </div>
  </div>
</div>
<script>
let contact = localStorage.getItem('ukva_contact_id');
if (!contact) { contact = (crypto.randomUUID ? crypto.randomUUID() : 'u-'+Date.now()); localStorage.setItem('ukva_contact_id', contact); }
document.getElementById('contact').textContent = '会话 ID: ' + contact;

const $ = (id) => document.getElementById(id);
const esc = (s) => { const d=document.createElement('div'); d.textContent=s??''; return d.innerHTML; };

function appendMsg(role, text) {
  const chat = $('chat');
  if (chat.querySelector('.empty')) chat.innerHTML = '';
  const div = document.createElement('div');
  div.className = 'msg ' + role;
  div.textContent = text;
  chat.appendChild(div);
  chat.scrollTop = chat.scrollHeight;
}

async function sendMsg() {
  const text = $('input').value.trim();
  if (!text) return;
  $('input').value = '';
  appendMsg('user', text);
  $('thinking').style.display = 'block';
  try {
    const res = await fetch('/api/messages', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({contact_id: contact, text: text, channel: 'web'})});
    const data = await res.json();
    if (data.replies && data.replies.length) data.replies.forEach(r => appendMsg('assistant', r));
    else appendMsg('assistant', '（暂时没有收到回复，请稍后再试）');
  } catch (e) {
    appendMsg('assistant', '⚠️ 发送失败，请确认服务已启动。');
  }
  $('thinking').style.display = 'none';
  renderProgress();
}
$('input').addEventListener('keydown', e => { if (e.key === 'Enter') sendMsg(); });

async function renderProgress() {
  try {
    const res = await fetch('/api/cases/' + encodeURIComponent(contact) + '/progress');
    const p = (await res.json()).progress;
    if (!p) { $('progress').innerHTML = '<div style="color:#9ca3af">等待开始咨询…</div>'; return; }
    const stages = p.stages.map(s => {
      const mark = s.status==='current' ? '▶ ' : (s.status==='done' ? '✅ ' : '');
      return '<div class="stage-box ' + s.status + '">' + mark + esc(s.label) + '</div>';
    }).join('');
    const docs = p.documents.map(d => {
      let st = '<span class="st wait">待提供</span>';
      if (d.status === 'validated') st = '<span class="st ok">已通过</span>';
      else if (d.status === 'invalid') st = '<span class="st bad">不合格</span>';
      else if (d.status === 'collected') st = '<span class="st wait">待校验</span>';
      return '<div class="doc">' + d.mark + ' ' + esc(d.name) + (d.required ? '' : '（选）') + st + '</div>';
    }).join('');
    const gaps = p.summary.gaps;
    $('progress').innerHTML =
      '<div><b>' + esc(p.category.name) + '</b> <span style="font-size:12px;color:#666">· 材料 ' + p.summary.docs_validated + '/' + p.summary.docs_total + '</span></div>' +
      '<div class="stage-bar">' + stages + '</div>' +
      (gaps ? '<div style="color:#b45309;font-size:13px">⚠️ 还差 ' + gaps + ' 份必填材料</div>' : '<div style="color:#166534;font-size:13px">🎉 必填材料已齐</div>') +
      '<div style="margin-top:8px">' + docs + '</div>';
    $('handoff-btn').disabled = p.human_handoff;
    $('handoff-btn').textContent = p.human_handoff ? '✅ 已转人工，顾问将联系您' : '👨‍⚖️ 需要人工顾问';
  } catch (e) { /* 服务未就绪时静默 */ }
}

async function handoff() {
  $('handoff-btn').disabled = true;
  await fetch('/api/console/' + encodeURIComponent(contact) + '/handoff', {method:'POST'});
  renderProgress();
}

async function loadEngine() {
  try {
    const res = await fetch('/api/meta');
    const m = await res.json();
    $('engine').textContent = m.provider === 'stub' ? '顾问引擎: 确定性 ✅' : '顾问引擎: ' + (m.provider || '?');
  } catch (e) {}
}

setInterval(renderProgress, 3000);
renderProgress();
loadEngine();
</script></body></html>"""
