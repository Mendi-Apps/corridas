"""Scratch probe (branch probe-distancias only): dump TicketSports API shapes."""
import json, sys, re
from pathlib import Path
from scraper.http_client import get

OUT = Path("probe-output"); OUT.mkdir(exist_ok=True)
IDS = [86407, 88949, 88514, 89074, 89000, 88312, 88993, 89094]

lst = get("https://www.ticketsports.app/api/events/list",
          params={"quantity": 2000, "atlheteId": 0, "term": ""}).json()
(OUT / "list.json").write_text(json.dumps(lst, ensure_ascii=False, indent=1))
print("list", len(lst), "keys", sorted(lst[0].keys()))
for i in IDS:
    try:
        r = get("https://www.ticketsports.app/api/events/detail", params={"eventId": i})
        (OUT / f"detail_{i}.json").write_text(json.dumps(r.json(), ensure_ascii=False, indent=1))
        print("detail", i, r.status_code, sorted(r.json().keys()))
    except Exception as e:
        print("detail", i, "ERR", e)
for i in IDS[:3]:
    ev = next((e for e in lst if e.get("eventId") == i), None)
    uri = (ev or {}).get("uri")
    if not uri:
        continue
    if uri.startswith("//"):
        uri = "https:" + uri
    try:
        r = get(uri)
        (OUT / f"page_{i}.html").write_text(r.text)
        print("page", i, r.status_code, len(r.text))
    except Exception as e:
        print("page", i, "ERR", e)
