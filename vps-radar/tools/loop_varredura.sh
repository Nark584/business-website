#!/usr/bin/env bash
# Loop de varredura contínua — VPS Radar Global.
#
# Roda um ciclo de descoberta a cada ~90 minutos (o padrão observado do
# DuckDuckGo é uma janela curta de desbloqueio por rodada; o espaçamento
# aproveita as janelas sem agravar o rate limit — o cooldown de 20 min por
# consulta e o circuit breaker seguem ativos dentro de cada ciclo).
#
# Cada rodada grava log próprio em /tmp/varredura-<N>.log e o contador
# persiste em /tmp/varredura-rodada.num (sobrevive a restart do tmux).
# A numeração continua a das varreduras manuais (1-5): começa em 6.
#
# Disciplina (inalterada): sem varredura de portas; fontes com URL + data +
# trecho + confiança; filtro editorial ativo na descoberta.
#
# Uso:
#   tmux new-session -d -s vps-radar-loop 'bash tools/loop_varredura.sh'

set -u

cd "$(dirname "$0")/.." || exit 1

DELAY_ENTRE_RODADAS="${LOOP_DELAY_SECONDS:-5400}"   # ~90 min
MAX_INVESTIGATIONS="${LOOP_MAX_INVESTIGATIONS:-200}"
MAX_ASN_EXPANSIONS="${LOOP_MAX_ASN_EXPANSIONS:-60}"
COUNT_FILE="/tmp/varredura-rodada.num"

[ -f "$COUNT_FILE" ] || echo 6 > "$COUNT_FILE"

while true; do
    RODADA="$(cat "$COUNT_FILE")"
    LOG="/tmp/varredura-${RODADA}.log"
    {
        echo "=== RODADA ${RODADA} iniciada $(date -u '+%Y-%m-%d %H:%M:%S UTC') ==="
        ENABLE_LIVE_DISCOVERY=true SEARCH_REQUEST_DELAY=15 \
            .venv/bin/python app.py discover --once \
            --max-investigations "$MAX_INVESTIGATIONS" \
            --max-asn-expansions "$MAX_ASN_EXPANSIONS"
        echo "=== RODADA ${RODADA} encerrada $(date -u '+%Y-%m-%d %H:%M:%S UTC') ==="
    } 2>&1 | tee -a "$LOG"
    echo $((RODADA + 1)) > "$COUNT_FILE"
    echo "Próxima rodada em $((DELAY_ENTRE_RODADAS / 60)) min…" | tee -a "$LOG"
    sleep "$DELAY_ENTRE_RODADAS"
done
