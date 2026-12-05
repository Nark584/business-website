"""Módulos de descoberta de provedores de VPS.

Estratégias da especificação: buscadores em idiomas locais (A), diretórios
semente (B), investigação de infraestrutura (C — em ``investigation``),
comunidades e fóruns regionais (D) e descoberta por domínios (E).

GUARDRAIL: a descoberta usa somente buscadores, diretórios públicos e APIs de
dados abertos. Nenhum módulo faz varredura de portas em redes de terceiros.
"""
