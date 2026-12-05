# VPS Radar Global

Motor de descoberta e avaliação internacional de provedores de VPS, com foco em
hospedagem **legítima** de servidores de e-mail (transacional e campanhas com
consentimento).

## Princípios e guardrails (leia antes de usar)

- **Uso legítimo e consentido apenas.** Este sistema existe para encontrar
  provedores compatíveis com e-mail transacional e campanhas com opt-in. Ele não
  apoia, facilita ou incentiva spam.
- **Sem varredura de portas em provedores.** A situação da porta 25 é avaliada
  somente por documentação pública e confirmação do provedor — nunca por teste
  de porta contra redes de terceiros. A única verificação de porta do projeto é
  a autoavaliação (`tools/vps_self_audit.sh`), executada pelo próprio usuário
  dentro da sua VPS.
- **Sem contorno de controles antispam.** Nada aqui contorna bloqueios,
  verificações de identidade ou políticas de abuso. Provedores cuja política
  proíbe e-mail comercial autorizado são marcados como **incompatíveis** e
  eliminados da seleção.
- **Não depender só do Google.** A descoberta cruza várias fontes independentes:
  buscadores plugáveis, diretórios-semente (Oh My VPS, LowEndTalk), PeeringDB,
  RIPEstat, RDAP e fóruns regionais.
- **Nada é inventado.** Cada dado da ficha carrega fonte (URL, data da consulta,
  trecho, tipo de fonte e nível de confiança). Sem evidência, o campo fica
  "não documentado".

## Estrutura

```
vps-radar/
├── app.py                  # Entrada: dashboard / discover --once / schedule (APScheduler)
├── config.py               # Configuração via .env
├── requirements.txt        # Dependências com versões fixadas
├── .env.example            # Modelo de configuração
├── discovery/              # Descoberta de provedores (estratégias A, B, D, E)
│   ├── search_engine.py    #   Buscadores plugáveis (interface + stubs funcionais)
│   ├── country_search.py   #   Mapa região→idiomas + queries base traduzíveis
│   ├── forum_search.py     #   Diretórios-semente e fóruns regionais
│   └── domain_discovery.py #   Descoberta por domínios com termos de infra
├── investigation/          # Investigação por provedor (estratégia C)
│   ├── provider_analyzer.py#   Coleta páginas públicas e preenche a ficha
│   ├── smtp_policy.py      #   Classifica a porta 25 em 4 estados (por documentação)
│   ├── rdns_analyzer.py    #   Suporte a rDNS/PTR por documentação
│   ├── network_analyzer.py #   Clientes reais: RIPEstat, PeeringDB, RDAP
│   └── reputation.py       #   DNSBL sobre IPs/faixas informados (nunca varredura)
├── intelligence/           # Pontuação, deduplicação e IA
│   ├── scoring.py          #   Tabela objetiva 0–100 da especificação
│   ├── duplicate_detector.py # Normalização de domínio, ASN e nomes
│   └── ai_researcher.py    #   Cruzamento de evidências com IA (opcional, via .env)
├── database/
│   ├── models.py           #   Provedor (18 campos), Fonte, Decomposição da nota
│   └── database.py         #   PostgreSQL em produção, SQLite local no dev
├── dashboard/
│   └── interface.py        #   Painel Streamlit com filtros e ficha detalhada
└── tools/
    └── vps_self_audit.sh   #   Autoavaliação de VPS candidata (roda na VPS)
```

## 1. Requisitos

- Python 3.10 ou superior.
- Linux, macOS ou Windows.
- PostgreSQL opcional (SQLite é o padrão para começar sem servidor de banco).

## 2. Instalação

### Linux / macOS

```bash
cd vps-radar
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

### Windows (PowerShell)

```powershell
cd vps-radar
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
copy .env.example .env
```

Se o PowerShell bloquear a ativação do ambiente, execute apenas nesta janela:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## 3. Configuração (`.env`)

Edite o `.env` copiado do `.env.example`:

| Variável | Padrão | Para que serve |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./vps_radar.db` | Banco de dados. Para PostgreSQL: `postgresql+psycopg://usuario:senha@host:5432/vps_radar` (instale também `psycopg[binary]`, comentado no requirements). |
| `ENABLE_LIVE_DISCOVERY` | `false` | **Guardrail principal.** Com `false`, os ciclos de descoberta rodam em modo simulado, sem nenhuma requisição à internet. |
| `SEARCH_PROVIDERS` | `duckduckgo_html` | Buscadores habilitados (`duckduckgo_html`, `bing_api`, `custom_json`), separados por vírgula. |
| `BING_SEARCH_API_KEY` | vazio | Chave da API do Bing (se usar `bing_api`). |
| `CUSTOM_SEARCH_URL` | vazio | Endpoint JSON próprio de busca (ver `.env.example`). |
| `TARGET_COUNTRIES` | vazio (todos) | Países-alvo dos ciclos, separados por vírgula. |
| `SEARCH_MAX_RESULTS` / `SEARCH_REQUEST_DELAY` | `10` / `2` | Limites de resultados e intervalo entre requisições (respeito aos serviços). |
| `SCHEDULER_ENABLED` / `SCHEDULER_INTERVAL_HOURS` | `false` / `24` | Agendador de ciclos periódicos. |
| `AI_PROVIDER` | `none` | IA para cruzar evidências: `none`, `openai_compatible` ou `anthropic`. |
| `AI_MODEL` / `AI_API_KEY` / `AI_BASE_URL` | vazio | Modelo, chave e endpoint da IA. |

## 4. Como rodar

### Painel (Streamlit)

```bash
python app.py dashboard
# ou, diretamente:
streamlit run dashboard/interface.py
```

O painel abre em `http://localhost:8501` com:

- **Filtros:** país, situação da porta 25 (SMTP), nível de confiança e pontuação
  mínima (padrão 70);
- **Tabela de resultados** com exportação CSV;
- **Ficha detalhada** por provedor: os 18 campos de investigação, a decomposição
  da pontuação critério a critério e as fontes de cada dado;
- **Cadastro manual** para testar o painel enquanto a descoberta ao vivo está
  desligada.

### Um ciclo de descoberta

```bash
python app.py discover --once
# opções: --countries Polônia Romênia --max-investigations 80 --max-asn-expansions 30
```

Fluxo do ciclo: sementes (Oh My VPS, LowEndTalk, PeeringDB por país) →
buscas por país/idioma + fóruns + domínios → deduplicação (domínio, ASN,
nomes) → investigação (páginas públicas, política SMTP, rDNS, rede via
RIPEstat/PeeringDB/RDAP) → pontuação objetiva 0–100 → persistência com
fontes, e expansão por ASN das empresas novas.

### Cobertura de busca

Cada consulta executada (buscador, fórum, domínio, semente, expansão ASN) é
registrada na tabela `search_coverage` com país, idioma, fonte, data e
status (`ok`, `no_results`, `rate_limited`, `error`). As rodadas seguintes
**pulam o que já foi coberto** e retentam automaticamente o que sofreu rate
limit ou erro. Para ver o que já foi varrido versus o mapa total:

```bash
python app.py coverage
```

Rate limits são tratados com backoff exponencial; se um buscador bloquear,
o bloqueio é registrado e o ciclo segue para as demais fontes (PeeringDB,
RIPEstat, RDAP e diretórios não dependem de buscador).

> Com `ENABLE_LIVE_DISCOVERY=false` (padrão), o ciclo roda em modo simulado e
> não toca na internet. Ative conscientemente, revise `TARGET_COUNTRIES` e os
> limites de requisição antes.

### Ciclos agendados

```bash
# no .env: SCHEDULER_ENABLED=true e SCHEDULER_INTERVAL_HOURS=24
python app.py schedule
```

## 5. Pontuação 0–100 (objetiva, só com evidências)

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

Regras: evidência **Confirmada/Documentada** vale os pontos integrais quando o
critério é atendido; **Não confirmada** vale metade; **Incompatível** (política
proíbe o uso pretendido) zera a avaliação e elimina o provedor. Sem evidência,
zero — nada é presumido. A confiança geral da avaliação é a da fonte mais fraca
utilizada.

Classificação da porta 25 (sempre por documentação, nunca por varredura):
`Permitido conforme política` · `Autorização necessária` (bloqueada, mas
liberável) · `Proibido pela política` · `Não documentado`.

## 6. Auditoria de VPS candidata

O script `tools/vps_self_audit.sh` é executado **dentro** da VPS candidata e
verifica a prontidão para e-mail legítimo:

```bash
chmod +x tools/vps_self_audit.sh
./tools/vps_self_audit.sh exemplo.com google --ip 203.0.113.10
./tools/vps_self_audit.sh exemplo.com --no-network   # modo parcial, sem testes de rede
```

Itens verificados (OK/FALHA/AVISO por item): hostname (FQDN), PTR do IP
(`dig -x`), MTA instalado e rodando (Postfix/Exim/Sendmail), conectividade de
saída na porta 25 (contra `smtp.google.com`), SPF/DKIM/DMARC do domínio
informado, presença do IP nas DNSBLs `zen.spamhaus.org`, `bl.spamcop.net` e
`b.barracudacentral.org`, e certificado TLS. O script verifica somente a
própria máquina e o domínio informado.

## 7. Entregabilidade (Google/Yahoo)

Ao avaliar provedores e montar o servidor, considere: SPF, DKIM, DMARC, DNS
reverso válido, descadastramento fácil (list-unsubscribe) e controles de
reclamação. A pontuação do radar é triagem objetiva — não substitui esses
requisitos nem garante entregabilidade.

## 8. Limites conhecidos desta etapa

- Os buscadores/fóruns são módulos com interface clara e stubs funcionais:
  `duckduckgo_html` coleta de verdade quando a descoberta ao vivo está ligada,
  mas é sensível a mudanças de markup e limitação de taxa; `bing_api` e
  `custom_json` exigem chave/endpoint. Novos provedores de busca entram pela
  interface `SearchProvider`, sem mudar o resto do sistema.
- A IA (`ai_researcher`) é opcional: sem `AI_PROVIDER`, o relatório final da
  descoberta é montado por agregação determinística no mesmo formato.
- A investigação de páginas públicas (`provider_analyzer`) usa HTTP simples;
  páginas que exigem JavaScript pesado podem precisar do Playwright (já listado
  nas dependências) em uma etapa futura.
