"""Scratch probe (branch probe-distancias only): find TicketSports category API."""
import json, re
from pathlib import Path
from scraper.http_client import get

OUT = Path("probe-output"); OUT.mkdir(exist_ok=True)
html = Path("probe-output/page_88949.html").read_text()
srcs = sorted(set(re.findall(r'src="(/_next/static/[^"]+\.js)"', html)))
hits = {}
for s in srcs:
    try:
        js = get("https://www.ticketsports.com.br" + s).text
    except Exception as e:
        print("ERR", s, e); continue
    found = set(re.findall(r'["\'`]((?:https?:)?//[a-z0-9.\-]*ticketsports[a-z0-9.\-]*/[^"\'`\s]{0,120}|/api/[^"\'`\s]{0,120})["\'`]', js))
    found |= set(re.findall(r'["\'`]([A-Za-z]*(?:[Cc]ategor|[Mm]odalit|[Tt]icket[Tt]ype|[Rr]egistration)[A-Za-z/]*)["\'`]', js))
    if found:
        hits[s] = sorted(found)
        print("==", s)
        for f in sorted(found):
            print("  ", f)
Path("probe-output/js_hits.json").write_text(json.dumps(hits, indent=1))
