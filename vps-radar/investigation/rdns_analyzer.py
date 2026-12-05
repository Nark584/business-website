"""Análise de suporte a rDNS/PTR por documentação.

Verifica, nos textos publicados pelo provedor, se é possível configurar o
DNS reverso (ideal: pelo próprio painel de controle). Nenhum teste é feito
contra IPs de terceiros: a avaliação usa somente documentação pública ou o
PTR de um IP informado voluntariamente pelo usuário.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import dns.exception
import dns.resolver

logger = logging.getLogger(__name__)

_RDNS_PANEL_PATTERNS = re.compile(
    r"(reverse dns|rdns|ptr record|ptr entry|dns reverso|registro ptr|"
    r"dns inverso|registro ptr|reverse zone|zona reversa).{0,80}"
    r"(control panel|dashboard|painel|panel|client area|área do cliente|"
    r"self-?service|autogestion|selbst|panneau)|"
    r"(set|configure|change|edit|manage).{0,40}(reverse dns|rdns|ptr)",
    re.IGNORECASE,
)

_RDNS_SUPPORT_PATTERNS = re.compile(
    r"(reverse dns|rdns|ptr record|dns reverso|registro ptr|dns inverso).{0,80}"
    r"(available|supported|we (can|will) (set|configure)|on request|"
    r"disponível|disponivel|suportado|mediante solicita|bajo petici|"
    r"auf anfrage|sur demande|na pro[śs]b|la cerere)",
    re.IGNORECASE,
)


@dataclass
class RDNSAssessment:
    """Resultado da análise de rDNS com evidências."""

    configurable: str = "não documentado"  # sim / sob solicitação / não documentado
    via_panel: str = "não documentado"     # sim / não / não documentado
    evidence: list[str] = field(default_factory=list)


def assess_rdns_support(texts: list[str]) -> RDNSAssessment:
    """Classifica o suporte a rDNS/PTR a partir de trechos publicados."""
    assessment = RDNSAssessment()
    for text in texts:
        if not text:
            continue
        panel_match = _RDNS_PANEL_PATTERNS.search(text)
        if panel_match:
            start = max(0, panel_match.start() - 60)
            assessment.evidence.append(text[start : panel_match.end() + 60].strip())
            assessment.configurable = "sim"
            assessment.via_panel = "sim"
            return assessment
        support_match = _RDNS_SUPPORT_PATTERNS.search(text)
        if support_match:
            start = max(0, support_match.start() - 60)
            assessment.evidence.append(text[start : support_match.end() + 60].strip())
            assessment.configurable = "sob solicitação"
    return assessment


def lookup_ptr(ip: str) -> str | None:
    """PTR de um IP informado pelo usuário (ex.: no roteiro de auditoria).

    Usado apenas com IPs do próprio usuário ou publicados pelo provedor —
    nunca para enumerar faixas de terceiros.
    """
    try:
        answers = dns.resolver.resolve_address(ip)
        return str(answers[0]).rstrip(".")
    except (dns.exception.DNSException, ValueError) as exc:
        logger.warning("falha ao consultar PTR de %s: %s", ip, exc)
        return None
