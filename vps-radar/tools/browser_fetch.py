"""Fetch de paginas com protecao anti-bot via Playwright (Chromium headless).

Uso:
    .venv/bin/python tools/browser_fetch.py URL [URL...]

Imprime por pagina: status, URL final, tamanho do texto e trechos com
padroes de SMTP/porta 25/rDNS/precos.
"""

from __future__ import annotations

import re
import sys

from playwright.sync_api import sync_playwright

PADRAO = re.compile(
    r"(ports?\s*25|smtp|mail\s*servers?|mailserver|mail\s*ports?|e-?mail\s*server|"
    r"rdns|reverse\s+dns|ptr\s*record|25\s*порт|порт\s*25|почтов\w+\s+сервер)",
    re.I,
)
RE_PRECO = re.compile(
    r"(?:[$€£₽₴]|USD|EUR|GBP|UAH|RUB|грн|руб)\s?\d[\d.,]*|\d[\d.,]*\s?(?:[$€£₽₴]|USD|EUR|грн|руб)"
)


def main() -> int:
    urls = sys.argv[1:]
    if not urls:
        print("informe URLs", file=sys.stderr)
        return 1
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
            ),
            locale="en-US",
        )
        page = ctx.new_page()
        for url in urls:
            print("=" * 72)
            print(url)
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
                for _ in range(12):
                    page.wait_for_timeout(2500)
                    titulo_atual = page.title()
                    if "just a moment" not in titulo_atual.lower() and "attention required" not in titulo_atual.lower():
                        break
                status = resp.status if resp else "?"
                texto = re.sub(r"\s+", " ", page.inner_text("body"))
                print(f"status={status} final={page.url[:80]} chars={len(texto)}")
                titulo = page.title()
                print(f"titulo={titulo[:90]}")
                for m in list(PADRAO.finditer(texto))[:5]:
                    ini = max(0, m.start() - 150)
                    print("   ...", texto[ini : m.end() + 150][:330])
                precos = RE_PRECO.findall(texto)[:15]
                print("   PRECOS:", precos)
            except Exception as exc:  # noqa: BLE001
                print(f"FALHA {type(exc).__name__}: {str(exc)[:120]}")
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
