#!/usr/bin/env bash
# ==========================================================================
# VPS Radar Global — Auditoria de VPS candidata (autoavaliação)
#
# Rode DENTRO da VPS candidata para avaliar a prontidão para hospedar um
# servidor de e-mail LEGÍTIMO (transacional e campanhas com consentimento).
#
# Uso:
#   ./vps_self_audit.sh <dominio> [selector-dkim] [--ip <ipv4>] [--no-network]
#
# Exemplos:
#   ./vps_self_audit.sh exemplo.com
#   ./vps_self_audit.sh exemplo.com google --ip 203.0.113.10
#   ./vps_self_audit.sh exemplo.com --no-network     # só checagens locais
#
# O que é verificado (OK / FALHA / AVISO por item):
#   1. Hostname configurado (FQDN)
#   2. PTR (DNS reverso) do IP — dig -x
#   3. MTA instalado (Postfix/Exim/.Sendmail) e rodando
#   4. Conectividade de SAÍDA na porta 25 (teste contra smtp.google.com)
#   5. SPF do domínio informado
#   6. DKIM do domínio (seletor informado; padrão: default)
#   7. DMARC do domínio informado
#   8. Presença do IP em DNSBLs (zen.spamhaus.org, bl.spamcop.net,
#      b.barracudacentral.org)
#   9. Certificado TLS (Let's Encrypt do domínio ou STARTTLS local)
#
# GUARDRAIL: este script verifica SOMENTE a própria máquina em que roda e os
# registros DNS do domínio informado. Ele não faz varredura em redes de
# terceiros nem contorna controles antispam.
# ==========================================================================
set -u

DOMAIN=""
DKIM_SELECTOR="default"
IP_OVERRIDE=""
NO_NETWORK=0

FAILURES=0
WARNINGS=0

usage() {
    echo "Uso: $0 <dominio> [selector-dkim] [--ip <ipv4>] [--no-network]" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --ip)
            [ $# -ge 2 ] || usage
            IP_OVERRIDE="$2"
            shift 2
            ;;
        --no-network)
            NO_NETWORK=1
            shift
            ;;
        -h|--help)
            usage
            ;;
        *)
            if [ -z "$DOMAIN" ]; then
                DOMAIN="$1"
            elif [ "$DKIM_SELECTOR" = "default" ]; then
                DKIM_SELECTOR="$1"
            else
                usage
            fi
            shift
            ;;
    esac
done

[ -n "$DOMAIN" ] || usage

ok()    { echo "[OK]    $1"; }
fail()  { echo "[FALHA] $1"; FAILURES=$((FAILURES + 1)); }
warn()  { echo "[AVISO] $1"; WARNINGS=$((WARNINGS + 1)); }
info()  { echo "        $1"; }
skip()  { echo "[PULOU] $1"; }

have()  { command -v "$1" >/dev/null 2>&1; }

echo "=========================================================================="
echo " VPS Radar Global — Auditoria de VPS candidata"
echo " Domínio: $DOMAIN | Seletor DKIM: $DKIM_SELECTOR"
if [ "$NO_NETWORK" -eq 1 ]; then
    echo " Modo: parcial (--no-network, somente checagens locais/DNS do domínio)"
fi
echo "=========================================================================="

# --- 1. Hostname -----------------------------------------------------------
echo
echo "1) Hostname"
HOSTNAME_FQDN="$(hostname -f 2>/dev/null || hostname 2>/dev/null || echo '')"
if [ -n "$HOSTNAME_FQDN" ] && echo "$HOSTNAME_FQDN" | grep -q '\.'; then
    ok "hostname configurado: $HOSTNAME_FQDN"
else
    fail "hostname não é um FQDN ('$HOSTNAME_FQDN'). Configure ex.: mail.$DOMAIN"
fi

# --- IP público da máquina -------------------------------------------------
PUBLIC_IP="$IP_OVERRIDE"
if [ -z "$PUBLIC_IP" ] && [ "$NO_NETWORK" -eq 0 ]; then
    if have curl; then
        PUBLIC_IP="$(curl -s --max-time 8 https://api.ipify.org 2>/dev/null || true)"
    elif have wget; then
        PUBLIC_IP="$(wget -qO- --timeout=8 https://api.ipify.org 2>/dev/null || true)"
    fi
fi
if [ -z "$PUBLIC_IP" ] && have dig; then
    # Interface local como último recurso (pode ser IP privado atrás de NAT).
    PUBLIC_IP="$(dig +short "$HOSTNAME_FQDN" A 2>/dev/null | head -n 1 || true)"
fi
info "IP avaliado: ${PUBLIC_IP:-não identificado}"

# --- 2. PTR (DNS reverso) --------------------------------------------------
echo
echo "2) PTR (DNS reverso do IP)"
if [ -z "$PUBLIC_IP" ]; then
    skip "sem IP para consultar (informe com --ip)"
elif ! have dig; then
    warn "dig não instalado; instale dnsutils/bind-utils para esta checagem"
else
    PTR="$(dig +short -x "$PUBLIC_IP" 2>/dev/null | head -n 1 | sed 's/\.$//')"
    if [ -n "$PTR" ]; then
        ok "PTR de $PUBLIC_IP: $PTR"
        case "$PTR" in
            *"$DOMAIN"*) info "PTR condiz com o domínio informado." ;;
            *) warn "PTR não contém o domínio '$DOMAIN' (ideal: mail.$DOMAIN)" ;;
        esac
    else
        fail "IP $PUBLIC_IP sem PTR configurado. Configure o rDNS no painel do provedor."
    fi
fi

# --- 3. MTA instalado e rodando ---------------------------------------------
echo
echo "3) MTA (Postfix/Exim/Sendmail)"
MTA=""
if have postfix || [ -d /etc/postfix ]; then
    MTA="postfix"
elif have exim4 || have exim; then
    MTA="exim"
elif have sendmail; then
    MTA="sendmail"
fi
if [ -z "$MTA" ]; then
    fail "nenhum MTA encontrado (instale Postfix, Exim ou Sendmail)"
else
    ok "MTA instalado: $MTA"
    MTA_RUNNING=0
    if have systemctl; then
        systemctl is-active --quiet "$MTA" 2>/dev/null && MTA_RUNNING=1
        [ "$MTA" = "exim" ] && systemctl is-active --quiet exim4 2>/dev/null && MTA_RUNNING=1
    fi
    if [ "$MTA_RUNNING" -eq 0 ] && have pgrep; then
        case "$MTA" in
            postfix) pgrep -x master >/dev/null 2>&1 && MTA_RUNNING=1 ;;
            exim)    pgrep -x exim4 >/dev/null 2>&1 || pgrep -x exim >/dev/null 2>&1 && MTA_RUNNING=1 ;;
            sendmail) pgrep -x sendmail >/dev/null 2>&1 && MTA_RUNNING=1 ;;
        esac
    fi
    if [ "$MTA_RUNNING" -eq 1 ]; then
        ok "MTA ($MTA) em execução"
    else
        fail "MTA ($MTA) instalado mas NÃO está rodando"
    fi
fi

# --- 4. Conectividade de saída na porta 25 ----------------------------------
echo
echo "4) Porta 25 de saída (teste contra smtp.google.com:25)"
if [ "$NO_NETWORK" -eq 1 ]; then
    skip "modo --no-network"
else
    PORT25_OK=0
    if have timeout; then
        if timeout 8 bash -c 'exec 3<>/dev/tcp/smtp.google.com/25' 2>/dev/null; then
            PORT25_OK=1
            exec 3>&- 3<&- 2>/dev/null || true
        fi
    fi
    if [ "$PORT25_OK" -eq 0 ] && have nc; then
        nc -z -w 8 smtp.google.com 25 >/dev/null 2>&1 && PORT25_OK=1
    fi
    if [ "$PORT25_OK" -eq 1 ]; then
        ok "porta 25 de saída acessível"
    else
        fail "porta 25 de saída bloqueada. Verifique a política do provedor e peça a liberação (autorização) se a política permitir."
    fi
fi

# --- 5/6/7. SPF, DKIM, DMARC -------------------------------------------------
echo
echo "5) SPF de $DOMAIN"
if ! have dig; then
    warn "dig não instalado; pulando checagens de DNS"
else
    SPF="$(dig +short TXT "$DOMAIN" 2>/dev/null | grep -i 'v=spf1' || true)"
    if [ -n "$SPF" ]; then
        ok "SPF encontrado: $SPF"
    else
        fail "nenhum registro SPF (v=spf1) em $DOMAIN"
    fi

    echo
    echo "6) DKIM ($DKIM_SELECTOR._domainkey.$DOMAIN)"
    DKIM="$(dig +short TXT "$DKIM_SELECTOR._domainkey.$DOMAIN" 2>/dev/null | grep -i 'v=DKIM1\|k=' || true)"
    if [ -n "$DKIM" ]; then
        ok "DKIM encontrado para o seletor '$DKIM_SELECTOR'"
    else
        warn "DKIM não encontrado no seletor '$DKIM_SELECTOR' (informe o seletor correto como 2º argumento)"
    fi

    echo
    echo "7) DMARC (_dmarc.$DOMAIN)"
    DMARC="$(dig +short TXT "_dmarc.$DOMAIN" 2>/dev/null | grep -i 'v=DMARC1' || true)"
    if [ -n "$DMARC" ]; then
        ok "DMARC encontrado: $DMARC"
    else
        fail "nenhum registro DMARC (v=DMARC1) em _dmarc.$DOMAIN"
    fi
fi

# --- 8. DNSBLs ---------------------------------------------------------------
echo
echo "8) DNSBLs (zen.spamhaus.org, bl.spamcop.net, b.barracudacentral.org)"
if [ -z "$PUBLIC_IP" ]; then
    skip "sem IP para consultar (informe com --ip)"
elif ! have dig; then
    warn "dig não instalado; pulando DNSBLs"
else
    case "$PUBLIC_IP" in
        *.*.*.*) ;;
        *) fail "IP '$PUBLIC_IP' não é IPv4 válido"; PUBLIC_IP="" ;;
    esac
    if [ -n "$PUBLIC_IP" ]; then
        REV="$(echo "$PUBLIC_IP" | awk -F. '{print $4"."$3"."$2"."$1}')"
        LISTED=0
        for BL in zen.spamhaus.org bl.spamcop.net b.barracudacentral.org; do
            ANSWER="$(dig +short "$REV.$BL" A 2>/dev/null || true)"
            if [ -n "$ANSWER" ]; then
                fail "IP $PUBLIC_IP LISTADO em $BL ($ANSWER)"
                LISTED=1
            else
                ok "IP $PUBLIC_IP não listado em $BL"
            fi
        done
        [ "$LISTED" -eq 1 ] && info "Estando listado, siga o processo OFICIAL de remoção de cada lista — nunca tente contornar."
    fi
fi

# --- 9. Certificado TLS -------------------------------------------------------
echo
echo "9) Certificado TLS"
TLS_FOUND=0
if [ -d "/etc/letsencrypt/live/$DOMAIN" ] && have openssl; then
    CERT="/etc/letsencrypt/live/$DOMAIN/fullchain.pem"
    if [ -r "$CERT" ]; then
        TLS_FOUND=1
        if openssl x509 -in "$CERT" -noout -checkend 604800 >/dev/null 2>&1; then
            END="$(openssl x509 -in "$CERT" -noout -enddate 2>/dev/null | cut -d= -f2)"
            ok "certificado válido (>7 dias restantes). Expira: $END"
        else
            fail "certificado de $DOMAIN expirado ou vence em menos de 7 dias"
        fi
    fi
fi
if [ "$TLS_FOUND" -eq 0 ] && [ "$NO_NETWORK" -eq 0 ] && have openssl && have timeout; then
    CERT_TEXT="$(timeout 8 openssl s_client -connect 127.0.0.1:25 -starttls smtp -servername "$HOSTNAME_FQDN" </dev/null 2>/dev/null | openssl x509 -noout -subject -enddate 2>/dev/null || true)"
    if [ -n "$CERT_TEXT" ]; then
        ok "STARTTLS local ativo: $CERT_TEXT"
        TLS_FOUND=1
    fi
fi
if [ "$TLS_FOUND" -eq 0 ]; then
    warn "nenhum certificado TLS localizado para '$DOMAIN' (verifique Let's Encrypt ou o TLS do MTA)"
fi

# --- Resumo ------------------------------------------------------------------
echo
echo "=========================================================================="
echo " Resumo da auditoria — $DOMAIN"
echo " Falhas: $FAILURES | Avisos: $WARNINGS"
if [ "$FAILURES" -eq 0 ]; then
    echo " Situação: APTA com ressalvas (veja avisos) — VPS pronta para e-mail legítimo."
    EXIT_CODE=0
else
    echo " Situação: PENDÊNCIAS ENCONTRADAS — corrija as falhas antes de enviar e-mail."
    EXIT_CODE=1
fi
echo
echo " Lembretes de conformidade: envie somente e-mail consentido (transacional"
echo " ou campanhas com opt-in), com descadastramento fácil e controle de"
echo " reclamações (requisitos Google/Yahoo). Nunca contorne controles antispam."
echo "=========================================================================="
exit "$EXIT_CODE"
