"""Configuração central do VPS Radar Global.

Carrega variáveis de ambiente a partir de um arquivo ``.env`` na raiz do
projeto (quando existir) e expõe a configuração única via ``get_settings()``.

GUARDRAILS (válidos para todo o sistema):
- Uso exclusivamente legítimo e consentido de e-mail (transacional e
  campanhas com consentimento). Este sistema NÃO apoia spam.
- Nenhuma varredura de portas em redes de terceiros. A situação da porta 25
  é avaliada somente por documentação pública e confirmação do provedor.
- Nenhum contorno de controles antispam, verificações de identidade ou
  políticas de abuso.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

TRUE_VALUES = {"1", "true", "sim", "yes", "on"}


def _get_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in TRUE_VALUES


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None:
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _get_list(name: str) -> list[str]:
    value = os.getenv(name, "")
    return [item.strip() for item in value.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    """Configurações imutáveis da aplicação, lidas do ambiente/.env."""

    # Banco de dados (PostgreSQL em produção, SQLite por padrão para dev).
    database_url: str

    # Descoberta ao vivo: guardrail principal. Quando falso, nenhum ciclo de
    # descoberta faz requisições à internet.
    enable_live_discovery: bool
    search_providers: list[str]
    bing_search_api_key: str
    custom_search_url: str
    search_max_results: int
    search_request_delay: int
    target_countries: list[str]
    http_user_agent: str
    http_timeout_seconds: int

    # Agendador de ciclos de descoberta.
    scheduler_enabled: bool
    scheduler_interval_hours: int

    # IA para cruzamento de evidências.
    ai_provider: str  # "none" | "openai_compatible" | "anthropic"
    ai_model: str
    ai_api_key: str
    ai_base_url: str
    ai_timeout_seconds: int


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Retorna a configuração da aplicação (carregada uma única vez)."""
    return Settings(
        database_url=_get_str("DATABASE_URL", "sqlite:///./vps_radar.db"),
        enable_live_discovery=_get_bool("ENABLE_LIVE_DISCOVERY", False),
        search_providers=_get_list("SEARCH_PROVIDERS") or ["duckduckgo_html"],
        bing_search_api_key=_get_str("BING_SEARCH_API_KEY"),
        custom_search_url=_get_str("CUSTOM_SEARCH_URL"),
        search_max_results=_get_int("SEARCH_MAX_RESULTS", 10),
        search_request_delay=_get_int("SEARCH_REQUEST_DELAY", 2),
        target_countries=_get_list("TARGET_COUNTRIES"),
        http_user_agent=_get_str(
            "HTTP_USER_AGENT", "VPSRadarGlobal/1.0 (+pesquisa-legitima)"
        ),
        http_timeout_seconds=_get_int("HTTP_TIMEOUT_SECONDS", 20),
        scheduler_enabled=_get_bool("SCHEDULER_ENABLED", False),
        scheduler_interval_hours=_get_int("SCHEDULER_INTERVAL_HOURS", 24),
        ai_provider=_get_str("AI_PROVIDER", "none").lower(),
        ai_model=_get_str("AI_MODEL"),
        ai_api_key=_get_str("AI_API_KEY"),
        ai_base_url=_get_str("AI_BASE_URL", "https://api.openai.com/v1"),
        ai_timeout_seconds=_get_int("AI_TIMEOUT_SECONDS", 60),
    )
