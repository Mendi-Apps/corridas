"""Scratch probe (branch probe-distancias only): categoria.aspx pages."""
import re
from pathlib import Path
from bs4 import BeautifulSoup
from scraper.http_client import get

OUT = Path("probe-output"); OUT.mkdir(exist_ok=True)
for i in (88949, 88993, 89000, 86407):
    try:
        r = get("https://site.ticketsports.com.br/Inscricao/categoria.aspx",
                params={"__idEvento": i, "origem": "novo-site", "lang": "pt"})
    except Exception as e:
        print(i, "ERR", e); continue
    (OUT / f"cat_{i}.html").write_text(r.text)
    print("==", i, r.status_code, r.url, len(r.text))
    soup = BeautifulSoup(r.text, "lxml")
    txt = re.sub(r"\n\s*\n+", "\n", soup.get_text("\n"))
    print(txt[:2500])
