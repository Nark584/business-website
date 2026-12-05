"""Descoberta por domínios (estratégia E da especificação).

Procura domínios com termos típicos de infraestrutura (hosting, datacenter,
cloud, server, vps, computing, infrastructure, networks) e verifica quais
realmente vendem VPS, procurando sinais de planos na página pública.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from config import Settings, get_settings
from database.coverage import record_search, search_pending
from discovery.search_engine import SearchEngine, SearchResult

logger = logging.getLogger(__name__)

# Termos de domínio da especificação.
DOMAIN_KEYWORDS: list[str] = [
    "hosting",
    "datacenter",
    "cloud",
    "server",
    "vps",
    "computing",
    "infrastructure",
    "networks",
]

# Sinais de que o site realmente vende VPS (página pública, sem cadastro).
VPS_SIGNAL_PATTERNS = re.compile(
    r"(vps|virtual private server|servidor virtual|kvm|nvme|"
    r"planos? vps|vps plans|dedicated ip|ipv4)",
    re.IGNORECASE,
)


def extract_domain(url: str) -> str | None:
    """Domínio normalizado de uma URL (sem ``www.``), ou None se inválida."""
    try:
        netloc = urlparse(url if "://" in url else f"https://{url}").netloc
    except ValueError:
        return None
    netloc = netloc.lower().split(":")[0]
    if netloc.startswith("www."):
        netloc = netloc[4:]
    return netloc or None


def keyword_in_domain(domain: str) -> bool:
    """True se o domínio contém um dos termos típicos de infraestrutura."""
    return any(keyword in domain for keyword in DOMAIN_KEYWORDS)


@dataclass
class DomainDiscovery:
    """Encontra candidatos por domínio e filtra os que vendem VPS de fato."""

    engine: SearchEngine
    settings: Settings | None = None

    def __post_init__(self) -> None:
        if self.settings is None:
            self.settings = get_settings()

    def search_domain_candidates(
        self, country: str, max_per_query: int | None = None
    ) -> list[SearchResult]:
        """Busca páginas cujos domínios contêm os termos de infraestrutura."""
        seen: set[str] = set()
        results: list[SearchResult] = []
        all_engines = self.engine.provider_names
        for keyword in DOMAIN_KEYWORDS:
            query = f"{keyword} VPS hosting {country}"
            pending = [
                name
                for name in all_engines
                if search_pending(query, country, name, "domain")
            ]
            if not pending:
                continue
            found, statuses = self.engine.search_detailed(query, max_per_query, only=pending)
            for engine_name, (count, status, detail) in statuses.items():
                record_search(
                    query=query,
                    country=country,
                    language=None,
                    engine=engine_name,
                    source_kind="domain",
                    results_count=count,
                    status=status,
                    detail=detail,
                )
            for result in found:
                domain = extract_domain(result.url)
                if not domain or not keyword_in_domain(domain):
                    continue
                if domain not in seen:
                    seen.add(domain)
                    results.append(result)
        logger.info("[domínios/%s] %d candidatos com termo de infra.", country, len(results))
        return results

    def page_sells_vps(self, url: str) -> bool:
        """Verifica sinais de venda de VPS na página pública do candidato.

        Coleta somente a página pública informada (uma requisição GET, com
        identificação e timeout). Não faz varredura nem enumeração de URLs.
        """
        if not self.settings or not self.settings.enable_live_discovery:
            logger.info("descoberta ao vivo desligada; verificação de página ignorada.")
            return False
        try:
            with httpx.Client(
                headers={"User-Agent": self.settings.http_user_agent},
                timeout=self.settings.http_timeout_seconds,
                follow_redirects=True,
            ) as client:
                response = client.get(url)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("falha ao abrir %s: %s", url, exc)
            return False
        text = BeautifulSoup(response.text, "html.parser").get_text(" ", strip=True)
        return bool(VPS_SIGNAL_PATTERNS.search(text))
