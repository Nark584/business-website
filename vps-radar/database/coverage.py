"""Rastreamento e relatório de cobertura de busca.

Toda consulta executada pela descoberta (buscador, fórum, domínio,
diretório-semente, expansão por ASN) é registrada na tabela
``search_coverage``. As rodadas seguintes pulam o que já foi pesquisado e o
relatório de cobertura mostra o que foi varrido versus o mapa total.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from database.database import get_session
from database.models import SearchCoverage

# Status possíveis de uma execução registrada.
STATUS_OK = "ok"
STATUS_NO_RESULTS = "no_results"
STATUS_RATE_LIMITED = "rate_limited"
STATUS_ERROR = "error"

# Quantas execuções "ok" bastam para considerar a consulta coberta.
COVERED_STATUSES = (STATUS_OK, STATUS_NO_RESULTS)

# Intervalo mínimo entre retentativas de uma consulta que sofreu rate limit.
# O respiro é em MINUTOS (não segundos): martelar o buscador estende o bloqueio.
DEFAULT_RETRY_COOLDOWN_MINUTES = 20


def record_search(
    *,
    query: str,
    engine: str,
    source_kind: str,
    country: str | None = None,
    language: str | None = None,
    target_url: str | None = None,
    results_count: int = 0,
    status: str = STATUS_OK,
    detail: str | None = None,
) -> None:
    """Registra uma execução de busca/coleta na tabela de cobertura."""
    with get_session() as session:
        session.add(
            SearchCoverage(
                query=query[:500],
                country=country,
                language=language,
                engine=engine[:50],
                source_kind=source_kind[:20],
                target_url=(target_url or None) and target_url[:1000],
                results_count=results_count,
                status=status[:20],
                detail=(detail or None) and detail[:500],
                executed_at=datetime.utcnow(),
            )
        )
        session.commit()


def was_executed(query: str, country: str | None, engine: str, source_kind: str) -> bool:
    """True se a consulta já foi coberta (ok ou sem resultados) nesta fonte.

    Execuções com rate limit ou erro NÃO contam como cobertas — elas serão
    tentadas de novo na próxima rodada.
    """
    statement = (
        select(func.count())
        .select_from(SearchCoverage)
        .where(
            SearchCoverage.query == query[:500],
            SearchCoverage.engine == engine[:50],
            SearchCoverage.source_kind == source_kind[:20],
            SearchCoverage.status.in_(COVERED_STATUSES),
        )
    )
    if country is None:
        statement = statement.where(SearchCoverage.country.is_(None))
    else:
        statement = statement.where(SearchCoverage.country == country)
    with get_session() as session:
        return int(session.execute(statement).scalar_one()) > 0


def recently_rate_limited(
    query: str,
    country: str | None,
    engine: str,
    source_kind: str,
    cooldown_minutes: int = DEFAULT_RETRY_COOLDOWN_MINUTES,
) -> bool:
    """True se esta consulta sofreu rate limit dentro do cooldown.

    A retentativa de uma consulta bloqueada só acontece depois de decorrido
    o cooldown — o respiro longo (minutos) é o que permite ao buscador
    liberar o IP de novo.
    """
    threshold = datetime.utcnow() - timedelta(minutes=cooldown_minutes)
    statement = (
        select(func.count())
        .select_from(SearchCoverage)
        .where(
            SearchCoverage.query == query[:500],
            SearchCoverage.engine == engine[:50],
            SearchCoverage.source_kind == source_kind[:20],
            SearchCoverage.status == STATUS_RATE_LIMITED,
            SearchCoverage.executed_at >= threshold,
        )
    )
    if country is None:
        statement = statement.where(SearchCoverage.country.is_(None))
    else:
        statement = statement.where(SearchCoverage.country == country)
    with get_session() as session:
        return int(session.execute(statement).scalar_one()) > 0


def search_pending(
    query: str,
    country: str | None,
    engine: str,
    source_kind: str,
    cooldown_minutes: int = DEFAULT_RETRY_COOLDOWN_MINUTES,
) -> bool:
    """True se a consulta ainda deve ser executada nesta rodada.

    Pendente = nunca coberta (ok/sem resultados) E não está em cooldown de
    rate limit. Consultas cobertas são puladas para sempre; bloqueadas
    voltam à fila após o cooldown.
    """
    if was_executed(query, country, engine, source_kind):
        return False
    return not recently_rate_limited(
        query, country, engine, source_kind, cooldown_minutes
    )


def coverage_summary() -> dict:
    """Consolidado da cobertura: contagens por fonte, status, país e engine."""
    with get_session() as session:
        total = int(session.execute(select(func.count()).select_from(SearchCoverage)).scalar_one())
        by_status = dict(
            session.execute(
                select(SearchCoverage.status, func.count()).group_by(SearchCoverage.status)
            ).all()
        )
        by_kind = dict(
            session.execute(
                select(SearchCoverage.source_kind, func.count()).group_by(
                    SearchCoverage.source_kind
                )
            ).all()
        )
        by_engine = dict(
            session.execute(
                select(SearchCoverage.engine, func.count()).group_by(SearchCoverage.engine)
            ).all()
        )
        by_country = dict(
            session.execute(
                select(SearchCoverage.country, func.count())
                .where(SearchCoverage.country.is_not(None))
                .group_by(SearchCoverage.country)
            ).all()
        )
        rate_limited = dict(
            session.execute(
                select(SearchCoverage.engine, func.count())
                .where(SearchCoverage.status == STATUS_RATE_LIMITED)
                .group_by(SearchCoverage.engine)
            ).all()
        )
    return {
        "total": total,
        "by_status": by_status,
        "by_kind": by_kind,
        "by_engine": by_engine,
        "by_country": by_country,
        "rate_limited_by_engine": rate_limited,
    }


def country_coverage(expected_queries: dict[str, list[str]]) -> list[dict]:
    """Cobertura por país frente ao mapa total de consultas esperadas.

    ``expected_queries`` mapa país → lista de consultas que o plano prevê
    (queries base traduzidas por idioma). Para cada país, conta quantas já
    foram executadas com sucesso na fonte ``search``.
    """
    rows: list[dict] = []
    with get_session() as session:
        done_pairs = set(
            session.execute(
                select(SearchCoverage.country, SearchCoverage.query).where(
                    SearchCoverage.source_kind == "search",
                    SearchCoverage.status.in_(COVERED_STATUSES),
                )
            ).all()
        )
    for country, queries in expected_queries.items():
        done = sum(1 for q in queries if (country, q[:500]) in done_pairs)
        rows.append(
            {
                "country": country,
                "expected": len(queries),
                "done": done,
                "pending": len(queries) - done,
                "pct": round(100 * done / len(queries)) if queries else 100,
            }
        )
    return rows
