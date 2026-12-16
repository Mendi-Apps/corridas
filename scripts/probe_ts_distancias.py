"""Scratch probe (branch probe-distancias, never merged): raw data behind the
distances of Central da Corrida, TF Sports, Minhas Inscrições, US Road Running.
Writes probe-output/fontes/*.json for local analysis."""
import json, re, os, traceback
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from scraper.http_client import get

OUT = "probe-output/fontes"
os.makedirs(OUT, exist_ok=True)

def dump(name, obj):
    with open(f"{OUT}/{name}", "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
    print("wrote", name)

def js_endpoints(page_url, patterns):
    """Script bundles of a page and the API-looking strings in them."""
    out = {"scripts": [], "hits": {}}
    try:
        html = get(page_url).text
    except Exception as e:
        return {"erro": str(e)}
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    from urllib.parse import urljoin
    for s in srcs[:60]:
        u = urljoin(page_url, s)
        out["scripts"].append(u)
        try:
            js = get(u).text
        except Exception:
            continue
        for p in patterns:
            for m in re.finditer(p, js):
                ctx = js[max(0, m.start() - 150): m.end() + 150]
                out["hits"].setdefault(p, []).append({"script": u, "ctx": ctx})
    for p in out["hits"]:
        out["hits"][p] = out["hits"][p][:40]
    return out

def section(name, fn):
    try:
        fn()
    except Exception:
        traceback.print_exc()
        dump(f"{name}_erro.json", traceback.format_exc())

# --- Central da Corrida ---------------------------------------------------
def central():
    from scraper.sources import central_da_corrida as cc
    from scraper.utils import today_iso
    evs = get(f"{cc.API_URL}?Data_evento=gte.{today_iso()}").json()
    dump("central_api.json", evs)
    dump("central_js.json", js_endpoints(cc.BASE + "/", [r"functions/v1/[A-Za-z0-9_-]+", r"rest/v1/[A-Za-z0-9_]+", r"[Pp]ercurso[A-Za-z_]*"]))
    # the event page (SPA) — first 3 events' HTML, to see what it loads
    pages = {}
    for e in evs[:3]:
        slug = e.get("slug")
        if slug:
            try:
                pages[slug] = get(f"{cc.BASE}/evento/{slug}").text[:20000]
            except Exception as ex:
                pages[slug] = str(ex)
    dump("central_pages.json", pages)

# --- TF Sports ------------------------------------------------------------
def tf():
    from scraper.sources import tf_sports as t
    pairs = t.fetch_catalog(lambda it: True, "TF probe")
    dump("tf_details.json", [{"item": it, "detail": d} for it, d in pairs])
    dump("tf_js.json", js_endpoints(t.BASE + "/", [r"bff-athletes[^\"'`]*", r"/activities/[^\"'`]{0,80}", r"[\"'`/](?:modalit|categor|pricing|ticket|kit)[A-Za-z]*[\"'`/]"]))
    # candidate sub-resources of the activity detail
    cand = ["pricings", "pricing", "prices", "categories", "modalities", "tickets", "kits", "distances", "products", "subscriptions/options"]
    res = {}
    for it, d in pairs[:3]:
        aid = it["activityId"]
        for c in cand:
            u = f"{t.API}/activities/{aid}/{c}"
            try:
                r = get(u, extra_headers=t._API_HEADERS)
                res[u] = {"status": r.status_code, "body": r.text[:3000]}
            except Exception as ex:
                res[u] = {"erro": str(ex)[:300]}
    dump("tf_candidates.json", res)

# --- Minhas Inscrições ----------------------------------------------------
def mi():
    from scraper.sources import minhas_inscricoes as m
    items = m._fetch_all_items()
    dump("mi_items.json", items)
    metas = [x for x in (m._parse_item(i) for i in items if m._is_running(i)) if x]
    def one(meta):
        rec = {"meta": meta}
        try:
            r = get(meta["redirect_url"])
            rec["url"] = str(r.url)
            soup = BeautifulSoup(r.text, "lxml")
            mods = []
            for h in soup.find_all(re.compile("^h[1-6]$")):
                if re.search(r"modalidade|dist[âa]ncia|percurso", h.get_text(" ", strip=True), re.I):
                    par = h.find_parent()
                    mods.append(par.get_text(" | ", strip=True)[:600] if par else "")
            rec["modalidades"] = mods
            cards = []
            for a in soup.find_all("a", href=re.compile(r"inscricaomobile", re.I)):
                card = a.find_parent()
                cards.append({"href": a["href"], "card": (card.get_text(" | ", strip=True)[:600] if card else "")})
            rec["cards"] = cards[:12]
            insc = [c["href"] for c in cards if "chave=" in c["href"]]
            if insc:
                r2 = get(insc[0])
                s2 = BeautifulSoup(r2.text, "lxml")
                rec["insc_url"] = str(r2.url)
                rec["insc_selects"] = [
                    {"name": s.get("name") or s.get("id"), "opts": [o.get_text(" ", strip=True) for o in s.find_all("option")][:40]}
                    for s in s2.find_all("select")
                ]
                rec["insc_text"] = s2.get_text(" | ", strip=True)[:3000]
                rec["insc_html"] = r2.text[:15000]
        except Exception as ex:
            rec["erro"] = str(ex)[:300]
        return rec
    with ThreadPoolExecutor(8) as ex:
        recs = list(ex.map(one, metas))
    dump("mi_eventos.json", recs)

# --- US Road Running ------------------------------------------------------
def usrr():
    from scraper.sources import usroadrunning as u
    r = get(u._SEARCH, params={"event_type": "running_race", "state": "CA"}, timeout=30)
    blocks = u._ld_blocks(r.text)
    dump("usrr_blocks_CA.json", blocks[:40])

for name, fn in [("central", central), ("tf", tf), ("mi", mi), ("usrr", usrr)]:
    section(name, fn)
print("done")
