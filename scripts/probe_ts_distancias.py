"""Scratch probe (branch probe-distancias only): categoria.aspx."""
import re
from pathlib import Path
from scraper.http_client import get

OUT = Path("probe-output"); OUT.mkdir(exist_ok=True)
js = get("https://www.ticketsports.com.br/_next/static/chunks/3868-a92d3e99b83f0157.js").text
for m in re.finditer(r"categoria\.aspx", js):
    print("CTX:", js[max(0, m.start()-700): m.end()+300].replace("\n", " "))
