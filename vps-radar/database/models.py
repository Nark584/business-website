"""Modelos de dados do VPS Radar Global.

Estende o modelo inicial do painel de filtros (``Provider``) com a ficha de
avaliação completa da especificação (18 campos de investigação), o registro
de fontes/evidências e a decomposição da pontuação por critério.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# Situação da porta 25 / SMTP de saída (4 estados, sem varredura de portas:
# a classificação vem de documentação pública ou confirmação do provedor).
SMTP_STATUSES = (
    "Permitido conforme política",
    "Autorização necessária",
    "Proibido pela política",
    "Não documentado",
)

# Níveis de confiança por informação, conforme a especificação.
CONFIDENCE_LEVELS = (
    "Confirmado",      # documentação oficial + confirmação do suporte
    "Documentado",     # publicado oficialmente, sem teste independente
    "Não confirmado",  # comentários/fontes indiretas
    "Incompatível",    # política proíbe o uso pretendido
)

# Tipos de fonte de evidência.
SOURCE_TYPES = (
    "oficial",     # site/documentação do próprio provedor
    "comunidade",  # fóruns, comunidades de admins, diretórios colaborativos
    "terceiro",    # dados de infraestrutura (RIPEstat, PeeringDB, RDAP, DNSBL)
)

# Situação de um provedor no funil de avaliação.
PROVIDER_STATUSES = (
    "descoberto",
    "em investigação",
    "avaliado",
    "incompatível",
    "duplicado",
)


class Provider(Base):
    """Ficha de avaliação de um provedor de VPS (18 campos da especificação)."""

    __tablename__ = "providers"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 100", name="ck_provider_score_0_100"),
        CheckConstraint(
            "smtp_status IN ("
            "'Permitido conforme política', "
            "'Autorização necessária', "
            "'Proibido pela política', "
            "'Não documentado'"
            ")",
            name="ck_provider_smtp_status",
        ),
        CheckConstraint(
            "confidence IN ("
            "'Confirmado', 'Documentado', 'Não confirmado', 'Incompatível'"
            ")",
            name="ck_provider_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # 1. Nome comercial / 2. Domínio oficial / 3. País de origem
    name: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    country: Mapped[str] = mapped_column(String(100), nullable=False, index=True)

    # 4. Países onde opera / 5. Datacenters / 6. ASN
    countries_active: Mapped[str | None] = mapped_column(String(500), nullable=True)
    datacenters: Mapped[str | None] = mapped_column(String(500), nullable=True)
    asn: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    # 7. Planos VPS / 8. Preços / 9. IPv4 dedicado / 10. Preço de IP adicional
    vps_plans: Mapped[str | None] = mapped_column(Text, nullable=True)
    price_notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    dedicated_ipv4: Mapped[str | None] = mapped_column(String(20), nullable=True)  # sim/não/não documentado
    additional_ip_price: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # 11. Política de SMTP de saída / 12. Situação da porta 25
    outbound_smtp_policy: Mapped[str | None] = mapped_column(Text, nullable=True)
    smtp_status: Mapped[str] = mapped_column(String(60), nullable=False, index=True)

    # 13. PTR/rDNS / 14. Painel para PTR
    rdns_ptr: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ptr_panel: Mapped[str | None] = mapped_column(String(20), nullable=True)  # sim/não/não documentado

    # 15. Política de uso / 16. Autorização para e-mail
    acceptable_use_policy: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_authorization_procedure: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 17. Reputação/histórico / 18. Contato oficial
    reputation_history: Mapped[str | None] = mapped_column(Text, nullable=True)
    official_contact: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Pontuação 0–100 e confiança geral da avaliação.
    score: Mapped[int] = mapped_column(Integer, nullable=False, index=True, default=0)
    confidence: Mapped[str] = mapped_column(
        String(30), nullable=False, index=True, default="Não confirmado"
    )

    # Situação no funil (descoberto/em investigação/avaliado/incompatível/duplicado).
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, index=True, default="descoberto"
    )

    # Fonte inicial da descoberta e notas livres de evidência.
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    evidence_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    sources: Mapped[list["Source"]] = relationship(
        back_populates="provider", cascade="all, delete-orphan"
    )
    score_breakdown: Mapped[list["ScoreBreakdown"]] = relationship(
        back_populates="provider", cascade="all, delete-orphan"
    )


class Source(Base):
    """Fonte de evidência: URL, data da consulta, trecho, tipo e confiança.

    Regra da especificação: não inventar informações ausentes — cada dado da
    ficha deve apontar para a fonte que o sustenta.
    """

    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('oficial', 'comunidade', 'terceiro')",
            name="ck_source_type",
        ),
        CheckConstraint(
            "confidence IN ("
            "'Confirmado', 'Documentado', 'Não confirmado', 'Incompatível'"
            ")",
            name="ck_source_confidence",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("providers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    consulted_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence: Mapped[str] = mapped_column(String(30), nullable=False)
    field: Mapped[str | None] = mapped_column(String(100), nullable=True)

    provider: Mapped[Provider] = relationship(back_populates="sources")


class SearchCoverage(Base):
    """Rastreamento de cobertura de busca.

    Cada linha registra uma consulta executada (buscador, fórum, domínio,
    diretório-semente ou expansão por ASN): o que foi pesquisado, para qual
    país/idioma, em qual fonte, quando e com qual resultado. As próximas
    rodadas consultam esta tabela para pular o já pesquisado e orientar o
    que falta varrer.
    """

    __tablename__ = "search_coverage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    query: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    country: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    language: Mapped[str | None] = mapped_column(String(10), nullable=True)
    engine: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    source_kind: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True
    )  # search / forum / domain / seed / asn_expansion
    target_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    results_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ok", index=True
    )  # ok / no_results / rate_limited / error
    detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )


class ScoreBreakdown(Base):
    """Decomposição da pontuação 0–100 por critério da especificação."""

    __tablename__ = "score_breakdowns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(
        ForeignKey("providers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    criterion: Mapped[str] = mapped_column(String(100), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    points: Mapped[int] = mapped_column(Integer, nullable=False)
    max_points: Mapped[int] = mapped_column(Integer, nullable=False)
    justification: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[str | None] = mapped_column(String(30), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )

    provider: Mapped[Provider] = relationship(back_populates="score_breakdown")
