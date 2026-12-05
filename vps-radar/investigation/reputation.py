"""Consulta de reputação em DNSBLs.

GUARDRAIL: as consultas são feitas SOMENTE sobre IPs ou faixas informados
pelo próprio provedor (ex.: prefixos publicados na documentação) ou pelo
usuário (ex.: o IP da VPS candidata no script de auditoria). Este módulo
nunca descobre blocos por conta própria e nunca faz varredura de portas em
redes de terceiros — as consultas são registros DNS TXT/A de listas públicas
de reputação.
"""

from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass, field

import dns.exception
import dns.resolver

logger = logging.getLogger(__name__)

# DNSBLs consultadas (as mesmas do script de auditoria da VPS).
DNSBLS: tuple[str, ...] = (
    "zen.spamhaus.org",
    "bl.spamcop.net",
    "b.barracudacentral.org",
)

# Teto de segurança: nunca consultar mais do que este número de IPs de uma
# faixa informada, para não gerar carga indevida nas listas.
MAX_IPS_PER_RANGE = 16


@dataclass
class DNSBLResult:
    """Resultado da consulta de um IP em uma DNSBL."""

    ip: str
    dnsbl: str
    listed: bool
    detail: str = ""


@dataclass
class ReputationReport:
    """Consolidado de reputação de um conjunto de IPs."""

    results: list[DNSBLResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def listed_count(self) -> int:
        return sum(1 for r in self.results if r.listed)

    @property
    def summary(self) -> str:
        if not self.results:
            return "não avaliado (nenhum IP informado pelo provedor ou usuário)"
        if self.listed_count:
            ips = sorted({r.ip for r in self.results if r.listed})
            return f"{self.listed_count} listagem(ões) em DNSBL para: {', '.join(ips)}"
        return "nenhuma listagem nas DNSBLs consultadas"


def check_ip_dnsbl(ip: str, dnsbls: tuple[str, ...] = DNSBLS) -> list[DNSBLResult]:
    """Consulta um IP informado nas DNSBLs configuradas."""
    results: list[DNSBLResult] = []
    try:
        packed = ipaddress.ip_address(ip)
    except ValueError:
        return [DNSBLResult(ip=ip, dnsbl=d, listed=False, detail="IP inválido") for d in dnsbls]
    if packed.version != 4:
        return [DNSBLResult(ip=ip, dnsbl=d, listed=False, detail="somente IPv4") for d in dnsbls]

    reversed_ip = ".".join(reversed(ip.split(".")))
    for dnsbl in dnsbls:
        query = f"{reversed_ip}.{dnsbl}"
        try:
            answers = dns.resolver.resolve(query, "A", lifetime=8)
            detail = "; ".join(str(a) for a in answers)
            results.append(DNSBLResult(ip=ip, dnsbl=dnsbl, listed=True, detail=detail))
        except dns.resolver.NXDOMAIN:
            results.append(DNSBLResult(ip=ip, dnsbl=dnsbl, listed=False))
        except dns.exception.DNSException as exc:
            results.append(DNSBLResult(ip=ip, dnsbl=dnsbl, listed=False, detail=f"erro: {exc}"))
    return results


def check_range_dnsbl(
    network: str, dnsbls: tuple[str, ...] = DNSBLS, max_ips: int = MAX_IPS_PER_RANGE
) -> ReputationReport:
    """Consulta uma faixa informada (CIDR), limitada a ``max_ips`` endereços.

    Para faixas grandes, amostra os primeiros endereços — o objetivo é ter um
    indício de reputação, não varrer o bloco.
    """
    report = ReputationReport()
    try:
        net = ipaddress.ip_network(network, strict=False)
    except ValueError:
        report.errors.append(f"faixa inválida: {network}")
        return report
    if net.version != 4:
        report.errors.append("somente faixas IPv4 são suportadas")
        return report

    hosts = [str(ip) for ip in net.hosts()][:max_ips] or [str(net.network_address)]
    for ip in hosts:
        report.results.extend(check_ip_dnsbl(ip, dnsbls))
    return report


def assess_reputation(ips_or_ranges: list[str]) -> ReputationReport:
    """Consolida a reputação dos IPs/faixas informados.

    Entradas aceitas: "203.0.113.10" ou "203.0.113.0/24". Lista vazia gera
    relatório "não avaliado" — nunca inventar reputação sem evidência.
    """
    consolidated = ReputationReport()
    for item in ips_or_ranges:
        item = item.strip()
        if not item:
            continue
        if "/" in item:
            partial = check_range_dnsbl(item)
            consolidated.results.extend(partial.results)
            consolidated.errors.extend(partial.errors)
        else:
            consolidated.results.extend(check_ip_dnsbl(item))
    return consolidated
