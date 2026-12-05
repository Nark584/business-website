"""Pontuação objetiva 0–100, calculada somente com evidências.

Tabela da especificação (total 100):

| Critério | Pontos |
|---|---|
| Permissão explícita SMTP legítimo | 25 |
| rDNS/PTR configurável | 15 |
| IPv4 dedicado + IP adicional | 15 |
| Transparência da política de uso | 10 |
| Qualidade e histórico da rede | 10 |
| Empresa e suporte verificáveis | 10 |
| Recursos técnicos e estabilidade | 10 |
| Preço competitivo | 5 |

Regras objetivas:
- ``Confirmado`` ou ``Documentado``: pontuação integral quando o critério é
  atendido; zero quando não é atendido.
- ``Não confirmado`` (fontes indiretas): metade dos pontos do critério
  (arredondada para baixo), porque a evidência existe mas não é oficial.
- ``Incompatível``: zera o critério e marca a avaliação como incompatível —
  política que proíbe o uso pretendido elimina o provedor, por bons que
  sejam os demais critérios.
- Sem evidência: zero. Nada é presumido.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from database.models import CONFIDENCE_LEVELS

CONF_CONFIRMED, CONF_DOCUMENTED, CONF_UNCONFIRMED, CONF_INCOMPATIBLE = CONFIDENCE_LEVELS

# Tabela 0–100 da especificação (critério: (rótulo, pontos máximos)).
SCORING_TABLE: dict[str, tuple[str, int]] = {
    "smtp_explicit_permission": ("Permissão explícita SMTP legítimo", 25),
    "rdns_ptr_configurable": ("rDNS/PTR configurável", 15),
    "dedicated_ipv4_and_additional_ip": ("IPv4 dedicado + IP adicional", 15),
    "usage_policy_transparency": ("Transparência da política de uso", 10),
    "network_quality_history": ("Qualidade e histórico da rede", 10),
    "verifiable_company_support": ("Empresa e suporte verificáveis", 10),
    "technical_resources_stability": ("Recursos técnicos e estabilidade", 10),
    "competitive_price": ("Preço competitivo", 5),
}

assert sum(points for _, points in SCORING_TABLE.values()) == 100

_CONFIDENCE_RANK = {
    CONF_CONFIRMED: 3,
    CONF_DOCUMENTED: 2,
    CONF_UNCONFIRMED: 1,
    CONF_INCOMPATIBLE: 0,
}


@dataclass
class Evidence:
    """Uma evidência pontuável: valor, nível de confiança e fonte."""

    value: Any
    confidence: str = CONF_DOCUMENTED
    source_url: str | None = None
    note: str = ""


@dataclass
class ProviderFacts:
    """Fatos relevantes à pontuação, cada um com sua evidência.

    Todos opcionais: o que não tem evidência não pontua.
    """

    smtp_explicit_permission: Evidence | None = None   # bool
    rdns_configurable: Evidence | None = None          # bool
    dedicated_ipv4: Evidence | None = None             # bool
    additional_ip_available: Evidence | None = None    # bool
    usage_policy_transparent: Evidence | None = None   # bool
    network_quality_positive: Evidence | None = None   # bool
    company_support_verifiable: Evidence | None = None  # bool
    technical_resources_stable: Evidence | None = None  # bool
    competitive_price: Evidence | None = None          # bool


@dataclass
class ScoreItem:
    """Um critério pontuado."""

    criterion: str
    label: str
    points: int
    max_points: int
    justification: str
    confidence: str | None = None


@dataclass
class ScoreResult:
    """Resultado completo da pontuação de um provedor."""

    total: int
    items: list[ScoreItem] = field(default_factory=list)
    confidence: str = CONF_UNCONFIRMED
    incompatible: bool = False
    incompatibility_reason: str = ""


def _evidence_points(evidence: Evidence | None, max_points: int) -> tuple[int, str, str | None]:
    """Pontos de um critério simples (booleano) a partir da evidência."""
    if evidence is None:
        return 0, "sem evidência", None
    if evidence.confidence == CONF_INCOMPATIBLE:
        return 0, f"incompatível: {evidence.note or 'política proíbe o uso pretendido'}", evidence.confidence
    if not evidence.value:
        return 0, f"critério não atendido ({evidence.note or 'sem indicação positiva'})", evidence.confidence
    if evidence.confidence == CONF_UNCONFIRMED:
        points = max_points // 2
        return points, f"atendido por fonte indireta ({evidence.note or 'não confirmado'})", evidence.confidence
    return max_points, f"atendido ({evidence.note or evidence.confidence.lower()})", evidence.confidence


def _score_ipv4(facts: ProviderFacts, max_points: int) -> tuple[int, str, str | None]:
    """IPv4 dedicado + IP adicional: os dois juntos valem o total.

    Regra: ambos atendidos → 15; somente IPv4 dedicado → metade (7);
    qualquer evidência 'Não confirmado' reduz à metade do que seria devido.
    """
    dedicated = facts.dedicated_ipv4
    additional = facts.additional_ip_available
    if dedicated and dedicated.confidence == CONF_INCOMPATIBLE:
        return 0, "incompatível: IPv4 dedicado proibido/indisponível pela política", CONF_INCOMPATIBLE

    base = 0
    parts: list[str] = []
    confidences: list[str] = []
    if dedicated and dedicated.value:
        base += max_points // 2  # 7
        parts.append("IPv4 dedicado")
        confidences.append(dedicated.confidence)
    if additional and additional.value:
        base += max_points - max_points // 2  # 8 → total 15 com os dois
        parts.append("IP adicional disponível")
        confidences.append(additional.confidence)
    if not parts:
        return 0, "sem evidência de IPv4 dedicado/IP adicional", None

    worst = min(confidences, key=lambda c: _CONFIDENCE_RANK.get(c, 0))
    if worst == CONF_UNCONFIRMED:
        base //= 2
        return base, f"{' e '.join(parts)} por fonte indireta", worst
    return base, " e ".join(parts), worst


def score_provider(facts: ProviderFacts) -> ScoreResult:
    """Calcula a pontuação 0–100 e a confiança geral da avaliação."""
    items: list[ScoreItem] = []
    incompatible_reasons: list[str] = []
    used_confidences: list[str] = []

    def add(criterion: str, points: int, justification: str, confidence: str | None) -> None:
        label, max_points = SCORING_TABLE[criterion]
        items.append(
            ScoreItem(
                criterion=criterion,
                label=label,
                points=points,
                max_points=max_points,
                justification=justification,
                confidence=confidence,
            )
        )
        if confidence == CONF_INCOMPATIBLE and points == 0 and "incompatível" in justification:
            incompatible_reasons.append(f"{label}: {justification}")
        elif confidence:
            used_confidences.append(confidence)

    points, why, conf = _evidence_points(facts.smtp_explicit_permission, 25)
    add("smtp_explicit_permission", points, why, conf)

    points, why, conf = _evidence_points(facts.rdns_configurable, 15)
    add("rdns_ptr_configurable", points, why, conf)

    points, why, conf = _score_ipv4(facts, 15)
    add("dedicated_ipv4_and_additional_ip", points, why, conf)

    for criterion, evidence in (
        ("usage_policy_transparency", facts.usage_policy_transparent),
        ("network_quality_history", facts.network_quality_positive),
        ("verifiable_company_support", facts.company_support_verifiable),
        ("technical_resources_stability", facts.technical_resources_stable),
        ("competitive_price", facts.competitive_price),
    ):
        max_points = SCORING_TABLE[criterion][1]
        points, why, conf = _evidence_points(evidence, max_points)
        add(criterion, points, why, conf)

    # Política que proíbe o uso pretendido elimina o provedor.
    if facts.smtp_explicit_permission and facts.smtp_explicit_permission.confidence == CONF_INCOMPATIBLE:
        pass  # já registrado em add()
    incompatible = bool(incompatible_reasons)
    total = 0 if incompatible else min(100, sum(item.points for item in items))

    if incompatible:
        confidence = CONF_INCOMPATIBLE
    elif used_confidences:
        confidence = min(used_confidences, key=lambda c: _CONFIDENCE_RANK.get(c, 0))
    else:
        confidence = CONF_UNCONFIRMED

    return ScoreResult(
        total=total,
        items=items,
        confidence=confidence,
        incompatible=incompatible,
        incompatibility_reason=" | ".join(incompatible_reasons),
    )
