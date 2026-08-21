"""配置系统测试：加载优先级、脱敏。"""

from __future__ import annotations

import pytest
import yaml

from ukvisa_agent.config import Config, load_config, make_agent_factory


def _write_config(tmp_path, **overrides):
    raw = {
        "llm": {"provider": "deepseek", "api_key": "sk-file-key", "model": "deepseek-chat"},
        "whatsapp": {"token": "wa-file"},
        "server": {"host": "0.0.0.0", "port": 9000},
        "paths": {"db": "/tmp/x.db"},
    }
    for k, v in overrides.items():
        raw[k] = v
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    return str(p)


def test_load_from_file(tmp_path):
    path = _write_config(tmp_path)
    cfg = load_config(path)
    assert cfg.llm.provider == "deepseek"
    assert cfg.llm.api_key == "sk-file-key"
    assert cfg.llm.effective_base_url() == "https://api.deepseek.com"  # deepseek 自动补默认地址
    assert cfg.whatsapp.token == "wa-file"
    assert cfg.server.host == "0.0.0.0"
    assert cfg.paths.db == "/tmp/x.db"
    assert cfg.source_file == path


def test_env_overrides_file(tmp_path, monkeypatch):
    path = _write_config(tmp_path)
    monkeypatch.setenv("LLM_API_KEY", "sk-env-key")
    monkeypatch.setenv("UKVA_DB", "/tmp/env.db")
    cfg = load_config(path)
    assert cfg.llm.api_key == "sk-env-key"
    assert cfg.paths.db == "/tmp/env.db"
    # 未覆盖的字段仍来自文件
    assert cfg.llm.provider == "deepseek"


def test_defaults_without_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # 无 config.yaml
    cfg = load_config()
    assert cfg.llm.provider == "stub"
    assert cfg.server.host == "127.0.0.1"


def test_mask_hides_secrets(tmp_path):
    path = _write_config(tmp_path)
    cfg = load_config(path)
    masked = cfg.mask()
    assert "sk-file-key" not in str(masked)
    assert masked["llm"]["api_key"].startswith("sk-")
    assert "wa-file" not in str(masked)


def test_make_agent_factory_stub(kb):
    cfg = Config()  # provider=stub
    factory = make_agent_factory(cfg, kb)
    from ukvisa_agent.llm.stub_provider import StubProvider
    from ukvisa_agent.models import Case

    assert isinstance(factory(Case(case_id="x", contact_id="c", channel="t")), StubProvider)


@pytest.fixture()
def kb():
    from ukvisa_agent.knowledge.loader import load_knowledge_base

    return load_knowledge_base(None)
