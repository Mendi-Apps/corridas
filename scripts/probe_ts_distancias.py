"""Scratch probe (branch probe-distancias, never merged), round 3:
Central da Corrida modalities/prices per event, and the goMI (Minhas Inscrições
V4) app's data API. Writes probe-output/fontes3/*.json for local analysis."""
import json, re, os, traceback
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin
from scraper.http_client import get

OUT = "probe-output/fontes3"
os.makedirs(OUT, exist_ok=True)


def dump(name, obj):
    with open(f"{OUT}/{name}", "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
    print("wrote", name)


def fetch(u, **kw):
    try:
        r = get(u, **kw)
        try:
            body = r.json()
        except Exception:
            body = r.text[:30000]
        return {"status": r.status_code, "body": body}
    except Exception as e:
        return {"erro": str(e)}


def section(name, fn):
    try:
        fn()
    except Exception:
        traceback.print_exc()
        dump(f"{name}_erro.json", traceback.format_exc())


# --- Central da Corrida: modalities + prices per event --------------------
def central():
    from scraper.sources import central_da_corrida as cc
    from scraper.utils import today_iso
    evs = get(f"{cc.API_URL}?Data_evento=gte.{today_iso()}").json()
    base = cc.API_URL.rsplit("/", 1)[0]

    def one(i_e):
        i, e = i_e
        eid, slug = e.get("id") or e.get("UniqueID"), e.get("slug")
        return {
            "id": eid, "slug": slug, "nome": e.get("Nome_evento"),
            "modalidades": fetch(f"{base}/modalidades-por-evento/{eid}"),
            "precos": fetch(f"{base}/list-precos?evento={slug}"),
            "por_slug": fetch(f"{base}/evento-por-slug?slug={slug}") if i < 5 else None,
        }
    with ThreadPoolExecutor(8) as ex:
        dump("central_modalidades.json", list(ex.map(one, enumerate(evs))))


# --- goMI (Minhas Inscrições V4): find the app's data API -------------------
def gomi():
    from scraper.sources import minhas_inscricoes as mi
    items = []
    off = 0
    while off is not None and off < 400:
        d = get(mi.EVENTOS_API, params={"offset": off, "limit": 24},
                extra_headers={"Accept": "application/json", "Referer": mi.CALENDARIO_URL}).json()
        items += d.get("items") or []
        nxt = d.get("nextOffset")
        off = nxt if isinstance(nxt, int) and nxt > off else None
    v4 = [i for i in items if i.get("portal") == "V4"]
    dump("gomi_v4_items.json", v4[:5])
    out = {}
    if v4:
        ev = v4[0]
        page = ev["link"]
        html = get(page).text
        out["page_html"] = html[:60000]
        srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
        hits = []
        for s in srcs[:60]:
            u = urljoin(page, s)
            try:
                js = get(u).text
            except Exception:
                continue
            for m in re.finditer(r'https?://[A-Za-z0-9.-]+(?:/[A-Za-z0-9_/.{}$-]*)?|["\'`]/api/[^"\'`]{0,120}', js):
                hits.append({"script": u, "m": m.group(0), "ctx": js[max(0, m.start() - 200): m.end() + 200]})
        out["scripts"] = [urljoin(page, s) for s in srcs]
        out["hits"] = hits[:400]
        cands = {}
        for host in ("https://gominhasinscricoes.com.br", mi.BASE):
            for path in (f"/api/eventos/{ev['slug']}", f"/api/eventos/{ev['id']}",
                         f"/api/evento/{ev['slug']}", f"/api/events/{ev['id']}",
                         f"/api/events/{ev['slug']}", f"/api/eventos/{ev['slug']}/modalidades",
                         f"/api/eventos/{ev['id']}/modalidades", f"/api/eventos/{ev['id']}/kits"):
                cands[host + path] = fetch(host + path, extra_headers={"Accept": "application/json"})
        out["candidates"] = cands
    dump("gomi_api.json", out)


section("central", central)
section("gomi", gomi)
print("done")
