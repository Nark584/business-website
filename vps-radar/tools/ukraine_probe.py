"""Sondagem de hosters ucranianos: VPS <= US$10, porta 25 (A/B/C) e rDNS/PTR.

Padroes em ucraniano/russo/ingles para evidencia de SMTP e PTR.
Uso: .venv/bin/python tools/ukraine_probe.py [dominio ...]
"""

from __future__ import annotations

import re
import sys

import httpx
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "uk,ru;q=0.9,en;q=0.8",
}

PADRAO_SMTP = re.compile(
    r"(ports?\s*25|25\s*порт|порт\s*25|порта\s*25|25-й\s*порт|25\s*tcp|tcp\s*25|"
    r"smtp|почтов\w+\s+сервер|поштов\w+\s+сервер|вихідн\w+\s+(smtp|пошт\w+)|"
    r"исходящ\w+\s+(smtp|почт\w+)|відправ\w+\s+лист|отправ\w+\s+письм)",
    re.I,
)
PADRAO_RDNS = re.compile(
    r"(rdns|reverse\s+dns|ptr\s*[-\s]?(record|запис\w*|entry)|зворотн\w+\s+(dns|зон\w*)|"
    r"обратн\w+\s+(dns|зон\w*)|реверс\w+\s+(dns|запис\w*))",
    re.I,
)
PADRAO_ABERTA = re.compile(
    r"(відкрит\w*|открыт\w*|не\s+блоку\w+|не\s+заблокован\w*|без\s+заявк\w*|"
    r"без\s+обмежень|без\s+ограничен\w*|open\s+by\s+default|not\s+blocked|"
    r"we\s+do\s+not\s+block|no\s+port\s+block)",
    re.I,
)
PADRAO_TICKET = re.compile(
    r"(ticket|тикет|заявк\w+|звернен\w+\s+до\s+підтрим|обратит\w+\s+в\s+поддерж|"
    r"по\s+запросу|за\s+запитом|on\s+request|support\s+request)",
    re.I,
)
RE_PRECO = re.compile(
    r"(\d[\d\s.,]{1,9})\s*(грн|₴|uah|руб|usd|\$)|(грн|₴|uah|usd|\$)\s*(\d[\d\s.,]{1,9})",
    re.I,
)

PATHS = [
    "/", "/vps", "/vps/", "/vds", "/vds/", "/ua/vps/", "/vps-hosting", "/ua/vds/",
    "/hosting/vps/", "/cloud/", "/terms", "/terms/", "/oferta/", "/pravyla/",
    "/rules/", "/faq", "/faq/", "/wiki/", "/knowledge-base/", "/base/",
    "/public-offer/", "/dogovir/", "/contract/",
]


def trechos(texto: str, regex: re.Pattern, largura: int = 140, limite: int = 3) -> list[str]:
    out = []
    for m in list(regex.finditer(texto))[:limite]:
        ini = max(0, m.start() - largura)
        out.append(texto[ini : m.end() + largura][: largura * 2 + 20])
    return out


def main() -> int:
    dominios = sys.argv[1:] or [
        "hostpro.ua", "cityhost.ua", "deltahost.com", "freehost.com.ua",
        "ukraine.com.ua", "hostiq.ua",
    ]
    with httpx.Client(headers=HEADERS, timeout=15, follow_redirects=True) as client:
        for dominio in dominios:
            print("=" * 74)
            print(dominio)
            visto: set[str] = set()
            acessivel = False
            for path in PATHS:
                url = f"https://{dominio}{path}"
                try:
                    resp = client.get(url)
                except httpx.HTTPError:
                    continue
                if resp.status_code != 200 or len(resp.content) < 400:
                    continue
                final = str(resp.url)
                if final in visto:
                    continue
                visto.add(final)
                soup = BeautifulSoup(resp.text, "html.parser")
                for tag in soup(["script", "style", "noscript"]):
                    tag.decompose()
                texto = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
                acessivel = True
                eh_vps = bool(re.search(r"(vps|vds|kvm|віртуальн\w+\s+сервер|виртуальн\w+\s+сервер)", texto, re.I))
                precos = [m.group(0).strip() for m in RE_PRECO.finditer(texto)][:10]
                smtp = trechos(texto, PADRAO_SMTP)
                rdns = trechos(texto, PADRAO_RDNS, limite=2)
                aberta = bool(PADRAO_ABERTA.search(texto))
                ticket = bool(PADRAO_TICKET.search(texto))
                if eh_vps or smtp or rdns or precos:
                    print(f"  {path:<22} {len(texto):>6}c vps={eh_vps} aberta_kw={aberta} ticket_kw={ticket}")
                    print(f"    PRECOS: {precos}")
                    for h in smtp:
                        print(f"    SMTP> {h}")
                    for h in rdns:
                        print(f"    RDNS> {h}")
            if not acessivel:
                print("  INACESSIVEL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
