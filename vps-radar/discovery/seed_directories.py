"""Coleta dos diretórios-semente (estratégia B da especificação).

Oh My VPS, LowEndTalk (Provider Directory) e PeeringDB são usados como
SEMENTES: cada nome/domínio encontrado vira candidato e passa por
investigação, deduplicação e pontuação antes de entrar na base.

PeeringDB também é fonte estruturada de expansão por infraestrutura: redes
com ASN e site próprio filtradas por país.

Toda coleta é registrada no rastreamento de cobertura (source_kind ``seed``).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from config import Settings, get_settings
from database.coverage import record_search, was_executed
from discovery.domain_discovery import extract_domain

logger = logging.getLogger(__name__)

OHMYVPS_URL = "https://ohmyvps.com/"
LOWENDTALK_PROVIDERS_URL = "https://lowendtalk.com/categories/providers"
LOWENDBOX_URL = "https://lowendbox.com/"
SERVERBENCH_URL = "https://serverbench.com/"
PEERINGDB_API = "https://www.peeringdb.com/api"

# Domínios dos próprios diretórios e agregadores que não são provedores.
_NON_PROVIDER_DOMAINS = {
    "ohmyvps.com", "lowendtalk.com", "lowendbox.com", "serverbench.com",
    "peeringdb.com", "google.com", "youtube.com", "facebook.com",
    "twitter.com", "x.com", "github.com", "linkedin.com", "reddit.com",
    "wikipedia.org", "cloudflare.com", "jquery.com", "gstatic.com",
    "googletagmanager.com", "wordpress.com", "wp.com", "gravatar.com",
    "feedburner.com", "disqus.com", "instagram.com", "pinterest.com",
    "tiktok.com", "t.me", "telegram.me", "fonts.googleapis.com",
}

# Caminhos de redirect/afiliado dentro dos próprios diretórios (não são
# sites de provedor; o destino real é extraído dos links externos do post).
_AFFILIATE_PATH_MARKERS = ("/go/", "/redirect", "/out/", "/aff", "/recommends/")


def _looks_like_challenge(html: str) -> bool:
    """Detecta páginas de desafio anti-bot (Cloudflare, DDoS-Guard etc.)."""
    lowered = html.lower()
    return any(
        marker in lowered
        for marker in (
            "just a moment",
            "checking your browser",
            "cf-browser-verification",
            "ddos-guard",
            "attention required",
        )
    )


@dataclass
class SeedCandidate:
    """Candidato a provedor vindo de um diretório-semente."""

    name: str
    domain: str | None
    url: str
    source: str
    country: str | None = None
    asn: int | None = None


@dataclass
class SeedCollector:
    """Coleta candidatos dos diretórios-semente, com registro de cobertura."""

    settings: Settings | None = None

    def __post_init__(self) -> None:
        if self.settings is None:
            self.settings = get_settings()

    @property
    def live_enabled(self) -> bool:
        return bool(self.settings and self.settings.enable_live_discovery)

    def _fetch(self, url: str) -> str | None:
        try:
            with httpx.Client(
                headers={"User-Agent": self.settings.http_user_agent},
                timeout=self.settings.http_timeout_seconds,
                follow_redirects=True,
            ) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.text
        except httpx.HTTPError as exc:
            logger.warning("falha ao coletar semente %s: %s", url, exc)
            return None

    def _fetch_playwright(self, url: str) -> tuple[str | None, str | None]:
        """Renderiza a página em Chromium headless (fallback anti-bot).

        Retorna ``(html, erro)``. Quando o site responde 403 para GET simples,
        o navegador real costuma passar; se o desafio anti-bot persistir, o
        erro é descrito para o registro de cobertura.
        """
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None, "playwright não instalado"
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    headless=True,
                    args=[
                        "--disable-blink-features=AutomationControlled",
                        "--no-sandbox",
                    ],
                )
                try:
                    context = browser.new_context(
                        user_agent=(
                            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                        ),
                        viewport={"width": 1366, "height": 900},
                        locale="en-US",
                    )
                    context.add_init_script(
                        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
                    )
                    page = context.new_page()
                    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
                    # Janela para o desafio de JS se resolver e a lista hidratar.
                    page.wait_for_timeout(8000)
                    status = response.status if response else None
                    html = page.content()
                    if (status is None or status >= 400) and _looks_like_challenge(html):
                        # Segunda chance: alguns desafios se resolvem com mais tempo.
                        page.wait_for_timeout(10000)
                        status2 = page.evaluate("document.readyState")
                        html = page.content()
                        if _looks_like_challenge(html):
                            return None, f"desafio anti-bot persistente (HTTP {status}, {status2})"
                    return html, None
                finally:
                    browser.close()
        except Exception as exc:  # playwright tem hierarquia de erros própria
            return None, str(exc)[:300]

    def collect_ohmyvps(self) -> list[SeedCandidate]:
        """Extrai provedores listados no Oh My VPS (diretório internacional)."""
        candidates: list[SeedCandidate] = []
        if not self.live_enabled:
            return candidates
        html = self._fetch(OHMYVPS_URL)
        engine = "seed_http"
        if not html:
            record_search(
                query="Oh My VPS", engine="seed_http", source_kind="seed",
                target_url=OHMYVPS_URL, status="error", detail="falha no GET",
            )
            html, pw_error = self._fetch_playwright(OHMYVPS_URL)
            engine = "seed_playwright"
            if not html:
                record_search(
                    query="Oh My VPS", engine=engine, source_kind="seed",
                    target_url=OHMYVPS_URL, status="error",
                    detail=pw_error or "falha no navegador",
                )
                return candidates
        soup = BeautifulSoup(html, "html.parser")
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = anchor["href"]
            if not href.startswith("http"):
                continue
            domain = extract_domain(href)
            if not domain or domain in _NON_PROVIDER_DOMAINS or domain in seen:
                continue
            name = anchor.get_text(strip=True) or domain
            seen.add(domain)
            candidates.append(
                SeedCandidate(name=name[:200], domain=domain, url=href, source="Oh My VPS")
            )
        record_search(
            query="Oh My VPS", engine=engine, source_kind="seed",
            target_url=OHMYVPS_URL, results_count=len(candidates),
            status="ok" if candidates else "no_results",
        )
        logger.info("[semente/Oh My VPS] %d candidatos (%s).", len(candidates), engine)
        return candidates

    def collect_lowendtalk(self, max_pages: int = 2) -> list[SeedCandidate]:
        """Extrai candidatos do Provider Directory do LowEndTalk.

        Os títulos das discussões seguem o padrão "[Oferta] Provedor — ...";
        o nome do provedor é extraído do título e o domínio, quando presente
        no texto, vira candidato direto. Discussões sem domínio entram como
        candidato por nome (resolvido depois pela investigação).
        """
        candidates: list[SeedCandidate] = []
        if not self.live_enabled:
            return candidates
        seen_names: set[str] = set()
        for page in range(1, max_pages + 1):
            url = f"{LOWENDTALK_PROVIDERS_URL}/p{page}" if page > 1 else LOWENDTALK_PROVIDERS_URL
            html = self._fetch(url)
            engine = "seed_http"
            if not html:
                record_search(
                    query=f"LowEndTalk p{page}", engine="seed_http", source_kind="seed",
                    target_url=url, status="error", detail="falha no GET",
                )
                html, pw_error = self._fetch_playwright(url)
                engine = "seed_playwright"
                if not html:
                    record_search(
                        query=f"LowEndTalk p{page}", engine=engine, source_kind="seed",
                        target_url=url, status="error",
                        detail=pw_error or "falha no navegador",
                    )
                    continue
            soup = BeautifulSoup(html, "html.parser")
            count_before = len(candidates)
            for anchor in soup.find_all("a", href=True):
                href = anchor["href"]
                if "/discussion/" not in href:
                    continue
                title = anchor.get_text(strip=True)
                if not title or len(title) < 4:
                    continue
                domain = extract_domain(title)
                name = title[:200]
                key = (domain or name).lower()
                if key in seen_names:
                    continue
                seen_names.add(key)
                candidates.append(
                    SeedCandidate(
                        name=name,
                        domain=domain,
                        url=urljoin("https://lowendtalk.com", href),
                        source="LowEndTalk",
                    )
                )
            record_search(
                query=f"LowEndTalk p{page}", engine=engine, source_kind="seed",
                target_url=url, results_count=len(candidates) - count_before,
                status="ok",
            )
        logger.info("[semente/LowEndTalk] %d candidatos.", len(candidates))
        return candidates

    def _collect_link_directory(
        self, url: str, source_name: str, query_label: str
    ) -> list[SeedCandidate]:
        """Coleta genérica de diretório: extrai links externos para provedores.

        Tenta o GET simples; se o site responde 403, cai para o Chromium
        headless. Ambos os passos são registrados na cobertura.
        """
        candidates: list[SeedCandidate] = []
        if not self.live_enabled:
            return candidates
        html = self._fetch(url)
        engine = "seed_http"
        if not html:
            record_search(
                query=query_label, engine="seed_http", source_kind="seed",
                target_url=url, status="error", detail="falha no GET",
            )
            html, pw_error = self._fetch_playwright(url)
            engine = "seed_playwright"
            if not html:
                record_search(
                    query=query_label, engine=engine, source_kind="seed",
                    target_url=url, status="error",
                    detail=pw_error or "falha no navegador",
                )
                return candidates
        soup = BeautifulSoup(html, "html.parser")
        anchors = soup.find_all("a", href=True)
        if len(anchors) < 10 and engine == "seed_http":
            # HTML quase sem links = shell de SPA: o conteúdo real vem de JS.
            pw_html, pw_error = self._fetch_playwright(url)
            if pw_html:
                record_search(
                    query=query_label, engine="seed_http", source_kind="seed",
                    target_url=url, status="no_results",
                    detail="shell de SPA sem links; conteúdo via navegador",
                )
                engine = "seed_playwright"
                soup = BeautifulSoup(pw_html, "html.parser")
                anchors = soup.find_all("a", href=True)
            else:
                logger.info("[semente/%s] shell de SPA; navegador falhou: %s",
                            source_name, pw_error)
        seen: set[str] = set()
        base_domain = extract_domain(url)
        for anchor in anchors:
            href = anchor["href"]
            if not href.startswith("http"):
                continue
            domain = extract_domain(href)
            if not domain or domain == base_domain:
                continue
            if domain in _NON_PROVIDER_DOMAINS or domain in seen:
                continue
            if base_domain and any(
                marker in href for marker in _AFFILIATE_PATH_MARKERS
            ):
                continue
            name = anchor.get_text(strip=True) or domain
            seen.add(domain)
            candidates.append(
                SeedCandidate(name=name[:200], domain=domain, url=href, source=source_name)
            )
        record_search(
            query=query_label, engine=engine, source_kind="seed",
            target_url=url, results_count=len(candidates),
            status="ok" if candidates else "no_results",
        )
        logger.info("[semente/%s] %d candidatos (%s).", source_name, len(candidates), engine)
        return candidates

    def collect_lowendbox(self, max_pages: int = 2, page_cap: int = 50) -> list[SeedCandidate]:
        """Ofertas do LowEndBox (blog de ofertas VPS, substituto do LowEndTalk).

        Paginação incremental: as páginas já coletadas em rodadas anteriores
        (registradas na cobertura) são puladas, e cada rodada avança mais
        ``max_pages`` no arquivo de ofertas. Os posts linkam diretamente os
        sites dos provedores; links de redirect/afiliado do próprio domínio
        são ignorados.
        """
        candidates: list[SeedCandidate] = []
        collected = 0
        page = 0
        while collected < max_pages and page < page_cap:
            page += 1
            label = f"LowEndBox p{page}"
            if was_executed(label, None, "seed_http", "seed") or was_executed(
                label, None, "seed_playwright", "seed"
            ):
                continue
            if collected:
                time.sleep(3)  # respiro entre páginas do mesmo site
            url = LOWENDBOX_URL if page == 1 else f"{LOWENDBOX_URL}page/{page}/"
            candidates.extend(self._collect_link_directory(url, "LowEndBox", label))
            collected += 1
        return candidates

    def collect_serverbench(self) -> list[SeedCandidate]:
        """Provedores listados no ServerBench (benchmarks de VPS)."""
        return self._collect_link_directory(SERVERBENCH_URL, "ServerBench", "ServerBench")

    def collect_peeringdb(self, country_iso: str, limit: int = 60) -> list[SeedCandidate]:
        """Redes do PeeringDB com site próprio em um país (expansão por infra).

        Devolve redes com ASN e website — candidatos estruturados que já
        entram na investigação com ASN identificado.
        """
        candidates: list[SeedCandidate] = []
        if not self.live_enabled:
            return candidates
        url = f"{PEERINGDB_API}/net"
        try:
            with httpx.Client(
                headers={"User-Agent": self.settings.http_user_agent},
                timeout=self.settings.http_timeout_seconds,
            ) as client:
                response = client.get(
                    url, params={"org__country": country_iso, "website__present": "1"}
                )
                response.raise_for_status()
                data = response.json().get("data", [])
        except (httpx.HTTPError, ValueError) as exc:
            record_search(
                query=f"PeeringDB {country_iso}", engine="peeringdb_api",
                source_kind="seed", target_url=url, status="error", detail=str(exc),
            )
            logger.warning("falha PeeringDB %s: %s", country_iso, exc)
            return candidates
        for net in data[:limit]:
            website = (net.get("website") or "").strip()
            domain = extract_domain(website) if website else None
            if not domain or domain in _NON_PROVIDER_DOMAINS:
                continue
            candidates.append(
                SeedCandidate(
                    name=(net.get("name") or domain)[:200],
                    domain=domain,
                    url=website,
                    source=f"PeeringDB/{country_iso}",
                    asn=net.get("asn"),
                )
            )
        record_search(
            query=f"PeeringDB {country_iso}", engine="peeringdb_api",
            source_kind="seed", target_url=url, results_count=len(candidates),
            status="ok" if candidates else "no_results",
        )
        logger.info("[semente/PeeringDB %s] %d redes com site.", country_iso, len(candidates))
        return candidates

    def collect_all(self, country_iso_map: dict[str, str]) -> list[SeedCandidate]:
        """Coleta todas as sementes: diretórios gerais + PeeringDB por país."""
        all_candidates = self.collect_ohmyvps()
        all_candidates.extend(self.collect_lowendtalk())
        all_candidates.extend(self.collect_lowendbox())
        all_candidates.extend(self.collect_serverbench())
        for country, iso in country_iso_map.items():
            batch = self.collect_peeringdb(iso)
            for candidate in batch:
                candidate.country = country
            all_candidates.extend(batch)
        return all_candidates
