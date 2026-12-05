"""Investigação por provedor: política SMTP, porta 25, rDNS, rede e reputação.

GUARDRAILS:
- Nenhuma varredura de portas em redes de terceiros. A situação da porta 25
  é classificada somente por documentação pública e confirmação do provedor.
- Consultas de reputação (DNSBL) somente sobre IPs/faixas informados pelo
  próprio provedor ou pelo usuário — nunca sobre blocos descobertos.
"""
