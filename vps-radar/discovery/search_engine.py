"""Buscadores plugáveis para a descoberta de provedores.

Define a interface ``SearchProvider`` e implementações iniciais. O princípio
central da especificação é NÃO depender apenas do Google: novos provedores de
busca (Bing, Brave, Mojeek, APIs internas etc.) podem ser adicionados
registrando novas classes aqui e habilitando-as em ``SEARCH_PROVIDERS``.

Todas as implementações respeitam o guardrail ``enable_live_discovery``: sem
essa flag, retornam lista vazia (modo simulado) em vez de sair para a rede.

Cada provedor expõe ``last_status``/``last_detail`` após cada busca, para o
rastreamento de cobertura (``database.coverage``): ok, no_results,
rate_limited ou error. Rate limits são tratados com backoff exponencial e
registrados — nunca derrubam o ciclo.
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

STATUS_OK = "ok"
STATUS_NO_RESULTS = "no_results"
STATUS_RATE_LIMITED = "rate_limited"
STATUS_ERROR = "error"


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
    last_status: str
    last_detail: str | None

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        """Executa a busca e retorna resultados normalizados."""
        ...


class BaseHTTPProvider:
    """Base com cliente HTTP identificável e guardrail de descoberta ao vivo."""

    name = "base"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._last_request_at = 0.0
        self.last_status = STATUS_OK
        self.last_detail: str | None = None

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

    def _mark(self, status: str, detail: str | None = None) -> None:
        self.last_status = status
        self.last_detail = detail[:300] if detail else None


class DuckDuckGoHTMLProvider(BaseHTTPProvider):
    """Busca via endpoint HTML público do DuckDuckGo.

    Funcional, mas sujeito a mudanças de markup e limitação de taxa do
    serviço: respostas 202/403/429 disparam backoff exponencial (2 tentativas
    extras) e, persistindo o bloqueio, o provedor se marca ``rate_limited``
    para o rastreamento de cobertura — o ciclo segue para as outras fontes.
    """

    name = "duckduckgo_html"
    ENDPOINT = "https://html.duckduckgo.com/html/"
    BACKOFF_SECONDS = (10, 30)
    RATE_LIMIT_CODES = {202, 403, 429}
    # Circuit breaker: após este número de rate limits consecutivos, o
    # provedor para de tentar neste processo (o bloqueio do DDG costuma
    # durar horas; insistir só gastaria tempo e agravaria o bloqueio).
    MAX_CONSECUTIVE_RATE_LIMITS = 3

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings)
        self._consecutive_rate_limits = 0

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        self._mark(STATUS_OK)
        if not self.live_enabled:
            self._mark(STATUS_NO_RESULTS, "descoberta ao vivo desligada")
            return []
        if self._consecutive_rate_limits >= self.MAX_CONSECUTIVE_RATE_LIMITS:
            self._mark(STATUS_RATE_LIMITED, "circuit breaker aberto; buscador bloqueado nesta rodada")
            return []

        response: httpx.Response | None = None
        for attempt, backoff in enumerate([0, *self.BACKOFF_SECONDS]):
            if backoff:
                logger.warning(
                    "[%s] rate limit; aguardando %ds (tentativa %d).",
                    self.name, backoff, attempt + 1,
                )
                time.sleep(backoff)
            try:
                self._respect_delay()
                with self._client() as client:
                    response = client.post(self.ENDPOINT, data={"q": query})
                if response.status_code in self.RATE_LIMIT_CODES:
                    continue
                response.raise_for_status()
                break
            except httpx.HTTPError as exc:
                self._mark(STATUS_ERROR, str(exc))
                logger.warning("[%s] falha na busca '%s': %s", self.name, query, exc)
                return []
        else:
            self._consecutive_rate_limits += 1
            self._mark(STATUS_RATE_LIMITED, f"HTTP {response.status_code if response else '?'} após retries")
            logger.warning("[%s] rate limit persistente em '%s'.", self.name, query)
            return []

        if response.status_code in self.RATE_LIMIT_CODES:
            self._consecutive_rate_limits += 1
            self._mark(STATUS_RATE_LIMITED, f"HTTP {response.status_code} após retries")
            return []

        self._consecutive_rate_limits = 0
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
        if not results:
            # DDG às vezes devolve página de anomalia sem HTTP de erro.
            anomaly = soup.select_one(".anomaly-modal") is not None
            if anomaly:
                self._consecutive_rate_limits += 1
            self._mark(
                STATUS_RATE_LIMITED if anomaly else STATUS_NO_RESULTS,
                "página de anomalia/captcha" if anomaly else None,
            )
            return []
        return results


class BingSearchProvider(BaseHTTPProvider):
    """Busca via API oficial do Bing (requer ``BING_SEARCH_API_KEY``)."""

    name = "bing_api"
    ENDPOINT = "https://api.bing.microsoft.com/v7.0/search"

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings)
        self.api_key = self.settings.bing_search_api_key

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        self._mark(STATUS_OK)
        if not self.live_enabled:
            self._mark(STATUS_NO_RESULTS, "descoberta ao vivo desligada")
            return []
        if not self.api_key:
            self._mark(STATUS_ERROR, "sem chave de API")
            return []
        try:
            self._respect_delay()
            with self._client() as client:
                response = client.get(
                    self.ENDPOINT,
                    params={"q": query, "count": max_results},
                    headers={"Ocp-Apim-Subscription-Key": self.api_key},
                )
                if response.status_code in {403, 429}:
                    self._mark(STATUS_RATE_LIMITED, f"HTTP {response.status_code}")
                    return []
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            self._mark(STATUS_ERROR, str(exc))
            logger.warning("[%s] falha na busca '%s': %s", self.name, query, exc)
            return []
        results = [
            SearchResult(
                title=item.get("name", ""),
                url=item.get("url", ""),
                snippet=item.get("snippet", ""),
                engine=self.name,
            )
            for item in payload.get("webPages", {}).get("value", [])
            if item.get("url")
        ]
        if not results:
            self._mark(STATUS_NO_RESULTS)
        return results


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
        self._mark(STATUS_OK)
        if not self.live_enabled:
            self._mark(STATUS_NO_RESULTS, "descoberta ao vivo desligada")
            return []
        if not self.endpoint:
            self._mark(STATUS_ERROR, "CUSTOM_SEARCH_URL não configurada")
            return []
        try:
            self._respect_delay()
            with self._client() as client:
                response = client.get(self.endpoint, params={"q": query})
                if response.status_code in {403, 429}:
                    self._mark(STATUS_RATE_LIMITED, f"HTTP {response.status_code}")
                    return []
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            self._mark(STATUS_ERROR, str(exc))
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
        if not results:
            self._mark(STATUS_NO_RESULTS)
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

    @property
    def provider_names(self) -> list[str]:
        return [p.name for p in self.providers]

    def search_detailed(
        self, query: str, max_results: int | None = None, only: list[str] | None = None
    ) -> tuple[list[SearchResult], dict[str, tuple[int, str, str | None]]]:
        """Consulta os provedores e devolve resultados + status por provedor.

        ``only`` restringe os provedores consultados (para pular os que já
        cobriram esta consulta em rodadas anteriores). O retorno inclui, por
        provedor: (quantidade de resultados, status, detalhe).
        """
        limit = max_results or get_settings().search_max_results
        seen_urls: set[str] = set()
        combined: list[SearchResult] = []
        statuses: dict[str, tuple[int, str, str | None]] = {}
        for provider in self.providers:
            if only is not None and provider.name not in only:
                continue
            found = provider.search(query, limit)
            statuses[provider.name] = (
                len(found),
                getattr(provider, "last_status", STATUS_OK),
                getattr(provider, "last_detail", None),
            )
            for result in found:
                normalized = result.url.strip().lower()
                if not normalized or normalized in seen_urls:
                    continue
                seen_urls.add(normalized)
                combined.append(result)
        return combined, statuses

    def search_all(self, query: str, max_results: int | None = None) -> list[SearchResult]:
        """Consulta todos os provedores habilitados e deduplica por URL."""
        combined, _ = self.search_detailed(query, max_results)
        return combined
