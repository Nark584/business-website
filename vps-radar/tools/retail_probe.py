"""Sonda dirigida de varejo VPS: evidencia SMTP porta 25, rDNS e preco de entrada.

Verifica provedores (da base ou lista de nicho) contra o filtro duro:
(a) vende VPS Linux varejista com site proprio;
(b) plano documentado <= US$10/mes (conversao aproximada);
(c) evidencia SMTP forte e explicita para clientes (porta 25 / saida / liberavel);
(d) rDNS/PTR configuravel documentado.

Uso:
    .venv/bin/python tools/retail_probe.py --dominios dominio1.com dominio2.com
    .venv/bin/python tools/retail_probe.py --base --min-score 35 --saida /tmp/retail_probe.json
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )
}
TIMEOUT = 15

POLICY_PATHS = [
    "terms", "tos", "terms-of-service", "terms-of-services", "aup",
    "acceptable-use", "acceptable-use-policy", "legal/acceptable-use-policy",
    "legal/aup", "legal/terms", "about/terms", "rules", "legal", "abuse",
    "policies", "fair-use", "terms.php", "aup.php", "rules.php", "faq", "faq.php",
    "knowledgebase", "kb", "support/kb", "docs", "legal/terms-of-service",
]
PLAN_PATHS = [
    "vps", "vps-hosting", "cloud", "cloud-vps", "vds", "plans", "pricing",
    "virtual-servers", "linux-vps", "kvm-vps", "vps.php", "vds.php",
    "cloud-server", "servers", "hosting/vps", "products/vps",
]
POLICY_PATHS_ENXUTO = [
    "terms", "tos", "terms-of-service", "aup", "acceptable-use",
    "acceptable-use-policy", "legal/aup", "rules.php", "faq", "faq.php",
]
PLAN_PATHS_ENXUTO = [
    "vps", "cloud", "vds", "plans", "pricing", "vps-hosting", "cloud-server",
]

RE_RETAIL = re.compile(
    r"\b(vps|vds|kvm|virtual\s+(private\s+)?server|cloud\s+server|"
    r"servidor\s+virtual|serveur\s+(virtuel|d[ée]di[ée])|виртуальн\w+\s+сервер)\b",
    re.I,
)
RE_SMTP = re.compile(
    r"(ports?\s*25|porta\s*25|25\s*порт|порт\s*25|tcp\s*25|25\s*tcp|"
    r"outgoing\s+(?:smtp|mail|e-?mail)|smtp\s+(?:de\s+)?sa[ií]da|"
    r"smtp\s+(?:server|relay|ports?|outbound)|mail\s*servers?|mailserver|"
    r"mail\s+ports?|почтов\w+\s+сервер|servidor\s+de\s+correio|servidor\s+de\s+correo|"
    r"serveur\s+(?:smtp|de\s+messagerie)|send(?:ing)?\s+(?:any\s+)?e?-?mails?|"
    r"e-?mail\s+server|smtp)",
    re.I,
)
RE_ALLOW = re.compile(
    r"(allow\w*|permit\w*|available|enabled?|open(?:ed)?|unblock\w*|"
    r"on\s+request|upon\s+request|by\s+request|can\s+be\s+(?:enabled|opened|unblocked)|"
    r"liber\w+|desbloq\w+|разреш\w+|доступн\w+|по\s+запросу|открыт\w*|"
    r"freischalt\w*|freigeschaltet|erlaub\w*|m[öo]glich|autoris\w*)",
    re.I,
)
RE_DENY = re.compile(
    r"(block\w*|den(?:y|ied)|prohibit\w*|forbid\w*|not\s+allowed|filter\w*|"
    r"restrict\w*|запрещ\w*|блокир\w*|bloque\w+|proib\w*|interdit\w*|verboten|gesperrt)",
    re.I,
)
RE_RDNS = re.compile(
    r"(\brdns\b|reverse\s+dns|ptr\s+(?:record|entry|eintrag|запис\w*)|"
    r"reverse\s+(?:zone|lookup)|обратн\w+\s+(?:dns|зон\w*)|зворотн\w+\s+(?:dns|зон\w*)|"
    r"revers\w+\s+dns|dns\s+reverso|in-addr\.arpa)",
    re.I,
)
RE_PRICE = re.compile(
    r"(?P<cur>[$€£₴]|USD|EUR|GBP|UAH|RUB|BRL|R\$|грн|руб|CZK|PLN|CHF|CAD|AUD|INR|SGD|zł|Kč)\s?"
    r"(?P<val>\d[\d.,]*\d)|(?P<val2>\d[\d.,]*\d)\s?"
    r"(?P<cur2>USD|EUR|GBP|UAH|RUB|BRL|грн|руб|CZK|PLN|CHF|CAD|AUD|INR|SGD|zł|Kč|[$€£₴])",
    re.I,
)
FX_TO_USD = {
    "$": 1.0, "usd": 1.0, "€": 1.06, "eur": 1.06, "£": 1.27, "gbp": 1.27,
    "₴": 0.024, "uah": 0.024, "грн": 0.024, "rub": 0.010, "руб": 0.010,
    "r$": 0.17, "brl": 0.17, "czk": 0.042, "kč": 0.042, "pln": 0.245,
    "zł": 0.245, "chf": 1.13, "cad": 0.71, "aud": 0.65, "inr": 0.0118,
    "sgd": 0.745,
}


def fetch(client: httpx.Client, url: str) -> str | None:
    try:
        resp = client.get(url, timeout=TIMEOUT, follow_redirects=True)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200 or len(resp.content) < 400:
        return None
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


def janelas(texto: str, regex: re.Pattern, largura: int = 180, limite: int = 4) -> list[str]:
    out = []
    for m in list(regex.finditer(texto))[:limite]:
        ini = max(0, m.start() - largura)
        out.append(texto[ini : m.end() + largura])
    return out


def classificar_smtp(trecho: str) -> str:
    tem_allow = bool(RE_ALLOW.search(trecho))
    tem_deny = bool(RE_DENY.search(trecho))
    if tem_allow and tem_deny:
        return "liberavel_ou_ambiguo"
    if tem_allow:
        return "permitido"
    if tem_deny:
        return "negado"
    return "neutro"


def menor_preco_usd(texto: str) -> tuple[float | None, str | None]:
    melhor: tuple[float | None, str | None] = (None, None)
    for m in RE_PRICE.finditer(texto):
        bruto_val = m.group("val") or m.group("val2") or ""
        bruto_cur = (m.group("cur") or m.group("cur2") or "").lower()
        try:
            val = float(bruto_val.replace(",", ".").replace("..", "."))
        except ValueError:
            continue
        fx = FX_TO_USD.get(bruto_cur)
        if fx is None:
            continue
        usd = val * fx
        if not (0.3 <= usd <= 60):
            continue
        ctx = texto[max(0, m.start() - 90) : m.end() + 90].lower()
        if not re.search(
            r"(/mo|/m[oê]s|month|monat|mensal|/m\b|мес|mois|mese|mies)", ctx
        ):
            continue
        if melhor[0] is None or usd < melhor[0]:
            melhor = (round(usd, 2), m.group(0).strip())
    return melhor


def sondar(dominio: str, enxuto: bool = False) -> dict:
    dominio = dominio.strip().lower().replace("https://", "").replace("http://", "").strip("/")
    resultado: dict = {
        "dominio": dominio,
        "ok": False,
        "varejo_vps": False,
        "menor_preco_usd": None,
        "menor_preco_original": None,
        "smtp_evidencias": [],
        "smtp_classificacao": "sem_evidencia",
        "rdns": "nao_documentado",
        "rdns_evidencias": [],
        "urls_fonte": [],
    }
    with httpx.Client(headers=HEADERS) as client:
        home = fetch(client, f"https://{dominio}/")
        if home is None:
            home = fetch(client, f"http://{dominio}/")
        if home is None:
            return resultado
        resultado["ok"] = True
        resultado["urls_fonte"].append(f"https://{dominio}/")
        textos_politica: list[tuple[str, str]] = []
        textos_planos: list[tuple[str, str]] = [("home", home)]
        plan_paths = PLAN_PATHS_ENXUTO if enxuto else PLAN_PATHS
        policy_paths = POLICY_PATHS_ENXUTO if enxuto else POLICY_PATHS

        for path in plan_paths:
            texto = fetch(client, f"https://{dominio}/{path}")
            if texto:
                textos_planos.append((path, texto))
                resultado["urls_fonte"].append(f"https://{dominio}/{path}")
            time.sleep(0.15)
        for path in policy_paths:
            texto = fetch(client, f"https://{dominio}/{path}")
            if texto:
                textos_politica.append((path, texto))
                resultado["urls_fonte"].append(f"https://{dominio}/{path}")
            time.sleep(0.15)

        corpus_planos = " ".join(t for _, t in textos_planos)
        corpus_politica = " ".join(t for _, t in textos_politica)
        corpus = corpus_planos + " " + corpus_politica

        resultado["varejo_vps"] = bool(RE_RETAIL.search(corpus_planos))

        evid_smtp: list[dict] = []
        for origem, texto in textos_politica + textos_planos:
            for trecho in janelas(texto, RE_SMTP, limite=3):
                evid_smtp.append(
                    {
                        "pagina": origem,
                        "trecho": trecho[:400],
                        "classe": classificar_smtp(trecho),
                    }
                )
        resultado["smtp_evidencias"] = evid_smtp[:8]
        classes = {e["classe"] for e in evid_smtp}
        if "permitido" in classes or "liberavel_ou_ambiguo" in classes:
            resultado["smtp_classificacao"] = (
                "forte_positiva" if "permitido" in classes else "forte_liberavel"
            )
        elif evid_smtp and "negado" in classes:
            resultado["smtp_classificacao"] = "negativa"
        elif evid_smtp:
            resultado["smtp_classificacao"] = "fraca_neutra"

        evid_rdns: list[dict] = []
        for origem, texto in textos_politica + textos_planos:
            for trecho in janelas(texto, RE_RDNS, limite=2):
                evid_rdns.append({"pagina": origem, "trecho": trecho[:300]})
        resultado["rdns_evidencias"] = evid_rdns[:5]
        if evid_rdns:
            resultado["rdns"] = "documentado"

        preco, original = menor_preco_usd(corpus_planos)
        resultado["menor_preco_usd"] = preco
        resultado["menor_preco_original"] = original
    return resultado


def dominios_da_base(db_path: Path, min_score: int) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT DISTINCT domain FROM providers
            WHERE domain IS NOT NULL AND domain != ''
              AND COALESCE(status, '') != 'editorial'
              AND (score >= ? OR source_url LIKE '%lowendbox%')
            ORDER BY domain
            """,
            (min_score,),
        ).fetchall()
        return [r[0] for r in rows]
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dominios", nargs="*", default=[])
    parser.add_argument("--base", action="store_true", help="puxar dominios da base SQLite")
    parser.add_argument("--min-score", type=int, default=35)
    parser.add_argument("--db", default=str(Path(__file__).resolve().parent.parent / "vps_radar.db"))
    parser.add_argument("--saida", default="/tmp/retail_probe.json")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--enxuto", action="store_true", help="usar listas curtas de paths")
    args = parser.parse_args()

    dominios = list(dict.fromkeys(args.dominios))
    if args.base:
        dominios = list(dict.fromkeys(dominios + dominios_da_base(Path(args.db), args.min_score)))
    if not dominios:
        print("Nenhum dominio para sondar.", file=sys.stderr)
        return 1

    print(f"Sondando {len(dominios)} dominios com {args.workers} workers...")
    resultados: list[dict] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futuros = {pool.submit(sondar, d, args.enxuto): d for d in dominios}
        for fut in as_completed(futuros):
            res = fut.result()
            resultados.append(res)
            print(
                f"  {res['dominio']:<35} ok={res['ok']} varejo={res['varejo_vps']} "
                f"preco_usd={res['menor_preco_usd']} smtp={res['smtp_classificacao']} "
                f"rdns={res['rdns']}"
            )

    resultados.sort(key=lambda r: (r["smtp_classificacao"] != "forte_positiva", r["dominio"]))
    Path(args.saida).write_text(json.dumps(resultados, indent=2, ensure_ascii=False))
    aprovados = [
        r for r in resultados
        if r["ok"] and r["varejo_vps"]
        and r["menor_preco_usd"] is not None and r["menor_preco_usd"] <= 10.5
        and r["smtp_classificacao"] in ("forte_positiva", "forte_liberavel")
    ]
    print(f"\nResumo: {len(aprovados)}/{len(resultados)} passam no filtro duro (preco<=10.5 + SMTP forte + varejo).")
    for r in aprovados:
        print(f"  PASSOU: {r['dominio']} (${r['menor_preco_usd']}, rdns={r['rdns']})")
    print(f"JSON completo em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
