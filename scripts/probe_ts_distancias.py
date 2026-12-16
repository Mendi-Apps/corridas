"""Scratch probe (branch probe-distancias only): registration options for every
Ticket Sports event in data/corridas.json. One consolidated run."""
import json, re, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
from bs4 import BeautifulSoup
from scraper.http_client import HEADERS

OUT = Path("probe-output"); OUT.mkdir(exist_ok=True)
BASE = "https://site.ticketsports.com.br/Inscricao/"
data = json.load(open("data/corridas.json"))["corridas"]
evs = []
for c in data:
    for f in c["fontes"]:
        if f["nome"] == "Ticket Sports":
            m = re.search(r"-(\d{4,6})(?:[/?#]|$)", f["link_evento"])
            if m:
                evs.append((int(m.group(1)), c))
            break
print("events", len(evs))
raw_saved = 0

def one(item):
    global raw_saved
    eid, c = item
    rec = {"eventId": eid, "id": c["id"], "titulo": c["titulo"], "estado": c["estado"],
           "data_evento": c["data_evento"], "site_km": [d["km"] for d in c["distancias"]],
           "fontes": [f["nome"] for f in c["fontes"]], "categorias": [], "erro": None}
    try:
        with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as cl:
            cl.get(BASE + "categoria.aspx", params={"__idEvento": eid, "lang": "pt-BR"})
            r = cl.get(BASE + "Controller/CategoriaController.ashx",
                       params={"eventoId": eid, "tagO": "", "action": "categoria", "lang": "pt-BR"})
            j = r.json()
            if j.get("erro"):
                rec["erro"] = str(j.get("body"))[:200]; return rec
            soup = BeautifulSoup(j.get("body") or "", "lxml")
            for b in soup.select(".bloco-menor[data-id]"):
                cid = b["data-id"]
                nome = (b.select_one(".titulo-categoria-menor") or b).get_text(" ", strip=True)
                p = cl.post(BASE + "Controller/CategoriaController.ashx", data={"__idMOD": cid, "__idEV": eid})
                try:
                    pj = p.json()
                except Exception:
                    pj = {"erro": True, "body": p.text[:300]}
                body = pj.get("body") or ""
                if raw_saved < 6:
                    raw_saved += 1
                    (OUT / f"opts_{eid}_{cid}.html").write_text(body if isinstance(body, str) else json.dumps(body))
                ops = []
                if not pj.get("erro"):
                    os_ = BeautifulSoup(body, "lxml")
                    for inp in os_.select("input[name=idCE]"):
                        holder = inp.find_parent(attrs={"data-info": True})
                        txt = (holder.get("data-info") if holder else inp.parent.get_text(" ", strip=True))
                        ops.append({"info": txt, "text": inp.parent.get_text(" ", strip=True)[:200],
                                    "attrs": {k: v for k, v in inp.attrs.items() if k != "class"}})
                rec["categorias"].append({"id": cid, "nome": nome, "erro": pj.get("erro"), "opcoes": ops})
    except Exception as e:
        rec["erro"] = repr(e)[:200]
    return rec

t = time.time()
with ThreadPoolExecutor(8) as ex:
    res = list(ex.map(one, evs))
Path("probe-output/ts_opcoes.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
print("done", len(res), "in", round(time.time() - t), "s; errors", sum(1 for r in res if r["erro"]))
