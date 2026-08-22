"""FastAPI 服务测试：healthz、JSON API 对话、case 查询。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ukvisa_agent.app import create_app


@pytest.fixture()
def client(tmp_path):
    db = str(tmp_path / "sessions.db")
    return TestClient(create_app(provider="stub", db_path=db))


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_api_message_flow(client):
    resp = client.post("/api/messages", json={"contact_id": "api-user", "text": "我想去英国旅游两周"})
    assert resp.status_code == 200
    replies = resp.json()["replies"]
    assert any("目的" in r for r in replies)

    resp = client.get("/api/cases/api-user")
    case = resp.json()["case"]
    assert case["visa_category"] == "standard_visitor"
    assert case["stage"] == "profile"


def test_api_multi_turn(client):
    client.post("/api/messages", json={"contact_id": "u2", "text": "我想去英国旅游两周"})
    replies = client.post("/api/messages", json={"contact_id": "u2", "text": "旅游观光"}).json()["replies"]
    assert any("停留" in r for r in replies)


def test_progress_endpoints(client):
    client.post("/api/messages", json={"contact_id": "p1", "text": "我想去英国旅游两周"})
    # JSON 进度
    resp = client.get("/api/cases/p1/progress")
    progress = resp.json()["progress"]
    assert progress["category"]["id"] == "standard_visitor"
    assert progress["stage"]["id"] == "profile"
    statuses = {s["id"]: s["status"] for s in progress["stages"]}
    assert statuses["profile"] == "current"
    # HTML 页面
    page = client.get("/progress/p1")
    assert page.status_code == 200
    assert "建档" in page.text


def test_progress_cross_channel(tmp_path):
    """webhook（whatsapp 通道）进来的会话，进度视图跨通道可查。"""
    app = create_app(provider="stub", db_path=str(tmp_path / "s.db"))
    client = TestClient(app)
    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [
                        {"from": "8613800000000", "type": "text", "text": {"body": "我想去英国旅游两周"}}
                    ],
                }
            }],
        }],
    }
    resp = client.post("/webhook/whatsapp", json=payload)
    assert resp.status_code == 200
    progress = client.get("/api/cases/8613800000000/progress").json()["progress"]
    assert progress is not None
    assert progress["category"]["id"] == "standard_visitor"


def test_progress_not_found(client):
    assert client.get("/api/cases/ghost/progress").json()["progress"] is None
    page = client.get("/progress/ghost")
    assert page.status_code == 200
    assert "未找到" in page.text


def test_webhook_verify_rejects_bad_token(tmp_path):
    app = create_app(provider="stub", db_path=str(tmp_path / "s.db"))
    client = TestClient(app)
    params = {"hub_mode": "subscribe", "hub_token": "wrong", "hub_challenge": "123"}
    resp = client.get("/webhook/whatsapp", params=params)
    assert resp.status_code == 403


def test_webhook_signature_required_when_secret_set(tmp_path, monkeypatch):
    """配置 WHATSAPP_APP_SECRET 后，无签名/坏签名的 POST 必须被拒绝。"""
    import hashlib
    import hmac
    import json

    monkeypatch.setenv("WHATSAPP_APP_SECRET", "test-app-secret")
    client = TestClient(create_app(provider="stub", db_path=str(tmp_path / "s.db")))

    payload = {"entry": []}
    # 无签名 → 403
    resp = client.post("/webhook/whatsapp", json=payload)
    assert resp.status_code == 403
    # 坏签名 → 403
    resp = client.post(
        "/webhook/whatsapp", json=payload, headers={"X-Hub-Signature-256": "sha256=deadbeef"}
    )
    assert resp.status_code == 403
    # 正确签名 → 200
    raw = json.dumps(payload).encode()
    expected = "sha256=" + hmac.new(b"test-app-secret", raw, hashlib.sha256).hexdigest()
    resp = client.post("/webhook/whatsapp", content=raw, headers={"X-Hub-Signature-256": expected})
    assert resp.status_code == 200


def test_api_token_middleware(tmp_path):
    """配置 UKVA_API_TOKEN 后：客户自助端点豁免，敏感数据端点需 Bearer token。"""
    import os

    os.environ["UKVA_API_TOKEN"] = "s3cret"
    try:
        client = TestClient(create_app(provider="stub", db_path=str(tmp_path / "s.db")))
        # 客户自助端点豁免（网页浏览器无法携带凭据）
        resp = client.post("/api/messages", json={"contact_id": "u", "text": "hi"})
        assert resp.status_code == 200
        assert client.get("/api/meta").status_code == 200
        assert client.get("/api/cases/u/progress").status_code == 200
        # 敏感数据端点仍需 token
        assert client.get("/api/cases/u").status_code == 401
        resp = client.get("/api/cases/u", headers={"Authorization": "Bearer s3cret"})
        assert resp.status_code == 200
    finally:
        os.environ.pop("UKVA_API_TOKEN", None)


def test_webhook_inbound_flow(client):
    """完整入站路径：Meta payload → parse → 对话处理 → 出站（mock 模式）。"""
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "wb123",
            "changes": [{
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"phone_number_id": "pn456"},
                    "contacts": [{"wa_id": "8613800000000"}],
                    "messages": [
                        {"from": "8613800000000", "id": "m1", "type": "text", "text": {"body": "我想去英国旅游两周"}}
                    ],
                }
            }],
        }],
    }
    resp = client.post("/webhook/whatsapp", json=payload)
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_webhook_parse_payload():
    from ukvisa_agent.channel.whatsapp import WhatsAppAdapter

    payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [
                        {"from": "8613800000000", "type": "text", "text": {"body": "你好"}},
                        {"from": "8613800000000", "type": "image"},  # 非文本忽略
                    ]
                }
            }]
        }]
    }
    msgs = WhatsAppAdapter.parse_webhook(payload)
    assert len(msgs) == 1
    assert msgs[0].contact_id == "8613800000000"
    assert msgs[0].text == "你好"


def test_console_endpoints(client):
    """本地客服控制台：列表 / 详情（问题核心·待匹配） / 转人工 / 页面。"""
    client.post("/api/messages", json={"contact_id": "c9", "text": "我想去英国旅游两周"})
    client.post("/api/messages", json={"contact_id": "c9", "text": "旅游观光"})
    # 列表
    cases = client.get("/api/console/cases").json()["cases"]
    assert any(c["contact_id"] == "c9" for c in cases)
    # 详情
    detail = client.get("/api/console/c9").json()["detail"]
    assert detail["question_core"] == "旅游观光"
    assert detail["category"]["id"] == "standard_visitor"
    assert detail["stage"]["id"] == "profile"
    assert detail["human_handoff"] is False
    assert len(detail["messages"]) >= 2
    # 转人工
    resp = client.post("/api/console/c9/handoff")
    assert resp.json()["ok"] is True
    assert client.get("/api/console/c9").json()["detail"]["human_handoff"] is True
    # 页面
    page = client.get("/console")
    assert page.status_code == 200
    assert "客服控制台" in page.text


def test_console_handoff_unknown(client):
    resp = client.post("/api/console/ghost/handoff")
    assert resp.json()["ok"] is False
