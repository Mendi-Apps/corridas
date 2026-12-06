"""Scraper for carrerasmexico.com — Mexican race registration platform.

Since the v3.12 redesign (2026-11) the site no longer embeds the Tiempometa
widget; it lists and sells its own events. The calendar page
(/calendario) loads them client-side from a public JSON endpoint — the same
anonymous GET the page's own script makes:

    GET /bknd/archivosPHP/listarEvnts
        → {"evnts": [{cdo, evnt, fchIni "YYYY-MM-DD HH:MM:SS", estdo (state
                      name), ubicn (venue), pais, depte (sport), urlEvnt (slug),
                      imgPortada, vbleweb, ...}]}

The list has no distances. Each event's registration page
(/registro/<urlEvnt>) server-renders them in its "Distancias y precios" block
(one ``.cv-dist__name`` per distance: "5 kilometros", "100 metros") and carries
a SportsEvent JSON-LD (eventStatus, location, image). The title is never parsed
for distances or location.

The list also carries organizer contact fields; they are never read.
"""
from __future__ import annotations
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from bs4 import BeautifulSoup

from ..http_client import get
from ..models import Corrida, Distancia, FonteInfo, PeriodoInscricao
from ..utils import normalize_titulo, now_iso, today_iso, extract_distances_from_text
from .. import geo as _geo

SOURCE_NAME = "Carreras México"
BASE = "https://carrerasmexico.com"
LIST_URL = f"{BASE}/bknd/archivosPHP/listarEvnts"
EVENT_URL = f"{BASE}/registro/{{slug}}"
IMAGE_URL = f"{BASE}/ftnd/graficos/eventos/{{file}}"

_LIST_HEADERS = {"Accept": "application/json", "Referer": f"{BASE}/calendario"}

# The platform's own sport labels (``depte``) that are running.
_RUNNING_SPORTS = {"carreras", "trail"}
_CANCELLED_STATUS = re.compile(r"EventCancelled|EventPostponed", re.IGNORECASE)

# State names as the platform writes them → ISO 3166-2:MX codes used by
# web/locations/MX.json. Names not listed are matched by geo.validate_estado.
_STATE_NAME_TO_CODE = {
    "ciudad de mexico": "CMX", "ciudad de méxico": "CMX", "cdmx": "CMX",
    "estado de mexico": "MEX", "estado de méxico": "MEX",
}

_KM_WORD = re.compile(r"\bkil[oó]metros?\b", re.IGNORECASE)
_METERS = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*(?:metros?|mts?)\b", re.IGNORECASE)


def scrape() -> list[Corrida]:
    resp = get(LIST_URL, extra_headers=_LIST_HEADERS, source=SOURCE_NAME, timeout=30)
    resp.raise_for_status()
    eventos = resp.json().get("evnts") or []
    today = today_iso()

    candidatos = []
    for ev in eventos:
        if str(ev.get("vbleweb", 1)) != "1":
            continue
        if (ev.get("depte") or "").strip().lower() not in _RUNNING_SPORTS:
            continue
        if (ev.get("fchIni") or "")[:10] < today or not ev.get("urlEvnt"):
            continue
        candidatos.append(ev)
    print(f"[{SOURCE_NAME}] {len(eventos)} evento(s) no calendário, {len(candidatos)} de corrida")

    corridas: list[Corrida] = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futures = {ex.submit(_build_corrida, ev): ev for ev in candidatos}
        for fut in as_completed(futures):
            ev = futures[fut]
            try:
                c = fut.result()
            except Exception as e:
                print(f"[{SOURCE_NAME}] erro em {ev.get('evnt')!r}: {e}")
                continue
            if c:
                corridas.append(c)
    print(f"[{SOURCE_NAME}] {len(corridas)} corridas encontradas")
    return corridas


def _build_corrida(ev: dict) -> Corrida | None:
    titulo = normalize_titulo(ev.get("evnt") or "")
    if len(titulo) < 3:
        return None
    link = EVENT_URL.format(slug=ev["urlEvnt"])

    resp = get(link, source=SOURCE_NAME, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")
    ld = _sports_event(soup)
    if _CANCELLED_STATUS.search(str(ld.get("eventStatus") or "")):
        print(f"[{SOURCE_NAME}] cancelado/adiado, pulando: {titulo!r}")
        return None

    distancias = _distances(soup)
    if not distancias:
        print(f"[{SOURCE_NAME}] sem distâncias, pulando: {titulo!r}")
        return None

    inicio = ev.get("fchIni") or ""
    data = inicio[:10]
    m = re.match(r"\d{4}-\d{2}-\d{2}[ T](\d{2}):(\d{2})", inicio)
    horario = f"{m.group(1)}:{m.group(2)}" if m and (m.group(1), m.group(2)) != ("00", "00") else None

    address = ((ld.get("location") or {}).get("address") or {}) if isinstance(ld.get("location"), dict) else {}
    estado_nome = (ev.get("estdo") or address.get("addressRegion") or "").strip()
    venue = (ev.get("ubicn") or address.get("addressLocality") or "").strip()
    estado = _state_code(estado_nome)
    if not estado:
        _, estado = _geo.resolve(", ".join(p for p in (venue, estado_nome) if p), "", "MX")
    if not estado:
        print(f"[{SOURCE_NAME}] estado indeterminável, pulando: {titulo!r} ({estado_nome!r})")
        return None
    cidade = venue.split(",")[0].strip() or estado_nome
    localizacao = ", ".join(p for p in (venue, estado_nome) if p)

    fecha = (ev.get("fchCrreInsc") or "")[:10] or None
    periodo = PeriodoInscricao(abertura=None, encerramento=fecha) if fecha else None
    inscricoes_abertas = (fecha >= today_iso()) if fecha else None

    imagem = None
    if ev.get("imgPortada"):
        imagem = IMAGE_URL.format(file=ev["imgPortada"])
    elif isinstance(ld.get("image"), str):
        imagem = ld["image"]

    ev_id = ev.get("cdo") or ev["urlEvnt"]
    now = now_iso()
    return Corrida(
        id=f"cm_{ev_id}",
        titulo=titulo,
        data_evento=data,
        horario=horario,
        localizacao=localizacao,
        cidade=cidade,
        estado=estado,
        pais="MX",
        distancias=distancias,
        imagem_url=imagem,
        inscricoes_abertas=inscricoes_abertas,
        periodo_inscricao=periodo,
        fontes=[FonteInfo(nome=SOURCE_NAME, link_evento=link, links_inscricao=[link], tipo="inscricao")],
        miss_count=0,
        first_seen_at=now,
        updated_at=now,
    )


def _sports_event(soup: BeautifulSoup) -> dict:
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except ValueError:
            continue
        for obj in data if isinstance(data, list) else [data]:
            if isinstance(obj, dict) and obj.get("@type") in ("SportsEvent", "Event"):
                return obj
    return {}


def _distances(soup: BeautifulSoup) -> list[Distancia]:
    """Distances from the "Distancias y precios" block (one name per row)."""
    kms: list[float] = []
    for el in soup.select(".cv-dist__name"):
        label = el.get_text(" ", strip=True)
        found = extract_distances_from_text(_KM_WORD.sub("km", label), min_km=1.0, named_in_prose=True)
        if not found:
            m = _METERS.search(label)
            if m:
                meters = float(m.group(1).replace(",", "."))
                if meters >= 1000:
                    found = [round(meters / 1000, 3)]
        for km in found:
            if not any(abs(k - km) < 0.05 for k in kms):
                kms.append(km)
    return [Distancia(km=km, data=None, horario=None) for km in sorted(kms)]


def _state_code(name: str) -> str:
    if not name:
        return ""
    return _STATE_NAME_TO_CODE.get(name.lower()) or _geo.validate_estado("MX", name)
