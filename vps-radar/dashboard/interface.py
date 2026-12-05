"""Painel Streamlit do VPS Radar Global.

Lista de provedores com filtros por país, pontuação mínima, nível de
confiança e situação da porta 25 (SMTP), mais ficha detalhada com as fontes
de cada dado — estendendo o painel inicial de filtros do projeto.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlparse

import pandas as pd
import streamlit as st
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from database.database import get_session, init_db
from database.models import CONFIDENCE_LEVELS, Provider, SMTP_STATUSES, Source

SMTP_FILTER_OPTIONS = ["Todos", *SMTP_STATUSES]
CONFIDENCE_FILTER_OPTIONS = ["Todos", *CONFIDENCE_LEVELS]


def _is_valid_http_url(value: str) -> bool:
    if not value.strip():
        return True
    parsed = urlparse(value.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _load_countries() -> list[str]:
    with get_session() as session:
        rows = (
            session.execute(
                select(Provider.country)
                .where(Provider.country.is_not(None))
                .where(Provider.status != "editorial")
                .distinct()
                .order_by(Provider.country.asc())
            )
            .scalars()
            .all()
        )
    return [country for country in rows if country]


def _query_providers(
    country: str,
    smtp_status: str,
    confidence: str,
    min_score: int,
    include_editorials: bool = False,
) -> list[Provider]:
    statement = select(Provider).where(Provider.score >= min_score)

    if not include_editorials:
        # Registros saneados (artigos/listas/diretórios) ficam fora dos filtros.
        statement = statement.where(Provider.status != "editorial")
    if country != "Todos":
        statement = statement.where(Provider.country == country)
    if smtp_status != "Todos":
        statement = statement.where(Provider.smtp_status == smtp_status)
    if confidence != "Todos":
        statement = statement.where(Provider.confidence == confidence)

    statement = statement.order_by(Provider.score.desc(), Provider.name.asc())

    with get_session() as session:
        return list(session.execute(statement).scalars().all())


def _count_providers() -> int:
    with get_session() as session:
        return int(
            session.execute(
                select(func.count())
                .select_from(Provider)
                .where(Provider.status != "editorial")
            ).scalar_one()
        )


def _count_editorials() -> int:
    with get_session() as session:
        return int(
            session.execute(
                select(func.count())
                .select_from(Provider)
                .where(Provider.status == "editorial")
            ).scalar_one()
        )


def _load_provider_detail(provider_id: int) -> Provider | None:
    with get_session() as session:
        return session.execute(
            select(Provider)
            .where(Provider.id == provider_id)
            .options(
                selectinload(Provider.sources), selectinload(Provider.score_breakdown)
            )
        ).scalar_one_or_none()


def _save_provider(
    name: str,
    domain: str,
    country: str,
    smtp_status: str,
    score: int,
    source_url: str,
    evidence_notes: str,
) -> tuple[bool, str]:
    provider = Provider(
        name=name.strip(),
        domain=domain.strip() or None,
        country=country.strip(),
        smtp_status=smtp_status,
        confidence="Não confirmado",
        status="avaliado",
        score=score,
        source_url=source_url.strip() or None,
        evidence_notes=evidence_notes.strip() or None,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )

    try:
        with get_session() as session:
            session.add(provider)
            session.commit()
        return True, "Provedor cadastrado."
    except IntegrityError:
        return False, "Não foi possível cadastrar. Verifique os dados e tente novamente."
    except Exception as exc:  # A mensagem técnica fica no log do Streamlit.
        st.exception(exc)
        return False, "Ocorreu um erro ao salvar o provedor."


def _render_registration_form() -> None:
    with st.expander("＋ Cadastrar provedor manualmente", expanded=False):
        st.caption(
            "Use este cadastro para testar o painel enquanto o módulo de descoberta "
            "automática não estiver conectado. Registre SMTP somente com base em "
            "política oficial ou confirmação do provedor."
        )
        with st.form("provider_registration", clear_on_submit=True):
            name = st.text_input("Nome do provedor *", max_chars=200)
            domain = st.text_input("Site / domínio", max_chars=255, placeholder="exemplo.com")
            country = st.text_input("País *", max_chars=100, placeholder="Polônia")
            smtp_status = st.selectbox(
                "Situação SMTP (porta 25) *",
                options=SMTP_STATUSES,
                index=3,
                help="Escolha 'Não documentado' quando não houver evidência suficiente.",
            )
            score = st.slider("Pontuação", min_value=0, max_value=100, value=70, step=1)
            source_url = st.text_input(
                "URL da evidência / fonte",
                placeholder="https://site-do-provedor/politica-de-uso",
            )
            evidence_notes = st.text_area(
                "Observações e evidências",
                placeholder="Ex.: política oficial permite servidor de e-mail transacional após aprovação.",
            )
            submitted = st.form_submit_button("Salvar provedor", type="primary")

        if submitted:
            if not name.strip() or not country.strip():
                st.error("Preencha pelo menos o nome do provedor e o país.")
            elif not _is_valid_http_url(source_url):
                st.error("A fonte precisa ser uma URL válida começando com http:// ou https://.")
            else:
                ok, message = _save_provider(
                    name, domain, country, smtp_status, score, source_url, evidence_notes
                )
                if ok:
                    st.success(message)
                    st.rerun()
                else:
                    st.error(message)


def _render_provider_detail(provider: Provider) -> None:
    st.markdown(f"### {provider.name}")
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Pontuação", f"{provider.score}/100")
    col2.metric("Confiança", provider.confidence)
    col3.metric("Porta 25", provider.smtp_status)
    col4.metric("ASN", f"AS{provider.asn}" if provider.asn else "—")

    fields = [
        ("Domínio oficial", provider.domain),
        ("País de origem", provider.country),
        ("Países onde opera", provider.countries_active),
        ("Datacenters", provider.datacenters),
        ("Planos VPS", provider.vps_plans),
        ("Preços", provider.price_notes),
        ("IPv4 dedicado", provider.dedicated_ipv4),
        ("Preço de IP adicional", provider.additional_ip_price),
        ("Política de SMTP de saída", provider.outbound_smtp_policy),
        ("PTR/rDNS", provider.rdns_ptr),
        ("Painel para PTR", provider.ptr_panel),
        ("Política de uso", provider.acceptable_use_policy),
        ("Autorização para e-mail", provider.email_authorization_procedure),
        ("Reputação/histórico", provider.reputation_history),
        ("Contato oficial", provider.official_contact),
        ("Situação no funil", provider.status),
        ("Fonte da descoberta", provider.source_url),
        ("Observações", provider.evidence_notes),
    ]
    for label, value in fields:
        st.markdown(f"**{label}:** {value or 'não documentado'}")

    if provider.score_breakdown:
        st.markdown("#### Decomposição da pontuação")
        breakdown_rows = [
            {
                "Critério": item.label,
                "Pontos": f"{item.points}/{item.max_points}",
                "Confiança": item.confidence or "—",
                "Justificativa": item.justification or "—",
            }
            for item in provider.score_breakdown
        ]
        st.dataframe(pd.DataFrame(breakdown_rows), use_container_width=True, hide_index=True)

    st.markdown("#### Fontes")
    if provider.sources:
        source_rows = [
            {
                "URL": source.url,
                "Consultada em": source.consulted_at.strftime("%d/%m/%Y")
                if source.consulted_at
                else "—",
                "Tipo": source.source_type,
                "Confiança": source.confidence,
                "Campo": source.field or "—",
                "Trecho": (source.excerpt or "")[:200] or "—",
            }
            for source in provider.sources
        ]
        st.dataframe(
            pd.DataFrame(source_rows),
            use_container_width=True,
            hide_index=True,
            column_config={"URL": st.column_config.LinkColumn("URL", display_text="Abrir")},
        )
    else:
        st.caption("Nenhuma fonte registrada para este provedor.")


def main() -> None:
    st.set_page_config(page_title="VPS Radar", page_icon="🌐", layout="wide")
    init_db()

    st.title("🌐 VPS Radar Global")
    st.caption(
        "Descoberta e avaliação de provedores VPS para operações legítimas e "
        "consentidas de e-mail. Sem varredura de portas: a situação do SMTP é "
        "avaliada por documentação oficial e confirmação do provedor."
    )

    all_countries = ["Todos", *_load_countries()]

    st.subheader("Filtros")
    country_col, smtp_col, confidence_col, score_col = st.columns([1, 1.3, 1, 1])

    with country_col:
        selected_country = st.selectbox(
            "País",
            options=all_countries,
            index=0,
            key="filter_country",
        )

    with smtp_col:
        selected_smtp = st.selectbox(
            "Situação SMTP (porta 25)",
            options=SMTP_FILTER_OPTIONS,
            index=0,
            key="filter_smtp",
            help="'Todos' inclui as quatro situações registradas no banco.",
        )

    with confidence_col:
        selected_confidence = st.selectbox(
            "Confiança",
            options=CONFIDENCE_FILTER_OPTIONS,
            index=0,
            key="filter_confidence",
            help="Nível de confiança da avaliação (da fonte mais fraca usada).",
        )

    with score_col:
        min_score = st.slider(
            "Pontuação mínima",
            min_value=0,
            max_value=100,
            value=70,
            step=5,
            key="filter_min_score",
            help="Exibe provedores com pontuação igual ou superior ao valor selecionado.",
        )

    show_editorials = st.checkbox(
        "Mostrar registros editoriais saneados",
        value=False,
        help=(
            "Inclui artigos, listas e diretórios identificados pelo saneamento "
            "editorial (status='editorial'). Eles ficam fora dos filtros por padrão."
        ),
    )

    providers = _query_providers(
        selected_country, selected_smtp, selected_confidence, min_score,
        include_editorials=show_editorials,
    )
    total_registered = _count_providers()
    editorials_marked = _count_editorials()

    metric_col1, metric_col2, metric_col3 = st.columns(3)
    metric_col1.metric("Provedores cadastrados", total_registered)
    metric_col2.metric("Resultados com os filtros", len(providers))
    metric_col3.metric("Pontuação mínima", f"{min_score}/100")
    if editorials_marked:
        st.caption(
            f"{editorials_marked} registro(s) editorial(is) saneado(s) ficam fora "
            "destas contagens; marque a opção acima para auditá-los."
        )

    st.divider()
    st.subheader("Resultados")

    if providers:
        rows = [
            {
                "Provedor": provider.name,
                "Domínio": provider.domain or "—",
                "País": provider.country,
                "Situação SMTP": provider.smtp_status,
                "Confiança": provider.confidence,
                "Pontuação": provider.score,
                "Fonte": provider.source_url or "—",
                "Atualizado em": provider.updated_at.strftime("%d/%m/%Y %H:%M")
                if provider.updated_at
                else "—",
            }
            for provider in providers
        ]
        dataframe = pd.DataFrame(rows)
        st.dataframe(
            dataframe,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Pontuação": st.column_config.ProgressColumn(
                    "Pontuação", min_value=0, max_value=100, format="%d/100"
                ),
                "Fonte": st.column_config.LinkColumn("Fonte", display_text="Abrir fonte"),
            },
        )

        csv_data = dataframe.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            "Baixar resultados em CSV",
            data=csv_data,
            file_name="vps-radar-resultados.csv",
            mime="text/csv",
        )

        st.divider()
        st.subheader("Ficha detalhada")
        selected_name = st.selectbox(
            "Escolha um provedor para ver a ficha com as fontes de cada dado:",
            options=[p.name for p in providers],
            key="detail_provider",
        )
        selected = next((p for p in providers if p.name == selected_name), None)
        if selected:
            detail = _load_provider_detail(selected.id)
            if detail:
                _render_provider_detail(detail)
    else:
        st.info(
            "Nenhum provedor corresponde aos filtros atuais. Cadastre um provedor ou "
            "conecte o módulo de descoberta para começar a preencher o banco de dados."
        )

    _render_registration_form()

    with st.expander("Como os filtros funcionam"):
        st.markdown(
            "- **País = Todos:** não restringe por país.\n"
            "- **Situação SMTP = Todos:** inclui permitido, autorização necessária, "
            "proibido e não documentado.\n"
            "- **Confiança = Todos:** inclui confirmado, documentado, não confirmado e "
            "incompatível.\n"
            "- **Pontuação mínima = 70:** inclui notas de 70 até 100.\n\n"
            "A pontuação é um indicador objetivo de triagem (0–100), calculada somente "
            "com evidências registradas; não é garantia de entregabilidade. A situação "
            "SMTP deve ser respaldada por documentação oficial ou confirmação do "
            "provedor — nunca por teste de porta."
        )


if __name__ == "__main__":
    main()
