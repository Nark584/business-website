"""Descoberta por país: buscadores consultados no idioma local de cada região.

Muitos provedores regionais não têm divulgação internacional; por isso as
consultas base são traduzidas/adaptadas para o idioma de cada país antes de
serem enviadas ao ``SearchEngine``.

Cada consulta executada é registrada no rastreamento de cobertura
(``database.coverage``): rodadas seguintes pulam o que já foi pesquisado com
sucesso e retentam o que sofreu rate limit ou erro.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from database.coverage import record_search, was_executed
from discovery.search_engine import SearchEngine, SearchResult

logger = logging.getLogger(__name__)

# Mapa região/idiomas da especificação: para cada país, os idiomas em que as
# pesquisas devem ser feitas (idioma local primeiro, inglês como complemento).
REGION_LANGUAGES: dict[str, list[str]] = {
    # Leste europeu
    "Romênia": ["ro", "en"],
    "Polônia": ["pl", "en"],
    "Bulgária": ["bg", "en"],
    "República Tcheca": ["cs", "en"],
    "Eslováquia": ["sk", "en"],
    # Europa central/ocidental
    "Alemanha": ["de", "en"],
    "Áustria": ["de", "en"],
    "França": ["fr", "en"],
    "Bélgica": ["fr", "nl", "en"],
    "Espanha": ["es", "en"],
    "Portugal": ["pt", "en"],
    "Holanda": ["nl", "en"],
    "Finlândia": ["fi", "en"],
    "Suécia": ["sv", "en"],
    # América Latina
    "Brasil": ["pt", "en"],
    "Argentina": ["es", "en"],
    "Chile": ["es", "en"],
    "México": ["es", "en"],
    "Colômbia": ["es", "en"],
    # Ásia
    "Japão": ["ja", "en"],
    "China": ["zh", "en"],
    "Singapura": ["en", "zh"],
    "Índia": ["en"],
}

# Códigos ISO 3166-1 alfa-2 dos países do mapa (PeeringDB, RDAP, relatórios).
COUNTRY_ISO: dict[str, str] = {
    "Romênia": "RO", "Polônia": "PL", "Bulgária": "BG",
    "República Tcheca": "CZ", "Eslováquia": "SK",
    "Alemanha": "DE", "Áustria": "AT", "França": "FR", "Bélgica": "BE",
    "Espanha": "ES", "Portugal": "PT", "Holanda": "NL",
    "Finlândia": "FI", "Suécia": "SE",
    "Brasil": "BR", "Argentina": "AR", "Chile": "CL", "México": "MX",
    "Colômbia": "CO",
    "Japão": "JP", "China": "CN", "Singapura": "SG", "Índia": "IN",
}

# Pesquisas base da especificação (sempre traduzir/adaptar por país).
BASE_QUERIES: list[str] = [
    "independent VPS hosting providers",
    "regional VPS hosting companies",
    "outbound SMTP VPS hosting policy",
    "dedicated IPv4 VPS providers",
    "self-managed mail server hosting",
    "VPS hosting with custom reverse DNS",
    "small datacenter hosting companies",
]

# Traduções das pesquisas base por idioma. Idiomas sem tradução revisada
# caem no fallback: consulta em inglês + nome do país (a tradução automática
# por IA pode ser ligada depois via ``ai_researcher``).
QUERY_TRANSLATIONS: dict[str, dict[str, str]] = {
    "pt": {
        "independent VPS hosting providers": "provedores independentes de hospedagem VPS",
        "regional VPS hosting companies": "empresas regionais de hospedagem VPS",
        "outbound SMTP VPS hosting policy": "política de SMTP de saída hospedagem VPS",
        "dedicated IPv4 VPS providers": "provedores VPS com IPv4 dedicado",
        "self-managed mail server hosting": "hospedagem de servidor de e-mail autogerenciado",
        "VPS hosting with custom reverse DNS": "hospedagem VPS com DNS reverso personalizado",
        "small datacenter hosting companies": "pequenas empresas de datacenter e hospedagem",
    },
    "es": {
        "independent VPS hosting providers": "proveedores independientes de alojamiento VPS",
        "regional VPS hosting companies": "empresas regionales de alojamiento VPS",
        "outbound SMTP VPS hosting policy": "política de SMTP saliente alojamiento VPS",
        "dedicated IPv4 VPS providers": "proveedores VPS con IPv4 dedicada",
        "self-managed mail server hosting": "alojamiento de servidor de correo autogestionado",
        "VPS hosting with custom reverse DNS": "alojamiento VPS con DNS inverso personalizado",
        "small datacenter hosting companies": "pequeñas empresas de centro de datos y alojamiento",
    },
    "de": {
        "independent VPS hosting providers": "unabhängige VPS-Hosting-Anbieter",
        "regional VPS hosting companies": "regionale VPS-Hosting-Unternehmen",
        "outbound SMTP VPS hosting policy": "ausgehende SMTP-Richtlinie VPS-Hosting",
        "dedicated IPv4 VPS providers": "VPS-Anbieter mit dedizierter IPv4",
        "self-managed mail server hosting": "selbstverwaltetes Mailserver-Hosting",
        "VPS hosting with custom reverse DNS": "VPS-Hosting mit eigenem Reverse-DNS",
        "small datacenter hosting companies": "kleine Rechenzentrums- und Hosting-Unternehmen",
    },
    "fr": {
        "independent VPS hosting providers": "hébergeurs VPS indépendants",
        "regional VPS hosting companies": "sociétés régionales d'hébergement VPS",
        "outbound SMTP VPS hosting policy": "politique SMTP sortant hébergement VPS",
        "dedicated IPv4 VPS providers": "hébergeurs VPS avec IPv4 dédiée",
        "self-managed mail server hosting": "hébergement de serveur de messagerie autogéré",
        "VPS hosting with custom reverse DNS": "hébergement VPS avec DNS inversé personnalisé",
        "small datacenter hosting companies": "petites sociétés de datacenter et d'hébergement",
    },
    "pl": {
        "independent VPS hosting providers": "niezależni dostawcy hostingu VPS",
        "regional VPS hosting companies": "regionalne firmy hostingowe VPS",
        "outbound SMTP VPS hosting policy": "polityka wychodzącego SMTP hosting VPS",
        "dedicated IPv4 VPS providers": "dostawcy VPS z dedykowanym IPv4",
        "self-managed mail server hosting": "hosting własnego serwera pocztowego",
        "VPS hosting with custom reverse DNS": "hosting VPS z własnym odwrotnym DNS",
        "small datacenter hosting companies": "małe firmy centrów danych i hostingu",
    },
    "ro": {
        "independent VPS hosting providers": "furnizori independenți de găzduire VPS",
        "regional VPS hosting companies": "companii regionale de găzduire VPS",
        "outbound SMTP VPS hosting policy": "politica SMTP de ieșire găzduire VPS",
        "dedicated IPv4 VPS providers": "furnizori VPS cu IPv4 dedicat",
        "self-managed mail server hosting": "găzduire server de e-mail autoadministrat",
        "VPS hosting with custom reverse DNS": "găzduire VPS cu DNS invers personalizat",
        "small datacenter hosting companies": "mici companii de centre de date și găzduire",
    },
}


def translate_query(query: str, language: str) -> str:
    """Retorna a consulta no idioma pedido; cai para o inglês se faltar tradução."""
    return QUERY_TRANSLATIONS.get(language, {}).get(query, query)


def queries_with_languages(country: str) -> list[tuple[str, str]]:
    """Consultas de um país como pares (consulta, idioma)."""
    languages = REGION_LANGUAGES.get(country, ["en"])
    pairs: list[tuple[str, str]] = []
    for language in languages:
        for base_query in BASE_QUERIES:
            localized = translate_query(base_query, language)
            if language == "en":
                pairs.append((f"{localized} {country}", language))
            else:
                pairs.append((localized, language))
    return pairs


@dataclass
class CountrySearch:
    """Monta e executa as buscas de um país nos idiomas da sua região."""

    engine: SearchEngine

    def queries_for_country(self, country: str) -> list[str]:
        return [query for query, _ in queries_with_languages(country)]

    def search_country(self, country: str, max_per_query: int | None = None) -> list[SearchResult]:
        """Executa as buscas do país, pulando o já coberto e registrando tudo."""
        seen: set[str] = set()
        results: list[SearchResult] = []
        all_engines = self.engine.provider_names
        for query, language in queries_with_languages(country):
            pending_engines = [
                name
                for name in all_engines
                if not was_executed(query, country, name, "search")
            ]
            if not pending_engines:
                logger.info("[%s] já coberta, pulando: %s", country, query)
                continue
            found, statuses = self.engine.search_detailed(
                query, max_per_query, only=pending_engines
            )
            for engine_name, (count, status, detail) in statuses.items():
                record_search(
                    query=query,
                    country=country,
                    language=language,
                    engine=engine_name,
                    source_kind="search",
                    results_count=count,
                    status=status,
                    detail=detail,
                )
            for result in found:
                key = result.url.strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    results.append(result)
        logger.info("[%s] %d resultados únicos.", country, len(results))
        return results

    def search_target_countries(
        self, countries: list[str] | None = None
    ) -> dict[str, list[SearchResult]]:
        """Roda a descoberta para os países-alvo (ou todos do mapa)."""
        targets = countries or list(REGION_LANGUAGES)
        return {country: self.search_country(country) for country in targets}
