"""Buscadores plugáveis para a descoberta de provedores.

Define a interface ``SearchProvider`` e implementações iniciais. O princípio
central da especificação é NÃO depender apenas do Google: novos provedores de
busca ( Bing, Brave, Mojeek, APIs internas etc.) podem ser adicionados
registrando novas classes aqui e habilitando-as em ``SEARCH_PROVIDERS``.

Todas as implementações respeitam o guardrail ``enable_live_discovery``: sem
essa flag, retornam lista vazia (modo simulado) em vez de sair para a rede.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from html import unescape
from typing import Protocol

import httpx
from bs4 import BeautifulSoup

from config import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass
class SearchResult:
    """Um resultado de busca normalizado, independente do provedor."""

    title: str
    url: str
    snippet: str = ""
    engine: str = ""


class SearchProvider(Protocol):
    """Interface que todo provedor de busca plugável deve implementar."""

    name: str

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        """Executa a busca e retorna resultados normalizados."""
        ...


class BaseHTTPProvider:
    """Base com cliente HTTP identificável e guardrail de descoberta ao vivo."""

    name = "base"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._last_request_at = 0.0

    @property
    def live_enabled(self) -> bool:
        return self.settings.enable_live_discovery

    def _client(self) -> httpx.Client:
        return httpx.Client(
            headers={"User-Agent": self.settings.http_user_agent},
            timeout=self.settings.http_timeout_seconds,
            follow_redirects=True,
        )

    def _respect_delay(self) -> None:
        """Espaça requisições para não sobrecarregar os serviços consultados."""
        elapsed = time.monotonic() - self._last_request_at
        remaining = self.settings.search_request_delay - elapsed
        if remaining > 0:
            time.sleep(remaining)
        self._last_request_at = time.monotonic()


class DuckDuckGoHTMLProvider(BaseHTTPProvider):
    """Busca via endpoint HTML público do DuckDuckGo.

    Funcional, mas sujeito a mudanças de markup e limitação de taxa do
    serviço; por isso é tratado como stub resiliente: qualquer falha de rede
    ou de parsing resulta em lista vazia + log, nunca em exceção.
    """

    name = "duckduckgo_html"
    ENDPOINT = "https://html.duckduckgo.com/html/"

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        if not self.live_enabled:
            logger.info("[%s] descoberta ao vivo desligada; busca ignorada.", self.name)
            return []
        try:
            self._respect_delay()
            with self._client() as client:
                response = client.post(self.ENDPOINT, data={"q": query})
                response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("[%s] falha na busca '%s': %s", self.name, query, exc)
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        results: list[SearchResult] = []
        for item in soup.select(".result")[:max_results]:
            link = item.select_one(".result__a")
            snippet = item.select_one(".result__snippet")
            if not link or not link.get("href"):
                continue
            results.append(
                SearchResult(
                    title=unescape(link.get_text(strip=True)),
                    url=link["href"],
                    snippet=unescape(snippet.get_text(strip=True)) if snippet else "",
                    engine=self.name,
                )
            )
        return results


class BingSearchProvider(BaseHTTPProvider):
    """Busca via API oficial do Bing (requer ``BING_SEARCH_API_KEY``)."""

    name = "bing_api"
    ENDPOINT = "https://api.bing.microsoft.com/v7.0/search"

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings)
        self.api_key = self.settings.bing_search_api_key

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        if not self.live_enabled:
            logger.info("[%s] descoberta ao vivo desligada; busca ignorada.", self.name)
            return []
        if not self.api_key:
            logger.warning("[%s] sem chave de API; provedor inoperante.", self.name)
            return []
        try:
            self._respect_delay()
            with self._client() as client:
                response = client.get(
                    self.ENDPOINT,
                    params={"q": query, "count": max_results},
                    headers={"Ocp-Apim-Subscription-Key": self.api_key},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("[%s] falha na busca '%s': %s", self.name, query, exc)
            return []
        return [
            SearchResult(
                title=item.get("name", ""),
                url=item.get("url", ""),
                snippet=item.get("snippet", ""),
                engine=self.name,
            )
            for item in payload.get("webPages", {}).get("value", [])
            if item.get("url")
        ]


class CustomJSONProvider(BaseHTTPProvider):
    """Provedor genérico configurável via ``CUSTOM_SEARCH_URL``.

    O endpoint deve responder ``GET <url>?q=<query>`` com JSON no formato
    ``{"results": [{"title": ..., "url": ..., "snippet": ...}]}``.
    Permite plugar buscadores internos ou regionais sem alterar o código.
    """

    name = "custom_json"

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings)
        self.endpoint = self.settings.custom_search_url

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        if not self.live_enabled:
            logger.info("[%s] descoberta ao vivo desligada; busca ignorada.", self.name)
            return []
        if not self.endpoint:
            logger.warning("[%s] CUSTOM_SEARCH_URL não configurada.", self.name)
            return []
        try:
            self._respect_delay()
            with self._client() as client:
                response = client.get(self.endpoint, params={"q": query})
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("[%s] falha na busca '%s': %s", self.name, query, exc)
            return []
        results: list[SearchResult] = []
        for item in payload.get("results", [])[:max_results]:
            if not item.get("url"):
                continue
            results.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=item["url"],
                    snippet=item.get("snippet", ""),
                    engine=self.name,
                )
            )
        return results


_PROVIDER_REGISTRY: dict[str, type[BaseHTTPProvider]] = {
    DuckDuckGoHTMLProvider.name: DuckDuckGoHTMLProvider,
    BingSearchProvider.name: BingSearchProvider,
    CustomJSONProvider.name: CustomJSONProvider,
}


@dataclass
class SearchEngine:
    """Agrega os provedores de busca habilitados e deduplica resultados."""

    providers: list[SearchProvider] = field(default_factory=list)

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "SearchEngine":
        settings = settings or get_settings()
        providers: list[SearchProvider] = []
        for name in settings.search_providers:
            provider_cls = _PROVIDER_REGISTRY.get(name)
            if provider_cls is None:
                logger.warning("Provedor de busca desconhecido: %s", name)
                continue
            providers.append(provider_cls(settings))
        return cls(providers=providers)

    def search_all(self, query: str, max_results: int | None = None) -> list[SearchResult]:
        """Consulta todos os provedores habilitados e deduplica por URL."""
        limit = max_results or get_settings().search_max_results
        seen_urls: set[str] = set()
        combined: list[SearchResult] = []
        for provider in self.providers:
            for result in provider.search(query, limit):
                normalized = result.url.strip().lower()
                if not normalized or normalized in seen_urls:
                    continue
                seen_urls.add(normalized)
                combined.append(result)
        return combined
