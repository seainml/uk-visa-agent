"""领域模型序列化往返测试。"""

from ukvisa_agent.models import Case, CheckResult, DocStatus, DocumentItem, Message, Role, Stage


def test_case_roundtrip():
    case = Case(case_id="c1", contact_id="u1", channel="cli", stage=Stage.PROFILE)
    case.profile = {"purpose": "旅游"}
    case.ensure_document(DocumentItem(doc_id="d1", name="护照", status=DocStatus.COLLECTED))
    case.get_document("d1").checks["chk1"] = CheckResult(check_id="chk1", passed=True)
    case.messages.append(Message(role=Role.USER, text="你好"))
    case.pending = {"action": "ask_profile", "field": "duration"}
    case.risks = ["r1"]
    case.tool_log = [{"tool": "update_profile", "args": {"field": "purpose"}}]

    restored = Case.from_dict(case.to_dict())
    assert restored.case_id == "c1"
    assert restored.stage == Stage.PROFILE
    assert restored.profile == {"purpose": "旅游"}
    assert restored.get_document("d1").status == DocStatus.COLLECTED
    assert restored.get_document("d1").checks["chk1"].passed is True
    assert restored.pending == {"action": "ask_profile", "field": "duration"}
    assert restored.risks == ["r1"]
    assert restored.messages[0].role == Role.USER
