"""Classificação da situação da porta 25 / SMTP de saída (4 estados).

A classificação usa SOMENTE textos publicados (políticas de uso, páginas de
suporte, termos de serviço) ou confirmação do provedor. Nenhum teste de porta
é feito contra a infraestrutura do provedor — varredura de portas é proibida
neste projeto.

Estados (``database.models.SMTP_STATUSES``):
1. ``Permitido conforme política`` — a política publicada permite e-mail
   legítimo/transacional.
2. ``Autorização necessária`` — bloqueada inicialmente, mas liberável
   mediante autorização (abertura de chamado, verificação etc.).
3. ``Proibido pela política`` — a política proíbe envio de e-mail pela
   porta 25 (provedor incompatível com o uso pretendido).
4. ``Não documentado`` — não há evidência suficiente nas fontes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from database.models import SMTP_STATUSES

STATUS_ALLOWED, STATUS_AUTH_REQUIRED, STATUS_PROHIBITED, STATUS_UNDOCUMENTED = SMTP_STATUSES

# Padrões multilíngues (pt, es, en, de, fr, pl, ro) ordenados do estado mais
# restritivo ao mais permissivo; o primeiro grupo que combina decide.
# ATENÇÃO: "blocked" sozinho NÃO é proibição — provedores bloqueiam a porta 25
# por padrão e liberam mediante solicitação (estado "Autorização necessária").
# Proibido exige termo proibitivo explícito ou bloqueio sem possibilidade de
# liberação ("cannot be opened/unblocked").
_PROHIBITED_SUBJECTS = (
    r"port\s*25|smtp|outbound\s+(e-?mail|mail)|mail\s+server|e-?mail\s+server|"
    r"commercial\s+e-?mail|e-?mail\s+comercial|bulk\s+e-?mail|e-?mail\s+marketing|"
    r"marketing\s+e-?mail|correo\s+comercial|newsletter"
)

_PROHIBITED_TERMS = (
    r"prohibited|forbidden|not\s+allowed|strictly\s+blocked|"
    r"cannot\s+be\s+(opened|unblocked|enabled)|will\s+not\s+be\s+(opened|unblocked)|"
    r"proibid[ao]|prohibid[oa]|verboten|interdit\w*|zabronion\w*|interzis\w*"
)

_PROHIBITED_PATTERNS = re.compile(
    rf"({_PROHIBITED_SUBJECTS}).{{0,60}}({_PROHIBITED_TERMS})|"
    rf"({_PROHIBITED_TERMS}).{{0,60}}({_PROHIBITED_SUBJECTS})|"
    rf"\bno\s+({_PROHIBITED_SUBJECTS}|e-?mail)[^.]{{0,30}}(permitted|allowed)",
    re.IGNORECASE,
)

_AUTH_REQUIRED_PATTERNS = re.compile(
    r"(port\s*25|smtp|outbound\s+mail).{0,80}"
    r"(unblock|unlock|whitelist|on request|upon request|by request|"
    r"open a ticket|contact (support|us)|approval|authorization)|"
    r"(unblock|unlock|enable|whitelist)\s+(port\s*25|smtp)|"
    r"(porta\s*25|smtp).{0,80}(libera[çc][ãa]o|desbloqueio|autoriza[çc][ãa]o|"
    r"solicita[çc][ãa]o|chamado)|"
    r"(puerto\s*25|smtp).{0,80}(desbloqueo|autorizaci[óo]n|solicitud)|"
    r"(port\s*25|smtp).{0,80}(freischalt|auf anfrage)|"
    r"(port\s*25|smtp).{0,80}(d[ée]bloc|sur demande)|"
    r"(port\s*25|smtp).{0,80}(odblokowan|na pro[śs]b)|"
    r"(portul\s*25|smtp).{0,80}(debloc|la cerere)",
    re.IGNORECASE,
)

_ALLOWED_PATTERNS = re.compile(
    r"(mail server|e-?mail server|smtp).{0,60}(allowed|permitted|supported)|"
    r"(allowed|permitted)\s+to\s+(run|host)\s+(a\s+)?mail server|"
    r"(may|can|are\s+allowed\s+to|are\s+permitted\s+to)\s+(send|run|host)"
    r"[^.]{0,40}(e-?mail|mail\s+server|smtp)|"
    r"(?<!\bno\s)(?<!\bnot\s)(e-?mail|mail\s+server)\s+\w{0,20}\s?(is\s+)?(allowed|permitted)|"
    r"port\s*25\s*(is\s*)?(open|allowed|permitted)|"
    r"(permitid[oa].{0,60}(servidor de e-?mail|smtp|porta\s*25))|"
    r"(servidor de e-?mail|smtp|porta\s*25).{0,60}permitid[oa]|"
    r"(permitid[oa].{0,60}(servidor de correo|smtp|puerto\s*25))|"
    r"(mailserver|smtp).{0,60}(erlaubt|gestattet)|"
    r"(serveur de messagerie|smtp).{0,60}autoris|"
    r"(serwer pocztow|smtp).{0,60}dozwolon|"
    r"(server de e-?mail|smtp).{0,60}permis",
    re.IGNORECASE,
)


@dataclass
class PolicyClassification:
    """Resultado da classificação com as evidências que a sustentam."""

    status: str = STATUS_UNDOCUMENTED
    evidence: list[str] = field(default_factory=list)


def classify_port25(texts: list[str]) -> PolicyClassification:
    """Classifica a situação da porta 25 a partir de trechos de políticas.

    A precedência é: proibido > autorização necessária > permitido >
    não documentado. Se houver evidência conflitante (ex.: um trecho permite
    e outro exige autorização), vence o estado mais restritivo encontrado.
    """
    matches: dict[str, list[str]] = {
        STATUS_PROHIBITED: [],
        STATUS_AUTH_REQUIRED: [],
        STATUS_ALLOWED: [],
    }
    for text in texts:
        if not text:
            continue
        for pattern, status in (
            (_PROHIBITED_PATTERNS, STATUS_PROHIBITED),
            (_AUTH_REQUIRED_PATTERNS, STATUS_AUTH_REQUIRED),
            (_ALLOWED_PATTERNS, STATUS_ALLOWED),
        ):
            for match in pattern.finditer(text):
                start = max(0, match.start() - 60)
                excerpt = text[start : match.end() + 60].strip()
                matches[status].append(excerpt)

    for status in (STATUS_PROHIBITED, STATUS_AUTH_REQUIRED, STATUS_ALLOWED):
        if matches[status]:
            return PolicyClassification(status=status, evidence=matches[status][:5])
    return PolicyClassification()


def find_policy_pages(urls: list[str]) -> list[str]:
    """Filtra URLs que parecem páginas de política/termos/abuso."""
    hints = (
        "aup", "acceptable-use", "acceptable_use", "terms", "tos", "policy",
        "politica", "política", "termos", "abuse", "abuso", "smtp", "mail",
        "faq", "support", "suporte",
    )
    return [url for url in urls if any(hint in url.lower() for hint in hints)]
