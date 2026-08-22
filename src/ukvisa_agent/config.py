"""配置加载。

优先级：内置默认值 < 配置文件（config.yaml，**显式 --config 启用**）< 环境变量（覆盖）。
配置文件示例见仓库根目录 config.example.yaml。

设计原则：无 `--config` 时不读取本地 config.yaml，保证无参数命令默认走 stub、
行为可预测（本地测试/CI 不被本地配置文件或密钥劫持）；需要真实 LLM/WhatsApp 时
显式传 `--config config.yaml`。

敏感信息（LLM/WhatsApp API key）只进配置文件或环境变量，**不提交到 git**（config.yaml 已在 .gitignore）。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_FILE = "config.yaml"


def setup_logging(level: int = logging.INFO) -> None:
    """集中日志配置。

    只对项目 logger 开 INFO；把 httpx/openai/httpcore 的 INFO 级 HTTP 请求日志
    压到 WARNING，避免 `HTTP Request: POST https://api.deepseek.com/...` 泄漏到
    控制台（用户会误以为是回复的一部分）。
    """
    logging.basicConfig(level=level, format="%(levelname)s %(message)s")
    # httpx2：openai SDK 内置的 http 客户端 logger 名（实测）
    for noisy in ("httpx", "httpx2", "httpcore", "openai", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("ukvisa_agent").setLevel(level)


@dataclass
class LLMConfig:
    provider: str = "stub"  # stub | openai | deepseek
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.3
    max_tokens: int = 800

    def effective_base_url(self) -> str:
        if self.base_url:
            return self.base_url
        if self.provider == "deepseek":
            return "https://api.deepseek.com"
        return ""


@dataclass
class WhatsAppConfig:
    token: str = ""
    phone_number_id: str = ""
    verify_token: str = ""
    app_secret: str = ""


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    api_token: str = ""


@dataclass
class PathsConfig:
    db: str = "data/sessions.db"
    knowledge: str = ""  # 空 = 使用默认知识包目录
    output: str = "output"


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    whatsapp: WhatsAppConfig = field(default_factory=WhatsAppConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    source_file: str = ""  # 实际加载的配置文件路径

    def mask(self) -> dict[str, Any]:
        """脱敏视图（日志/展示用）：key 只保留前 4 位。"""
        def mask_key(v: str) -> str:
            return (v[:4] + "…") if v else ""
        return {
            "llm": {"provider": self.llm.provider, "model": self.llm.model, "api_key": mask_key(self.llm.api_key)},
            "whatsapp": {k: mask_key(getattr(self.whatsapp, k)) for k in ("token", "app_secret", "verify_token")},
            "server": {"host": self.server.host, "port": self.server.port},
            "paths": {"db": self.paths.db, "output": self.paths.output},
        }


def default_config_path() -> Path:
    """默认配置文件：当前工作目录下的 config.yaml。"""
    return Path.cwd() / DEFAULT_CONFIG_FILE


def load_config(path: str | Path | None = None) -> Config:
    """加载配置：默认值 → 配置文件（仅显式传 path 时读取）→ 环境变量覆盖。

    设计原则：配置文件**显式启用**。不传 path 时不读取 cwd 下的 config.yaml，
    返回纯默认值 + 环境变量，保证 `uv run ukva-eval` / `ukva-server` 等无参数
    命令行为可预测（默认 stub，不依赖本地文件与密钥）。
    需要真实 LLM / WhatsApp 时显式传 `--config config.yaml`。
    """
    cfg = Config()
    if path:
        cfg_path = Path(path)
        if not cfg_path.exists():
            raise FileNotFoundError(f"配置文件不存在: {cfg_path}")
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
        _apply_file(cfg, raw)
        cfg.source_file = str(cfg_path)
    _apply_env(cfg)
    return cfg


def _apply_file(cfg: Config, raw: dict[str, Any]) -> None:
    llm = raw.get("llm") or {}
    cfg.llm.provider = str(llm.get("provider", cfg.llm.provider))
    cfg.llm.api_key = str(llm.get("api_key", cfg.llm.api_key))
    cfg.llm.base_url = str(llm.get("base_url", cfg.llm.base_url))
    cfg.llm.model = str(llm.get("model", cfg.llm.model))
    cfg.llm.temperature = float(llm.get("temperature", cfg.llm.temperature))
    cfg.llm.max_tokens = int(llm.get("max_tokens", cfg.llm.max_tokens))

    wa = raw.get("whatsapp") or {}
    for k in ("token", "phone_number_id", "verify_token", "app_secret"):
        v = wa.get(k)
        if v is not None:
            setattr(cfg.whatsapp, k, str(v))

    srv = raw.get("server") or {}
    cfg.server.host = str(srv.get("host", cfg.server.host))
    cfg.server.port = int(srv.get("port", cfg.server.port))
    cfg.server.api_token = str(srv.get("api_token", cfg.server.api_token))

    paths = raw.get("paths") or {}
    cfg.paths.db = str(paths.get("db", cfg.paths.db))
    cfg.paths.knowledge = str(paths.get("knowledge", cfg.paths.knowledge))
    cfg.paths.output = str(paths.get("output", cfg.paths.output))


def _apply_env(cfg: Config) -> None:
    """环境变量覆盖（显式设置的变量优先级最高）。"""
    env_map = {
        "LLM_PROVIDER": lambda v: setattr(cfg.llm, "provider", v),
        "LLM_API_KEY": lambda v: setattr(cfg.llm, "api_key", v),
        "LLM_BASE_URL": lambda v: setattr(cfg.llm, "base_url", v),
        "LLM_MODEL": lambda v: setattr(cfg.llm, "model", v),
        "WHATSAPP_TOKEN": lambda v: setattr(cfg.whatsapp, "token", v),
        "WHATSAPP_PHONE_NUMBER_ID": lambda v: setattr(cfg.whatsapp, "phone_number_id", v),
        "WHATSAPP_VERIFY_TOKEN": lambda v: setattr(cfg.whatsapp, "verify_token", v),
        "WHATSAPP_APP_SECRET": lambda v: setattr(cfg.whatsapp, "app_secret", v),
        "UKVA_DB": lambda v: setattr(cfg.paths, "db", v),
        "UKVA_API_TOKEN": lambda v: setattr(cfg.server, "api_token", v),
    }
    for name, apply in env_map.items():
        v = os.environ.get(name)
        if v:
            apply(v)


def make_agent_factory(cfg: Config, kb):
    """根据配置返回 AgentCore 可用的 provider_factory（已绑定 knowledge）。

    - provider=stub → 确定性实现（无需 API key，CI/本地默认）
    - provider=openai/deepseek/其他 → HybridProvider：确定性状态机推进
      （stub 决策）+ LLM 话术润色。LLM 不参与状态决策，从架构上避免
      "模型工具调用不稳定导致流程卡住"（见 docs/llm-testing.md）。
    """
    from ukvisa_agent.agent.core import stub_factory

    if cfg.llm.provider in ("stub", ""):
        return stub_factory(kb)
    from ukvisa_agent.llm.hybrid_provider import hybrid_factory
    from ukvisa_agent.llm.openai_provider import OpenAIProvider

    llm_provider = OpenAIProvider(
        api_key=cfg.llm.api_key,
        base_url=cfg.llm.effective_base_url() or None,
        model=cfg.llm.model or None,
        temperature=cfg.llm.temperature,
        max_tokens=cfg.llm.max_tokens,
    )
    return hybrid_factory(stub_factory(kb), llm_provider)
