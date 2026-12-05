"""Investigação por provedor: coleta páginas públicas e preenche a ficha.

A partir do domínio oficial, coleta a página inicial e páginas de política
(acceptable use, termos, FAQ), extrai os sinais dos 18 campos da ficha e
registra cada dado com sua fonte. Não inventa informações ausentes: campos
sem evidência ficam vazios/``não documentado``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field as dc_field
from datetime import datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from config import Settings, get_settings
from database.models import CONFIDENCE_LEVELS, SOURCE_TYPES
from investigation.network_analyzer import NetworkAnalyzer, NetworkProfile
from investigation.rdns_analyzer import RDNSAssessment, assess_rdns_support
from investigation.smtp_policy import (
    PolicyClassification,
    classify_port25,
    find_policy_pages,
)

logger = logging.getLogger(__name__)

CONF_CONFIRMED, CONF_DOCUMENTED, CONF_UNCONFIRMED, CONF_INCOMPATIBLE = CONFIDENCE_LEVELS
TYPE_OFFICIAL, TYPE_COMMUNITY, TYPE_THIRD_PARTY = SOURCE_TYPES

# Caminhos comuns de políticas/termos — tentados apenas dentro do próprio site
# do provedor (páginas públicas, sem autenticação, sem enumeração agressiva).
POLICY_PATHS = (
    "/acceptable-use-policy",
    "/aup",
    "/terms",
    "/terms-of-service",
    "/tos",
    "/policies",
    "/acceptable-use",
    "/abuse",
    "/faq",
    "/politica-de-uso",
    "/termos",
)

_EMAIL_PATTERNS = re.compile(
    r"[\w.+-]+@[\w-]+\.[\w.-]+", re.IGNORECASE
)

_PRICE_PATTERN = re.compile(
    r"(€|\$|R\$|£|zł|lei)\s?\d+([.,]\d+)?(\s?/\s?(mo|mês|mes|month|monat|mois))?",
    re.IGNORECASE,
)


@dataclass
class EvidenceDraft:
    """Uma evidência coletada, pronta para virar registro de ``Source``."""

    url: str
    excerpt: str
    source_type: str = TYPE_OFFICIAL
    confidence: str = CONF_DOCUMENTED
    field: str | None = None
    consulted_at: datetime = dc_field(default_factory=datetime.utcnow)


@dataclass
class ProviderDraft:
    """Ficha preliminar de um provedor (antes de pontuação e persistência)."""

    name: str
    domain: str
    country: str
    countries_active: str | None = None
    datacenters: str | None = None
    asn: int | None = None
    vps_plans: str | None = None
    price_notes: str | None = None
    dedicated_ipv4: str | None = None
    additional_ip_price: str | None = None
    outbound_smtp_policy: str | None = None
    smtp_status: str = "Não documentado"
    rdns_ptr: str | None = None
    ptr_panel: str | None = None
    acceptable_use_policy: str | None = None
    email_authorization_procedure: str | None = None
    reputation_history: str | None = None
    official_contact: str | None = None
    source_url: str | None = None
    sources: list[EvidenceDraft] = dc_field(default_factory=list)
    network_profile: NetworkProfile | None = None
    smtp_classification: PolicyClassification | None = None
    rdns_assessment: RDNSAssessment | None = None


@dataclass
class ProviderAnalyzer:
    """Coleta e analisa as páginas públicas de um provedor."""

    settings: Settings | None = None

    def __post_init__(self) -> None:
        if self.settings is None:
            self.settings = get_settings()
        self.network_analyzer = NetworkAnalyzer(self.settings)

    @property
    def live_enabled(self) -> bool:
        return bool(self.settings and self.settings.enable_live_discovery)

    def _fetch(self, url: str) -> str | None:
        """GET de uma página pública com identificação e timeout."""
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
            logger.warning("falha ao coletar %s: %s", url, exc)
            return None

    def _discover_policy_links(self, base_url: str, html: str) -> list[str]:
        """Links de política encontrados na página inicial do próprio site."""
        soup = BeautifulSoup(html, "html.parser")
        candidates: list[str] = []
        for anchor in soup.find_all("a", href=True):
            absolute = urljoin(base_url, anchor["href"])
            if urlparse(absolute).netloc != urlparse(base_url).netloc:
                continue
            candidates.append(absolute)
        found = find_policy_pages(candidates)
        for path in POLICY_PATHS:
            candidate = urljoin(base_url, path)
            if candidate not in found:
                found.append(candidate)
        return found[:8]

    @staticmethod
    def _page_text(html: str) -> str:
        return BeautifulSoup(html, "html.parser").get_text(" ", strip=True)

    def analyze(
        self, name: str, domain: str, country: str, discovery_url: str | None = None
    ) -> ProviderDraft:
        """Investiga um provedor e devolve a ficha preliminar com evidências.

        Em modo simulado (descoberta ao vivo desligada), devolve a ficha só
        com os dados informados — nenhuma coleta de rede é feita.
        """
        base_url = f"https://{domain}"
        draft = ProviderDraft(name=name, domain=domain, country=country)
        draft.source_url = discovery_url or base_url
        if not self.live_enabled:
            logger.info("descoberta ao vivo desligada; investigação de %s ignorada.", domain)
            return draft

        policy_texts: list[str] = []
        homepage_html = self._fetch(base_url)
        if homepage_html:
            homepage_text = self._page_text(homepage_html)
            policy_texts.append(homepage_text)
            draft.sources.append(
                EvidenceDraft(
                    url=base_url,
                    excerpt=homepage_text[:500],
                    source_type=TYPE_OFFICIAL,
                    confidence=CONF_DOCUMENTED,
                    field="site",
                )
            )
            emails = sorted(set(_EMAIL_PATTERNS.findall(homepage_text)))
            if emails:
                draft.official_contact = ", ".join(emails[:3])
            prices = _PRICE_PATTERN.findall(homepage_text)
            if prices:
                draft.price_notes = "; ".join("".join(p) for p in prices[:5])

        policy_links = (
            self._discover_policy_links(base_url, homepage_html) if homepage_html else []
        )
        for link in policy_links:
            html = self._fetch(link)
            if not html:
                continue
            text = self._page_text(html)
            policy_texts.append(text)
            draft.sources.append(
                EvidenceDraft(
                    url=link,
                    excerpt=text[:500],
                    source_type=TYPE_OFFICIAL,
                    confidence=CONF_DOCUMENTED,
                    field="política",
                )
            )

        draft.smtp_classification = classify_port25(policy_texts)
        draft.smtp_status = draft.smtp_classification.status
        if draft.smtp_classification.evidence:
            draft.outbound_smtp_policy = " | ".join(
                draft.smtp_classification.evidence[:3]
            )

        draft.rdns_assessment = assess_rdns_support(policy_texts)
        if draft.rdns_assessment.configurable != "não documentado":
            draft.rdns_ptr = draft.rdns_assessment.configurable
            draft.ptr_panel = draft.rdns_assessment.via_panel

        draft.network_profile = self.network_analyzer.analyze(domain)
        if draft.network_profile.asn:
            draft.asn = draft.network_profile.asn
        if draft.network_profile.peeringdb_facilities:
            draft.datacenters = ", ".join(draft.network_profile.peeringdb_facilities[:5])

        if policy_texts:
            combined = " ".join(policy_texts)[:2000]
            draft.acceptable_use_policy = combined[:500]
        return draft
