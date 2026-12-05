"""VPS Radar Global — ponto de entrada e orquestração de ciclos.

Uso:
    python app.py dashboard        Sobe o painel Streamlit.
    python app.py discover --once  Roda UM ciclo de descoberta.
    python app.py schedule         Agenda ciclos periódicos (APScheduler).

GUARDRAILS (resumo; detalhes no README):
- Somente uso legítimo e consentido de e-mail. Este sistema não apoia spam.
- Nenhuma varredura de portas em redes de terceiros: a situação da porta 25
  vem de documentação pública e confirmação do provedor.
- Nenhum contorno de controles antispam, verificações de identidade ou
  políticas de abuso; provedores cuja política proíbe e-mail comercial
  autorizado são marcados como incompatíveis e eliminados da seleção.
- A descoberta real (rede) só roda com ENABLE_LIVE_DISCOVERY=true no .env.
"""

from __future__ import annotations

import argparse
import logging
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("vps-radar")


def run_discovery_cycle() -> None:
    """Um ciclo completo: descoberta → deduplicação → investigação → pontuação.

    Em modo simulado (ENABLE_LIVE_DISCOVERY=false), os módulos de coleta não
    fazem requisições de rede e o ciclo apenas registra que nada foi buscado.
    """
    from database.database import get_session, init_db
    from database.models import Provider
    from discovery.country_search import CountrySearch
    from discovery.domain_discovery import DomainDiscovery, extract_domain
    from discovery.forum_search import ForumSearch
    from discovery.search_engine import SearchEngine
    from intelligence.duplicate_detector import check_duplicate
    from investigation.provider_analyzer import ProviderAnalyzer

    settings = get_settings()
    init_db()

    if not settings.enable_live_discovery:
        logger.info(
            "Modo simulado: ENABLE_LIVE_DISCOVERY=false. Nenhuma busca na internet "
            "foi feita. Ative no .env para rodar a descoberta real."
        )
        return

    engine = SearchEngine.from_settings(settings)
    country_search = CountrySearch(engine)
    forum_search = ForumSearch(engine)
    domain_discovery = DomainDiscovery(engine, settings)
    analyzer = ProviderAnalyzer(settings)

    with get_session() as session:
        known_providers = list(session.query(Provider).all())

    for country, results in country_search.search_target_countries(
        settings.target_countries or None
    ).items():
        results.extend(forum_search.search_country(country))
        results.extend(domain_discovery.search_domain_candidates(country))
        logger.info("[%s] %d candidatos brutos.", country, len(results))

        for result in results:
            domain = extract_domain(result.url)
            if not domain:
                continue
            verdict = check_duplicate(
                name=result.title or domain,
                domain=domain,
                asn=None,
                country=country,
                existing=known_providers,
            )
            if verdict.is_duplicate:
                logger.info("duplicata ignorada: %s (%s)", domain, verdict.reason)
                continue

            draft = analyzer.analyze(
                name=result.title or domain,
                domain=domain,
                country=country,
                discovery_url=result.url,
            )
            _persist_draft(draft, session_factory=get_session)
            known_providers.append(draft_to_provider_stub(draft))

    logger.info("Ciclo de descoberta concluído.")


def draft_to_provider_stub(draft) -> Provider:
    """Representação mínima do draft para deduplicação dentro do ciclo."""
    from database.models import Provider

    return Provider(
        name=draft.name,
        domain=draft.domain,
        country=draft.country,
        asn=draft.asn,
        smtp_status=draft.smtp_status,
        confidence="Não confirmado",
        score=0,
    )


def _persist_draft(draft, session_factory) -> None:
    """Persiste a ficha investigada com fontes e pontuação.

    A pontuação usa ``intelligence.scoring`` com os fatos evidenciados; a
    confiança geral é a da fonte mais fraca utilizada.
    """
    from database.models import Provider, ScoreBreakdown, Source
    from intelligence.scoring import Evidence, ProviderFacts, score_provider

    facts = ProviderFacts(
        smtp_explicit_permission=Evidence(
            value=draft.smtp_status == "Permitido conforme política",
            confidence="Documentado" if draft.smtp_status != "Não documentado" else "Não confirmado",
            source_url=draft.source_url,
        )
        if draft.smtp_status != "Não documentado"
        else None,
        rdns_configurable=Evidence(
            value=draft.rdns_ptr in ("sim", "sob solicitação"),
            confidence="Documentado",
        )
        if draft.rdns_ptr
        else None,
        dedicated_ipv4=Evidence(value=draft.dedicated_ipv4 == "sim", confidence="Documentado")
        if draft.dedicated_ipv4
        else None,
        usage_policy_transparent=Evidence(
            value=bool(draft.acceptable_use_policy), confidence="Documentado"
        )
        if draft.acceptable_use_policy
        else None,
        company_support_verifiable=Evidence(
            value=bool(draft.official_contact), confidence="Documentado"
        )
        if draft.official_contact
        else None,
        network_quality_positive=Evidence(value=True, confidence="Documentado")
        if draft.network_profile and draft.network_profile.asn and not draft.network_profile.errors
        else None,
        technical_resources_stable=Evidence(value=True, confidence="Documentado")
        if draft.network_profile and draft.network_profile.peeringdb_name
        else None,
    )
    scored = score_provider(facts)

    with session_factory() as session:
        provider = Provider(
            name=draft.name[:200],
            domain=draft.domain,
            country=draft.country,
            countries_active=draft.countries_active,
            datacenters=draft.datacenters,
            asn=draft.asn,
            vps_plans=draft.vps_plans,
            price_notes=draft.price_notes,
            dedicated_ipv4=draft.dedicated_ipv4,
            additional_ip_price=draft.additional_ip_price,
            outbound_smtp_policy=draft.outbound_smtp_policy,
            smtp_status=draft.smtp_status,
            rdns_ptr=draft.rdns_ptr,
            ptr_panel=draft.ptr_panel,
            acceptable_use_policy=draft.acceptable_use_policy,
            email_authorization_procedure=draft.email_authorization_procedure,
            reputation_history=draft.reputation_history,
            official_contact=draft.official_contact,
            score=scored.total,
            confidence=scored.confidence,
            status="incompatível" if scored.incompatible else "avaliado",
            source_url=draft.source_url,
        )
        for evidence in draft.sources:
            provider.sources.append(
                Source(
                    url=evidence.url,
                    consulted_at=evidence.consulted_at,
                    excerpt=evidence.excerpt,
                    source_type=evidence.source_type,
                    confidence=evidence.confidence,
                    field=evidence.field,
                )
            )
        for item in scored.items:
            provider.score_breakdown.append(
                ScoreBreakdown(
                    criterion=item.criterion,
                    label=item.label,
                    points=item.points,
                    max_points=item.max_points,
                    justification=item.justification,
                    confidence=item.confidence,
                )
            )
        session.add(provider)
        session.commit()
        logger.info("persistido: %s (%s pontos)", provider.name, provider.score)


def start_scheduler() -> None:
    """Agenda ciclos periódicos de descoberta com APScheduler."""
    settings = get_settings()
    scheduler = BlockingScheduler()
    scheduler.add_job(
        run_discovery_cycle,
        trigger=IntervalTrigger(hours=settings.scheduler_interval_hours),
        id="discovery_cycle",
        name="Ciclo de descoberta de provedores",
        max_instances=1,
        coalesce=True,
    )
    logger.info(
        "Agendador iniciado: ciclo a cada %d hora(s). Ctrl+C para parar.",
        settings.scheduler_interval_hours,
    )
    try:
        run_discovery_cycle()
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Agendador interrompido.")


def start_dashboard() -> None:
    """Sobe o painel Streamlit (equivale a ``streamlit run``)."""
    from streamlit.web import cli as stcli

    sys.argv = ["streamlit", "run", "dashboard/interface.py", "--server.headless", "true"]
    sys.exit(stcli.main())


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="vps-radar",
        description=(
            "VPS Radar Global — descoberta e avaliação de provedores de VPS para "
            "hospedagem legítima de e-mail. Sem varredura de portas; sem contorno "
            "de controles antispam."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("dashboard", help="Sobe o painel Streamlit.")

    discover_parser = subparsers.add_parser("discover", help="Ciclos de descoberta.")
    discover_parser.add_argument(
        "--once",
        action="store_true",
        help="Roda um único ciclo e sai (padrão).",
    )

    subparsers.add_parser("schedule", help="Agenda ciclos periódicos (APScheduler).")

    args = parser.parse_args()

    if args.command == "dashboard":
        start_dashboard()
    elif args.command == "discover":
        run_discovery_cycle()
    elif args.command == "schedule":
        if not get_settings().scheduler_enabled:
            logger.warning(
                "SCHEDULER_ENABLED=false no .env. Ative para usar o agendador."
            )
            sys.exit(2)
        start_scheduler()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
