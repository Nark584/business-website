"""Descoberta por país: buscadores consultados no idioma local de cada região.

Muitos provedores regionais não têm divulgação internacional; por isso as
consultas base são traduzidas/adaptadas para o idioma de cada país antes de
serem enviadas ao ``SearchEngine``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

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


@dataclass
class CountrySearch:
    """Monta e executa as buscas de um país nos idiomas da sua região."""

    engine: SearchEngine

    def queries_for_country(self, country: str) -> list[str]:
        languages = REGION_LANGUAGES.get(country, ["en"])
        queries: list[str] = []
        for language in languages:
            for base_query in BASE_QUERIES:
                localized = translate_query(base_query, language)
                if language == "en":
                    queries.append(f"{localized} {country}")
                else:
                    queries.append(localized)
        return queries

    def search_country(self, country: str, max_per_query: int | None = None) -> list[SearchResult]:
        """Executa todas as buscas do país e deduplica por URL."""
        seen: set[str] = set()
        results: list[SearchResult] = []
        for query in self.queries_for_country(country):
            for result in self.engine.search_all(query, max_per_query):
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
