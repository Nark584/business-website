"""Investigação de infraestrutura e redes (estratégia C da especificação).

Clientes reais para as APIs públicas RIPEstat, PeeringDB e RDAP, usados para
identificar ASN, organizações relacionadas, datacenters e registros de um
provedor descoberto. Todas as consultas são a APIs de dados abertos via HTTP
e DNS (Team Cymru para ASN por IP) — nenhuma varredura de portas.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import dns.exception
import dns.resolver
import httpx

from config import Settings, get_settings

logger = logging.getLogger(__name__)

RIPESTAT_BASE = "https://stat.ripe.net/data"
PEERINGDB_BASE = "https://www.peeringdb.com/api"
RDAP_BOOTSTRAP = "https://rdap.org"


@dataclass
class NetworkProfile:
    """Perfil de rede de um provedor/domínio investigado."""

    domain: str | None = None
    ips: list[str] = field(default_factory=list)
    asn: int | None = None
    as_name: str | None = None
    announced_prefixes: list[str] = field(default_factory=list)
    peeringdb_name: str | None = None
    peeringdb_ixps: list[str] = field(default_factory=list)
    peeringdb_facilities: list[str] = field(default_factory=list)
    rdap_registrar: str | None = None
    rdap_created: str | None = None
    errors: list[str] = field(default_factory=list)


class RIPEstatClient:
    """Cliente da API pública do RIPEstat (ASNs, redes, organizações)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def _get(self, path: str, params: dict) -> dict:
        with httpx.Client(
            headers={"User-Agent": self.settings.http_user_agent},
            timeout=self.settings.http_timeout_seconds,
        ) as client:
            response = client.get(f"{RIPESTAT_BASE}/{path}/data.json", params=params)
            response.raise_for_status()
            return response.json().get("data", {})

    def as_overview(self, asn: int) -> dict:
        """Visão geral do ASN (nome/detentor do bloco)."""
        return self._get("as-overview", {"resource": f"AS{asn}"})

    def announced_prefixes(self, asn: int) -> list[str]:
        """Prefixos anunciados pelo ASN."""
        data = self._get("announced-prefixes", {"resource": f"AS{asn}"})
        return [p.get("prefix", "") for p in data.get("prefixes", []) if p.get("prefix")]

    def asn_neighbours(self, asn: int) -> list[int]:
        """ASNs vizinhos (organizações relacionadas no mesmo ambiente)."""
        data = self._get("asn-neighbours", {"resource": f"AS{asn}"})
        return [n.get("asn") for n in data.get("neighbours", []) if n.get("asn")]

    def prefix_overview(self, prefix: str) -> dict:
        """Visão geral de um prefixo (ASN de origem etc.)."""
        return self._get("prefix-overview", {"resource": prefix})


class PeeringDBClient:
    """Cliente da API pública do PeeringDB (redes, IXPs, datacenters)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def _get(self, path: str, params: dict) -> list[dict]:
        with httpx.Client(
            headers={"User-Agent": self.settings.http_user_agent},
            timeout=self.settings.http_timeout_seconds,
        ) as client:
            response = client.get(f"{PEERINGDB_BASE}/{path}", params=params)
            response.raise_for_status()
            return response.json().get("data", [])

    def network_by_asn(self, asn: int) -> dict | None:
        """Registro da rede pelo ASN."""
        entries = self._get("net", {"asn": asn})
        return entries[0] if entries else None

    def facilities_of_network(self, net_id: int) -> list[str]:
        """Nomes dos datacenters (facilities) onde a rede está presente."""
        facilities = self._get("netfac", {"net_id": net_id})
        return [str(f.get("name", "")) for f in facilities if f.get("name")]

    def ixps_of_network(self, net_id: int) -> list[str]:
        """Nomes dos IXPs onde a rede participa."""
        ixs = self._get("netixlan", {"net_id": net_id})
        return [str(i.get("name", "")) for i in ixs if i.get("name")]


class RDAPClient:
    """Cliente RDAP (registro de domínios e recursos de internet)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def domain(self, domain: str) -> dict:
        """Registro RDAP do domínio via bootstrap rdap.org."""
        with httpx.Client(
            headers={"User-Agent": self.settings.http_user_agent},
            timeout=self.settings.http_timeout_seconds,
            follow_redirects=True,
        ) as client:
            response = client.get(f"{RDAP_BOOTSTRAP}/domain/{domain}")
            response.raise_for_status()
            return response.json()


def resolve_ips(domain: str) -> list[str]:
    """Resolve registros A do domínio via DNS (consulta simples, não varredura)."""
    try:
        answers = dns.resolver.resolve(domain, "A", lifetime=10)
        return [rdata.address for rdata in answers]
    except (dns.exception.DNSException, ValueError) as exc:
        logger.warning("falha ao resolver %s: %s", domain, exc)
        return []


def asn_for_ip(ip: str) -> tuple[int | None, str | None]:
    """ASN e nome do bloco de um IP, via DNS do Team Cymru (whois sobre DNS)."""
    reversed_ip = ".".join(reversed(ip.split(".")))
    query = f"{reversed_ip}.origin.asn.cymru.com"
    try:
        answers = dns.resolver.resolve(query, "TXT", lifetime=10)
        record = str(answers[0]).strip('"')
        asn_text = record.split("|")[0].strip()
        return int(asn_text), None
    except (dns.exception.DNSException, ValueError) as exc:
        logger.warning("falha ao consultar ASN de %s: %s", ip, exc)
        return None, None


@dataclass
class NetworkAnalyzer:
    """Orquestra RIPEstat, PeeringDB e RDAP para montar o perfil de rede."""

    settings: Settings | None = None

    def __post_init__(self) -> None:
        if self.settings is None:
            self.settings = get_settings()
        self.ripestat = RIPEstatClient(self.settings)
        self.peeringdb = PeeringDBClient(self.settings)
        self.rdap = RDAPClient(self.settings)

    @property
    def live_enabled(self) -> bool:
        return bool(self.settings and self.settings.enable_live_discovery)

    def analyze(self, domain: str) -> NetworkProfile:
        """Monta o perfil de rede do domínio do provedor.

        Em modo simulado (descoberta ao vivo desligada), retorna perfil vazio
        — nenhuma consulta de rede é feita.
        """
        profile = NetworkProfile(domain=domain)
        if not self.live_enabled:
            logger.info("descoberta ao vivo desligada; análise de rede ignorada.")
            return profile

        profile.ips = resolve_ips(domain)
        if profile.ips:
            profile.asn, _ = asn_for_ip(profile.ips[0])

        if profile.asn:
            try:
                overview = self.ripestat.as_overview(profile.asn)
                profile.as_name = overview.get("holder")
            except httpx.HTTPError as exc:
                profile.errors.append(f"RIPEstat as-overview: {exc}")
            try:
                profile.announced_prefixes = self.ripestat.announced_prefixes(profile.asn)[:20]
            except httpx.HTTPError as exc:
                profile.errors.append(f"RIPEstat announced-prefixes: {exc}")
            try:
                net = self.peeringdb.network_by_asn(profile.asn)
                if net:
                    profile.peeringdb_name = net.get("name")
                    net_id = net.get("id")
                    if net_id:
                        profile.peeringdb_facilities = self.peeringdb.facilities_of_network(net_id)
                        profile.peeringdb_ixps = self.peeringdb.ixps_of_network(net_id)
            except httpx.HTTPError as exc:
                profile.errors.append(f"PeeringDB: {exc}")

        try:
            rdap_data = self.rdap.domain(domain)
            entities = rdap_data.get("entities", [])
            for entity in entities:
                if "registrar" in entity.get("roles", []):
                    profile.rdap_registrar = entity.get("vcardArray", [None, []])[1]
                    break
            for event in rdap_data.get("events", []):
                if event.get("eventAction") == "registration":
                    profile.rdap_created = event.get("eventDate")
        except httpx.HTTPError as exc:
            profile.errors.append(f"RDAP: {exc}")

        return profile
