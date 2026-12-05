"""Pesquisador com IA: cruza evidências, elimina falsos positivos e emite o
resultado final no formato da especificação.

A interface ``AIClient`` permite plugar qualquer modelo configurável via
``.env`` (``AI_PROVIDER``, ``AI_MODEL``, ``AI_API_KEY``, ``AI_BASE_URL``).
Sem IA configurada, o agregador determinístico monta o mesmo formato de
resultado a partir das evidências coletadas — a IA é um reforço, nunca uma
dependência, e nunca inventa dados: o prompt exige que cada campo ausente
seja respondido como "não documentado".

Formato de resultado por descoberta (seção 5 da especificação):
NOME / SITE / PAÍS / DATACENTER / ASN / VPS MAIS INTERESSANTE / PREÇO /
IP DEDICADO / IP ADICIONAL / SMTP / PORTA 25 / RDNS/PTR / POLÍTICA DE
E-MAIL / CONTATO / PONTUAÇÃO / CONFIANÇA / FONTES
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from config import Settings, get_settings
from intelligence.scoring import ScoreResult

logger = logging.getLogger(__name__)

RESULT_FIELDS: tuple[str, ...] = (
    "NOME",
    "SITE",
    "PAÍS",
    "DATACENTER",
    "ASN",
    "VPS MAIS INTERESSANTE",
    "PREÇO",
    "IP DEDICADO",
    "IP ADICIONAL",
    "SMTP",
    "PORTA 25",
    "RDNS/PTR",
    "POLÍTICA DE E-MAIL",
    "CONTATO",
    "PONTUAÇÃO",
    "CONFIANÇA",
    "FONTES",
)

NOT_DOCUMENTED = "não documentado"


class AIClient(Protocol):
    """Interface que todo cliente de IA plugável deve implementar."""

    name: str

    def complete(self, system_prompt: str, user_prompt: str) -> str | None:
        """Devolve a resposta do modelo, ou None se indisponível/falha."""
        ...


class NoopAIClient:
    """Sem IA configurada: ``complete`` devolve None e o fluxo cai no
    agregador determinístico."""

    name = "none"

    def complete(self, system_prompt: str, user_prompt: str) -> str | None:
        return None


class OpenAICompatibleClient:
    """Cliente de APIs compatíveis com o formato OpenAI ``/chat/completions``
    (OpenAI, Groq, Together, Ollama com proxy etc.), configurável por .env."""

    name = "openai_compatible"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def complete(self, system_prompt: str, user_prompt: str) -> str | None:
        if not (self.settings.ai_api_key and self.settings.ai_model):
            logger.warning("IA openai_compatible sem AI_API_KEY/AI_MODEL.")
            return None
        try:
            with httpx.Client(
                base_url=self.settings.ai_base_url,
                headers={
                    "Authorization": f"Bearer {self.settings.ai_api_key}",
                    "Content-Type": "application/json",
                },
                timeout=self.settings.ai_timeout_seconds,
            ) as client:
                response = client.post(
                    "/chat/completions",
                    json={
                        "model": self.settings.ai_model,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        "temperature": 0,
                        "response_format": {"type": "json_object"},
                    },
                )
                response.raise_for_status()
                payload = response.json()
            return payload["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            logger.warning("falha na chamada de IA: %s", exc)
            return None


class AnthropicClient:
    """Cliente da API da Anthropic (``/v1/messages``), configurável por .env."""

    name = "anthropic"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def complete(self, system_prompt: str, user_prompt: str) -> str | None:
        if not (self.settings.ai_api_key and self.settings.ai_model):
            logger.warning("IA anthropic sem AI_API_KEY/AI_MODEL.")
            return None
        try:
            with httpx.Client(
                base_url="https://api.anthropic.com",
                headers={
                    "x-api-key": self.settings.ai_api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                timeout=self.settings.ai_timeout_seconds,
            ) as client:
                response = client.post(
                    "/v1/messages",
                    json={
                        "model": self.settings.ai_model,
                        "max_tokens": 1500,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                )
                response.raise_for_status()
                payload = response.json()
            parts = payload.get("content", [])
            return "".join(part.get("text", "") for part in parts) or None
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("falha na chamada de IA: %s", exc)
            return None


def build_ai_client(settings: Settings | None = None) -> AIClient:
    """Fábrica: devolve o cliente de IA configurado (ou Noop)."""
    settings = settings or get_settings()
    if settings.ai_provider == "openai_compatible":
        return OpenAICompatibleClient(settings)
    if settings.ai_provider == "anthropic":
        return AnthropicClient(settings)
    return NoopAIClient()


@dataclass
class DiscoveryReport:
    """Resultado final por descoberta, no formato da seção 5 da especificação."""

    fields: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for field_name in RESULT_FIELDS:
            self.fields.setdefault(field_name, NOT_DOCUMENTED)

    def to_text(self) -> str:
        """Serializa no formato NOME / SITE / ... / FONTES."""
        return "\n".join(f"{name}: {self.fields[name]}" for name in RESULT_FIELDS)

    def to_dict(self) -> dict[str, str]:
        return dict(self.fields)


_SYSTEM_PROMPT = """Você é um analista que cruza evidências sobre provedores de VPS para
hospedagem LEGÍTIMA de servidores de e-mail (transacional e campanhas com
consentimento). Regras estritas:
- Responda SOMENTE com um JSON cujas chaves são exatamente os campos
  pedidos pelo usuário.
- NUNCA invente informação ausente: use "não documentado" quando a
  evidência não existir nas fontes fornecidas.
- Se a política do provedor proíbe e-mail comercial autorizado, marque a
  CONFIANÇA como "Incompatível" e explique em POLÍTICA DE E-MAIL.
- Não recomende contornar bloqueios antispam nem verificações de identidade.
"""


def _evidence_block(sources: list[dict]) -> str:
    lines = []
    for index, source in enumerate(sources[:12], start=1):
        lines.append(
            f"[{index}] ({source.get('source_type', '?')}/{source.get('confidence', '?')}) "
            f"{source.get('url', '?')}\n    {str(source.get('excerpt', ''))[:300]}"
        )
    return "\n".join(lines) or "(sem fontes coletadas)"


@dataclass
class AIResearcher:
    """Cruza evidências com IA (quando configurada) e emite o relatório."""

    client: AIClient | None = None

    def __post_init__(self) -> None:
        if self.client is None:
            self.client = build_ai_client()

    def cross_check(
        self,
        *,
        name: str,
        domain: str,
        country: str,
        investigation: dict,
        sources: list[dict],
        score: ScoreResult,
    ) -> DiscoveryReport:
        """Produz o relatório final da descoberta.

        Com IA disponível, o modelo consolida os campos a partir das fontes;
        sem IA (ou em caso de falha), o agregador determinístico preenche o
        mesmo formato com os dados investigados.
        """
        fallback = self._deterministic_report(
            name=name,
            domain=domain,
            country=country,
            investigation=investigation,
            sources=sources,
            score=score,
        )
        if self.client is None or self.client.name == "none":
            return fallback

        user_prompt = (
            "Campos exigidos (JSON): " + json.dumps(list(RESULT_FIELDS), ensure_ascii=False)
            + "\n\nDados já investigados (use como base, corrija só com evidência): "
            + json.dumps(fallback.to_dict(), ensure_ascii=False)
            + "\n\nFontes coletadas:\n" + _evidence_block(sources)
        )
        raw = self.client.complete(_SYSTEM_PROMPT, user_prompt)
        if not raw:
            return fallback
        try:
            parsed = json.loads(raw)
        except ValueError:
            logger.warning("IA devolveu JSON inválido; usando agregação determinística.")
            return fallback

        report = DiscoveryReport()
        for field_name in RESULT_FIELDS:
            value = parsed.get(field_name)
            if isinstance(value, str) and value.strip():
                report.fields[field_name] = value.strip()
            else:
                report.fields[field_name] = fallback.fields[field_name]
        # Pontuação e confiança são calculadas objetivamente, nunca pela IA.
        report.fields["PONTUAÇÃO"] = fallback.fields["PONTUAÇÃO"]
        report.fields["CONFIANÇA"] = fallback.fields["CONFIANÇA"]
        return report

    @staticmethod
    def _deterministic_report(
        *,
        name: str,
        domain: str,
        country: str,
        investigation: dict,
        sources: list[dict],
        score: ScoreResult,
    ) -> DiscoveryReport:
        report = DiscoveryReport()
        report.fields.update(
            {
                "NOME": name,
                "SITE": f"https://{domain}" if domain else NOT_DOCUMENTED,
                "PAÍS": country,
                "DATACENTER": investigation.get("datacenters") or NOT_DOCUMENTED,
                "ASN": f"AS{investigation['asn']}" if investigation.get("asn") else NOT_DOCUMENTED,
                "VPS MAIS INTERESSANTE": investigation.get("vps_plans") or NOT_DOCUMENTED,
                "PREÇO": investigation.get("price_notes") or NOT_DOCUMENTED,
                "IP DEDICADO": investigation.get("dedicated_ipv4") or NOT_DOCUMENTED,
                "IP ADICIONAL": investigation.get("additional_ip_price") or NOT_DOCUMENTED,
                "SMTP": investigation.get("outbound_smtp_policy") or NOT_DOCUMENTED,
                "PORTA 25": investigation.get("smtp_status") or NOT_DOCUMENTED,
                "RDNS/PTR": investigation.get("rdns_ptr") or NOT_DOCUMENTED,
                "POLÍTICA DE E-MAIL": investigation.get("acceptable_use_policy") or NOT_DOCUMENTED,
                "CONTATO": investigation.get("official_contact") or NOT_DOCUMENTED,
                "PONTUAÇÃO": f"{score.total}/100",
                "CONFIANÇA": score.confidence,
                "FONTES": "; ".join(
                    str(source.get("url")) for source in sources[:8] if source.get("url")
                )
                or NOT_DOCUMENTED,
            }
        )
        if score.incompatible:
            report.fields["POLÍTICA DE E-MAIL"] = (
                f"INCOMPATÍVEL — {score.incompatibility_reason}"
            )
        return report
