"""Deduplicação de provedores.

Regra da especificação: uma empresa só é "nova" depois de verificar que não
é outra marca de um provedor já conhecido. A detecção cruza três sinais:
domínio normalizado, ASN e similaridade de nome comercial.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

# Similaridade de nome acima deste limiar (com mesmo país ou mesmo ASN)
# marca o candidato como possível duplicata para revisão.
NAME_SIMILARITY_THRESHOLD = 0.85

# Sufixos societários removidos na normalização do nome (marcas do mesmo
# grupo costumam diferir só pela razão social).
_COMPANY_SUFFIXES = re.compile(
    r"\b(ltda|lt da|eireli|me|epp|s/?a|gmbh|srl|s\.r\.l\.|sp\.?\s?z\s?o\.?o\.?|"
    r"ooo|llc|inc|ltd|bv|b\.v\.|oy|ab|sarl|sa|sas|pte|pty|co\.?|company|"
    r"group|holding|hosting|host|cloud|servers?|datacenter|data center)\b",
    re.IGNORECASE,
)


def normalize_domain(domain: str | None) -> str | None:
    """Domínio normalizado: minúsculas, sem ``www.`` e sem porta."""
    if not domain:
        return None
    value = domain.strip().lower()
    value = re.sub(r"^https?://", "", value).split("/")[0].split(":")[0]
    if value.startswith("www."):
        value = value[4:]
    return value or None


def normalize_asn(asn: int | str | None) -> int | None:
    """ASN normalizado como inteiro (aceita "AS12345")."""
    if asn is None:
        return None
    if isinstance(asn, int):
        return asn
    digits = re.sub(r"[^\d]", "", str(asn))
    return int(digits) if digits else None


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_name(name: str | None) -> str | None:
    """Nome normalizado: sem acentos, minúsculas, sem sufixos societários."""
    if not name:
        return None
    value = _strip_accents(name.strip().lower())
    value = _COMPANY_SUFFIXES.sub(" ", value)
    value = re.sub(r"[^\w\s]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


def name_similarity(a: str | None, b: str | None) -> float:
    """Similaridade 0–1 entre dois nomes já normalizados."""
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


@dataclass
class DuplicateVerdict:
    """Resultado da verificação de duplicidade de um candidato."""

    is_duplicate: bool
    reason: str = ""
    matched_provider_id: int | None = None
    similarity: float = 0.0


def check_duplicate(
    *,
    name: str | None,
    domain: str | None,
    asn: int | str | None,
    country: str | None,
    existing: list,
) -> DuplicateVerdict:
    """Verifica o candidato contra a lista de provedores já conhecidos.

    ``existing`` é uma lista de objetos com atributos ``id``, ``name``,
    ``domain``, ``asn`` e ``country`` (os modelos ``Provider`` do banco
    atendem diretamente).

    Critérios (qualquer um marca duplicata):
    - domínio normalizado idêntico;
    - mesmo ASN com nome parecido (marca irmã no mesmo ambiente de rede);
    - nome muito parecido no mesmo país.
    """
    cand_domain = normalize_domain(domain)
    cand_asn = normalize_asn(asn)
    cand_name = normalize_name(name)

    best = DuplicateVerdict(is_duplicate=False)
    for provider in existing:
        known_domain = normalize_domain(getattr(provider, "domain", None))
        known_asn = normalize_asn(getattr(provider, "asn", None))
        known_name = normalize_name(getattr(provider, "name", None))
        known_country = getattr(provider, "country", None)
        provider_id = getattr(provider, "id", None)

        if cand_domain and known_domain and cand_domain == known_domain:
            return DuplicateVerdict(
                is_duplicate=True,
                reason=f"mesmo domínio ({cand_domain})",
                matched_provider_id=provider_id,
                similarity=1.0,
            )

        similarity = name_similarity(cand_name, known_name)
        if similarity >= NAME_SIMILARITY_THRESHOLD:
            if cand_asn and known_asn and cand_asn == known_asn:
                return DuplicateVerdict(
                    is_duplicate=True,
                    reason=f"mesmo ASN (AS{cand_asn}) e nome similar ({similarity:.2f})",
                    matched_provider_id=provider_id,
                    similarity=similarity,
                )
            if country and known_country and country.strip().lower() == known_country.strip().lower():
                if similarity > best.similarity:
                    best = DuplicateVerdict(
                        is_duplicate=True,
                        reason=f"nome similar ({similarity:.2f}) no mesmo país",
                        matched_provider_id=provider_id,
                        similarity=similarity,
                    )
    return best
