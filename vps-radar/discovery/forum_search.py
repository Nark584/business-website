"""Descoberta em diretórios pouco explorados e comunidades/fóruns regionais.

Os diretórios são usados como SEMENTES, não como resultado final: cada nome
encontrado passa pela investigação e deduplicação antes de entrar na base.

Consultas executadas são registradas no rastreamento de cobertura
(``database.coverage``, source_kind ``forum``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from database.coverage import record_search, was_executed
from discovery.search_engine import SearchEngine, SearchResult

logger = logging.getLogger(__name__)

# Diretórios-semente da especificação (estratégia B).
SEED_DIRECTORIES: dict[str, str] = {
    "Oh My VPS": "https://ohmyvps.com/",
    "LowEndTalk — Provider Directory": "https://lowendtalk.com/categories/providers",
    "PeeringDB": "https://www.peeringdb.com/",
}

# Fóruns/comunidades regionais (estratégia D). A lista é deliberadamente
# enxuta e amplável: novos fóruns regionais entram aqui.
REGIONAL_FORUMS: dict[str, list[str]] = {
    "internacional": [
        "lowendtalk.com",
        "lowendbox.com",
        "webhostingtalk.com",
        "reddit.com/r/VPS",
    ],
    "Brasil": ["under-linux.org", "reddit.com/r/sysadminbr"],
    "Alemanha": ["administrator.de"],
    "França": ["forum.hardware.fr", "journalduhacker.net"],
    "Polônia": ["forum.webhosting.pl"],
}

# Modelos de consulta restrita a um fórum (site:), em idioma neutro.
FORUM_QUERY_TEMPLATES: list[str] = [
    "site:{forum} VPS provider {country}",
    "site:{forum} VPS mail server port 25",
    "site:{forum} reverse DNS VPS",
]


@dataclass
class ForumSearch:
    """Busca menções a provedores em fóruns e diretórios-semente."""

    engine: SearchEngine
    extra_forums: dict[str, list[str]] = field(default_factory=dict)

    def forums_for_country(self, country: str) -> list[str]:
        forums = list(REGIONAL_FORUMS.get("internacional", []))
        forums.extend(REGIONAL_FORUMS.get(country, []))
        forums.extend(self.extra_forums.get(country, []))
        return forums

    def search_country(self, country: str, max_per_query: int | None = None) -> list[SearchResult]:
        seen: set[str] = set()
        results: list[SearchResult] = []
        all_engines = self.engine.provider_names
        for forum in self.forums_for_country(country):
            for template in FORUM_QUERY_TEMPLATES:
                query = template.format(forum=forum, country=country)
                pending = [
                    name
                    for name in all_engines
                    if not was_executed(query, country, name, "forum")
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
                        source_kind="forum",
                        target_url=forum,
                        results_count=count,
                        status=status,
                        detail=detail,
                    )
                for result in found:
                    key = result.url.strip().lower()
                    if key and key not in seen:
                        seen.add(key)
                        results.append(result)
        logger.info("[fóruns/%s] %d resultados únicos.", country, len(results))
        return results

    def seed_directory_urls(self) -> list[str]:
        """URLs semente para coleta direta (estrategia B)."""
        return list(SEED_DIRECTORIES.values())
