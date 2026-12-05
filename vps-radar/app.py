"""VPS Radar Global — ponto de entrada e orquestração de ciclos.

Uso:
    python app.py dashboard        Sobe o painel Streamlit.
    python app.py discover --once  Roda UM ciclo de descoberta.
    python app.py coverage         Relatório de cobertura de busca.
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
import re
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("vps-radar")

# Títulos longos com marcas de conteúdo editorial (artigo, lista, ranking,
# diretório) indicam página que não é site de provedor — recorrentes nos
# resultados de buscador e sem valor como ficha de provedor.
_EDITORIAL_TITLE = re.compile(
    r"(?i)\b(how to|best|top\s?\d+|top providers|guide|review|vs\.?|"
    r"comparison|compared|20[12]\d|looking for|data centers?|companies|"
    r"directory|ranking|deals|offers|facilities|operators)\b"
)
_EDITORIAL_MIN_TITLE_LEN = 40

# Agregadores/diretórios cujos domínios nunca são provedores.
_AGGREGATOR_DOMAINS = {
    "clutch.co", "datacentermap.com", "datacenterplanet.com", "datacenters.com",
    "diegfinder.com", "coloprice.com", "inflect.com", "ensun.io",
    "lowendtalk.com", "lowendbox.com", "vpsforlife.com", "serverfault.com",
    "reddit.com", "quora.com", "medium.com", "elementor.com",
}


def _looks_editorial(name: str, domain: str) -> bool:
    """True se o candidato é claramente página editorial/agregador, não provedor."""
    if (domain or "").lower() in _AGGREGATOR_DOMAINS:
        return True
    return bool(name) and len(name) > _EDITORIAL_MIN_TITLE_LEN and bool(
        _EDITORIAL_TITLE.search(name)
    )


def run_discovery_cycle(
    countries: list[str] | None = None,
    max_investigations: int = 80,
    max_asn_expansions: int = 30,
) -> None:
    """Um ciclo completo de descoberta, com persistência incremental.

    Fases:
    1. Sementes: Oh My VPS, LowEndTalk, PeeringDB por país (redes com site).
    2. Buscas por país: queries traduzidas + fóruns + descoberta por domínios
       (cada consulta registrada na cobertura; já cobertas são puladas).
    3. Deduplicação e investigação de cada candidato novo (persiste um a um).
    4. Expansão por ASN/infraestrutura (RIPEstat) dos provedores novos.

    Em modo simulado (ENABLE_LIVE_DISCOVERY=false), nenhuma requisição de
    rede é feita.
    """
    from database.database import get_session, init_db
    from database.models import Provider
    from discovery.country_search import (
        COUNTRY_ISO,
        CountrySearch,
        REGION_LANGUAGES,
        queries_with_languages,
    )
    from discovery.domain_discovery import DomainDiscovery, extract_domain
    from discovery.forum_search import ForumSearch
    from discovery.seed_directories import SeedCandidate, SeedCollector
    from discovery.search_engine import SearchEngine
    from intelligence.duplicate_detector import check_duplicate
    from investigation.network_analyzer import RIPEstatClient
    from investigation.provider_analyzer import ProviderAnalyzer

    settings = get_settings()
    init_db()

    if not settings.enable_live_discovery:
        logger.info(
            "Modo simulado: ENABLE_LIVE_DISCOVERY=false. Nenhuma busca na internet "
            "foi feita. Ative no .env para rodar a descoberta real."
        )
        return

    target_countries = countries or list(REGION_LANGUAGES)
    if not countries:
        # Prioriza os países com menor cobertura de buscador (0% primeiro):
        # se o circuit breaker abrir no meio da fase 2, os mais atrasados
        # já foram tentados nesta rodada.
        from database.coverage import country_coverage

        expected_map = {
            c: [q for q, _ in queries_with_languages(c)] for c in REGION_LANGUAGES
        }
        coverage_pct = {row["country"]: row["pct"] for row in country_coverage(expected_map)}
        target_countries.sort(key=lambda c: coverage_pct.get(c, 0))
        logger.info(
            "Ordem da fase 2 por cobertura: %s",
            ", ".join(f"{c}={coverage_pct.get(c, 0)}%" for c in target_countries[:6]),
        )
    engine = SearchEngine.from_settings(settings)
    country_search = CountrySearch(engine)
    forum_search = ForumSearch(engine)
    domain_discovery = DomainDiscovery(engine, settings)
    seed_collector = SeedCollector(settings)
    analyzer = ProviderAnalyzer(settings)
    ripestat = RIPEstatClient(settings)

    with get_session() as session:
        known_providers = list(session.query(Provider).all())
    known_domains = {p.domain for p in known_providers if p.domain}

    # --- Fase 1: sementes ---------------------------------------------------
    logger.info("FASE 1/4: coletando diretórios-semente…")
    iso_map = {c: COUNTRY_ISO[c] for c in target_countries if c in COUNTRY_ISO}
    candidates: list[SeedCandidate] = seed_collector.collect_all(iso_map)
    logger.info("FASE 1 concluída: %d candidatos de sementes.", len(candidates))

    # --- Fase 2: buscas por país/idioma + fóruns + domínios ------------------
    logger.info("FASE 2/4: buscas por país (%d países)…", len(target_countries))
    for country in target_countries:
        results = country_search.search_country(country)
        results.extend(forum_search.search_country(country))
        results.extend(domain_discovery.search_domain_candidates(country))
        for result in results:
            domain = extract_domain(result.url)
            candidates.append(
                SeedCandidate(
                    name=(result.title or domain or "")[:200],
                    domain=domain,
                    url=result.url,
                    source=result.engine or "busca",
                    country=country,
                )
            )
        logger.info(
            "FASE 2 [%s]: %d resultados; fila total: %d candidatos.",
            country, len(results), len(candidates),
        )

    # --- Fase 3: deduplicação + investigação incremental ---------------------
    logger.info("FASE 3/4: investigando candidatos (teto de %d)…", max_investigations)
    seen_domains: set[str] = set()
    investigated = new_providers = duplicates = editorials = 0
    investigated_phase4 = 0
    asn_queue: list[tuple[int, str]] = []

    def process_candidate(cand: SeedCandidate, phase4: bool = False) -> bool:
        """Investiga e persiste um candidato; True se era provedor novo.

        A fase 4 (expansão ASN) tem teto próprio (``max_asn_expansions``),
        independente do teto global da fase 3.
        """
        nonlocal investigated, new_providers, duplicates, editorials, investigated_phase4
        if phase4:
            if investigated_phase4 >= max_asn_expansions:
                return False
        elif investigated >= max_investigations:
            return False
        domain_key = (cand.domain or "").lower()
        if domain_key and (domain_key in seen_domains or domain_key in known_domains):
            duplicates += 1
            return False
        if domain_key:
            seen_domains.add(domain_key)
        verdict = check_duplicate(
            name=cand.name or cand.domain,
            domain=cand.domain,
            asn=cand.asn,
            country=cand.country or "",
            existing=known_providers,
        )
        if verdict.is_duplicate:
            duplicates += 1
            logger.info("duplicata: %s (%s)", cand.domain or cand.name, verdict.reason)
            return False
        if not cand.domain:
            return False
        if _looks_editorial(cand.name or "", cand.domain):
            # Página editorial (artigo, lista, diretório) não é provedor:
            # investigar gastaria o teto e poluiria a base.
            editorials += 1
            logger.info("editorial descartado: %s (%s)", cand.domain, (cand.name or "")[:60])
            return False
        if phase4:
            investigated_phase4 += 1
        else:
            investigated += 1
        try:
            draft = analyzer.analyze(
                name=cand.name or cand.domain,
                domain=cand.domain,
                country=cand.country or "",
                discovery_url=cand.url,
            )
            if cand.asn and not draft.asn:
                draft.asn = cand.asn
            _persist_draft(draft, session_factory=get_session)
        except Exception as exc:
            # Um candidato ruim não derruba o lote: registra e segue.
            logger.warning("falha ao investigar %s: %s", cand.domain, exc)
            return False
        known_providers.append(draft_to_provider_stub(draft))
        if draft.domain:
            known_domains.add(draft.domain)
        new_providers += 1
        if draft.asn:
            asn_queue.append((draft.asn, cand.country or ""))
        logger.info(
            "PROGRESSO: %d investigados | %d novos | %d duplicados | último: %s",
            investigated, new_providers, duplicates, cand.domain,
        )
        return True

    for cand in candidates:
        process_candidate(cand)

    # --- Fase 4: expansão por ASN/infraestrutura ------------------------------
    # Considera os ASNs novos deste ciclo E o backlog do banco (provedores
    # com ASN cuja vizinhança ainda não foi expandida em rodadas anteriores).
    logger.info("FASE 4/4: expansão por ASN (teto de %d)…", max_asn_expansions)
    from database.coverage import record_search, search_pending, was_executed

    asn_targets: list[tuple[int, str]] = []  # (asn, país)
    seen_asns: set[int] = set()
    for new_asn, new_country in asn_queue:
        if new_asn and new_asn not in seen_asns:
            seen_asns.add(new_asn)
            asn_targets.append((new_asn, new_country))
    with get_session() as session:
        from sqlalchemy import select as sa_select

        for db_asn, db_country in session.execute(
            sa_select(Provider.asn, Provider.country).where(Provider.asn.is_not(None))
        ).all():
            if db_asn and db_asn not in seen_asns:
                seen_asns.add(db_asn)
                asn_targets.append((db_asn, db_country or ""))

    expansions = 0
    for asn, asn_country in asn_targets:
        if expansions >= max_asn_expansions:
            break
        neighbours_query = f"asn-neighbours AS{asn}"
        if was_executed(neighbours_query, None, "ripestat_api", "asn_expansion"):
            continue
        try:
            neighbours = ripestat.asn_neighbours(asn)[:3]
            record_search(
                query=neighbours_query, engine="ripestat_api",
                source_kind="asn_expansion", country=asn_country or None,
                results_count=len(neighbours), status="ok",
            )
        except Exception as exc:  # falha de API não derruba o ciclo
            record_search(
                query=neighbours_query, engine="ripestat_api",
                source_kind="asn_expansion", country=asn_country or None,
                status="error", detail=str(exc),
            )
            continue
        expansions += 1
        for neighbour_asn in neighbours:
            try:
                overview = ripestat.as_overview(neighbour_asn)
                holder = (overview.get("holder") or "")[:200]
            except Exception:
                continue
            if not holder:
                continue
            resolve_query = f"AS{neighbour_asn} {holder} VPS hosting"
            # Respeita o cooldown de rate limit e pula o já coberto: a
            # resolução holder→domínio avança à medida que o buscador libera.
            pending_resolve = [
                p.name
                for p in engine.providers
                if search_pending(resolve_query, None, p.name, "asn_expansion")
            ]
            if not pending_resolve:
                continue
            found, statuses = engine.search_detailed(resolve_query, only=pending_resolve)
            for eng_name, (cnt, st, det) in statuses.items():
                record_search(
                    query=f"AS{neighbour_asn} {holder} VPS hosting",
                    engine=eng_name, source_kind="asn_expansion",
                    country=asn_country or None, results_count=cnt,
                    status=st, detail=det,
                )
            for result in found[:2]:
                domain = extract_domain(result.url)
                if domain:
                    process_candidate(
                        SeedCandidate(
                            name=holder, domain=domain, url=result.url,
                            source=f"asn_expansion/AS{asn}", country=asn_country,
                            asn=neighbour_asn,
                        ),
                        phase4=True,
                    )

    logger.info(
        "Ciclo concluído: %d investigados (+%d via expansão), %d novos, "
        "%d duplicados, %d editoriais descartados, %d ASNs expandidos.",
        investigated, investigated_phase4, new_providers, duplicates, editorials,
        expansions,
    )


def draft_to_provider_stub(draft):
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


def show_coverage() -> None:
    """Relatório de cobertura: o que já foi varrido versus o mapa total."""
    from database.coverage import country_coverage, coverage_summary
    from database.database import init_db
    from discovery.country_search import BASE_QUERIES, REGION_LANGUAGES, queries_with_languages

    init_db()
    summary = coverage_summary()
    expected = {
        country: [q for q, _ in queries_with_languages(country)]
        for country in REGION_LANGUAGES
    }
    rows = country_coverage(expected)

    print("=" * 72)
    print("COBERTURA DE BUSCA — VPS Radar Global")
    print("=" * 72)
    print(f"Execuções registradas: {summary['total']}")
    if summary["by_status"]:
        print("Por status: " + ", ".join(f"{k}={v}" for k, v in sorted(summary["by_status"].items())))
    if summary["by_kind"]:
        print("Por fonte:  " + ", ".join(f"{k}={v}" for k, v in sorted(summary["by_kind"].items())))
    if summary["rate_limited_by_engine"]:
        print("Rate limit: " + ", ".join(
            f"{k}={v}" for k, v in sorted(summary["rate_limited_by_engine"].items())
        ))
    print("-" * 72)
    print(f"{'País':<20} {'Cobertas':>8} {'Previstas':>9} {'Pendentes':>9} {'%':>5}")
    print("-" * 72)
    total_done = total_expected = 0
    for row in rows:
        total_done += row["done"]
        total_expected += row["expected"]
        print(
            f"{row['country']:<20} {row['done']:>8} {row['expected']:>9} "
            f"{row['pending']:>9} {row['pct']:>4}%"
        )
    print("-" * 72)
    pct = round(100 * total_done / total_expected) if total_expected else 100
    print(f"{'TOTAL':<20} {total_done:>8} {total_expected:>9} "
          f"{total_expected - total_done:>9} {pct:>4}%")
    print("=" * 72)
    print(f"Mapa total: {len(REGION_LANGUAGES)} países × {len(BASE_QUERIES)} consultas base "
          f"(× idiomas do país) + fóruns + domínios + sementes.")


def sanitize_editorials() -> None:
    """Marca registros editoriais existentes como ``status='editorial'``.

    Aplica o mesmo critério de ``_looks_editorial`` (usado na descoberta para
    descartar artigos/listas/diretórios antes da investigação) aos registros
    já persistidos. Nada é apagado: fontes, pontuação e situação SMTP ficam
    preservadas para auditoria; os filtros do dashboard e os relatórios
    passam a excluí-los.
    """
    from database.database import get_session, init_db
    from database.models import Provider

    init_db()
    marked = 0
    with get_session() as session:
        for provider in session.query(Provider).all():
            if provider.status == "editorial":
                continue
            if _looks_editorial(provider.name or "", provider.domain or ""):
                provider.status = "editorial"
                marked += 1
        session.commit()
    logger.info("Saneamento editorial: %d registros marcados.", marked)
    print(f"Saneamento concluído: {marked} registro(s) marcado(s) como 'editorial'.")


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
        "--once", action="store_true", help="Roda um único ciclo e sai (padrão)."
    )
    discover_parser.add_argument(
        "--countries", nargs="+", default=None,
        help="Países-alvo (padrão: todos do mapa). Ex.: --countries Polônia Romênia",
    )
    discover_parser.add_argument(
        "--max-investigations", type=int, default=80,
        help="Teto de investigações de candidatos no ciclo (padrão: 80).",
    )
    discover_parser.add_argument(
        "--max-asn-expansions", type=int, default=30,
        help="Teto de expansões por ASN no ciclo (padrão: 30).",
    )

    subparsers.add_parser("coverage", help="Relatório de cobertura de busca.")
    subparsers.add_parser(
        "sanitize-editorials",
        help="Marca registros editoriais existentes como status='editorial'.",
    )
    subparsers.add_parser("schedule", help="Agenda ciclos periódicos (APScheduler).")

    args = parser.parse_args()

    if args.command == "dashboard":
        start_dashboard()
    elif args.command == "discover":
        run_discovery_cycle(
            countries=args.countries,
            max_investigations=args.max_investigations,
            max_asn_expansions=args.max_asn_expansions,
        )
    elif args.command == "coverage":
        show_coverage()
    elif args.command == "sanitize-editorials":
        sanitize_editorials()
    elif args.command == "schedule":
        if not get_settings().scheduler_enabled:
            logger.warning("SCHEDULER_ENABLED=false no .env. Ative para usar o agendador.")
            sys.exit(2)
        start_scheduler()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
