"""Scraper for minhasinscricoes.com.br — Brazilian race registration platform.

The site was rebuilt in Nov/2026 (Next.js). The old server-rendered calendar
(/pt-br/calendario?url=<modality>, `.thumbnail.card-default` cards) now just
redirects to the home page, which is why this source returned 0 events from
2026-11-11 on.

The new calendar (/calendario) loads its cards from a public JSON endpoint,
the same one its "Carregar mais" button calls:

    GET /api/eventos?offset=<N>&limit=<page size>
    → {"items": [...], "total": <int>, "nextOffset": <int | null>}

Each item carries the title (`name`), date (`eventDate`, UTC midnight of the
local day), location (`location`, "City - UF"), categories (`categories`, the
platform's "Tipo de Evento") and the registration link (`link`). The server
caps the page size at 24, so we follow `nextOffset` until it is null — every
event is fetched, never a fixed page count (CLAUDE.md: no result caps).

The listing has no distances (`modalities` is always empty), so each running
event's detail page is fetched for them, as before:

  * Events still on the legacy portal link to
    `mi.minhasinscricoes.com.br/ClickEventos/Redirecionar?...&keycode=<uuid>`,
    which serves the server-rendered event page. Distances and start time are
    read from its "Sobre o Evento" prose; `og:url` gives the canonical URL. The
    keycode is the same key the old calendar cards carried, so event IDs
    (`mi_<keycode>`) are unchanged across the redesign.
  * Events on the new goMI portal (`gominhasinscricoes.com.br/evento/<slug>`)
    are a client-side app: the public HTML holds no event data, so they are
    skipped (counted in the log) until a public structured source exists.
"""
from __future__ import annotations
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from ..http_client import get
from ..models import Corrida, Distancia, FonteInfo
from ..utils import normalize_time, normalize_titulo, now_iso, today_iso, extract_distances_from_text
from .. import geo as _geo

BASE = "https://minhasinscricoes.com.br"
CALENDARIO_URL = f"{BASE}/calendario"
EVENTOS_API = f"{BASE}/api/eventos"
SOURCE_NAME = "Minhas Inscrições"

# Page size requested from the listing API (the server caps it at 24). This is
# a per-request size, not a result cap — pagination continues until the API
# reports no next page.
_PAGE_SIZE = 24

# Which of the platform's "Tipo de Evento" categories count as running. This is
# classification (whether an event is a race), not event data. Walks, virtual
# challenges, obstacle races and non-running sports stay out.
_RUNNING_CATEGORY = re.compile(r"corrida|trail|ultra|maratona|montanha", re.IGNORECASE)
_NON_RUNNING_CATEGORY = re.compile(r"virtual|obst[aá]culo", re.IGNORECASE)

# Event dates are published as UTC midnight of the local (Brasília) day.
_BRT = timezone(timedelta(hours=-3))

# Drop hydration/abastecimento mentions that aren't race distances
_INTERVAL = re.compile(
    r"a cada \d+(?:[.,]\d+)?\s*km?\b|cada \d+(?:[.,]\d+)?\s*km?\b"
    r"|\d+(?:[.,]\d+)?\s*km?\s*(?:de hidrat|de água|de abastec)",
    re.IGNORECASE,
)


def scrape() -> list[Corrida]:
    items = _fetch_all_items()
    print(f"[{SOURCE_NAME}] {len(items)} evento(s) no calendário")

    metas: list[dict] = []
    not_running = skipped_portal = 0
    for item in items:
        if not _is_running(item):
            not_running += 1
            continue
        try:
            meta = _parse_item(item)
        except Exception as e:
            print(f"[{SOURCE_NAME}] erro ao ler '{item.get('name')}': {e}")
            continue
        if meta is None:
            continue
        if not meta["keycode"]:
            skipped_portal += 1
            continue
        metas.append(meta)
    print(
        f"[{SOURCE_NAME}] {len(metas)} candidato(s) de corrida; "
        f"{not_running} fora de corrida; {skipped_portal} sem página pública de detalhe (goMI/externo)"
    )

    # One detail fetch per event — run them in parallel (CLAUDE.md: large
    # source → more parallelism, never caps).
    corridas: list[Corrida] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(_build_corrida, m): m for m in metas}
        for fut in as_completed(futures):
            try:
                corrida = fut.result()
                if corrida:
                    corridas.append(corrida)
            except Exception as e:
                print(f"[{SOURCE_NAME}] erro: {e}")

    print(f"[{SOURCE_NAME}] {len(corridas)} corridas encontradas")
    return corridas


def _fetch_all_items() -> list[dict]:
    """Every event the calendar lists, following `nextOffset` to the end."""
    items: list[dict] = []
    seen: set[str] = set()
    offset: int | None = 0
    while offset is not None:
        try:
            resp = get(
                EVENTOS_API,
                params={"offset": offset, "limit": _PAGE_SIZE},
                source=SOURCE_NAME,
                extra_headers={"Accept": "application/json", "Referer": CALENDARIO_URL},
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            print(f"[{SOURCE_NAME}] erro na API (offset {offset}): {e}")
            break
        page = data.get("items") or []
        new = 0
        for item in page:
            key = str(item.get("id") or "")
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            items.append(item)
            new += 1
        next_offset = data.get("nextOffset")
        # Stop on the last page, and defensively on a page that adds nothing
        # (an API that clamps an out-of-range offset would otherwise loop).
        if not page or not new or not isinstance(next_offset, int) or next_offset <= offset:
            break
        offset = next_offset
    return items


def _is_running(item: dict) -> bool:
    cats = [c for c in (item.get("categories") or []) if c] or [item.get("category") or ""]
    joined = " | ".join(cats)
    return bool(_RUNNING_CATEGORY.search(joined)) and not _NON_RUNNING_CATEGORY.search(joined)


def _parse_item(item: dict) -> dict | None:
    """Network-free parse of one listing item → metadata dict, or None to skip."""
    titulo = normalize_titulo(item.get("name") or "")
    if not titulo or len(titulo) < 3:
        return None

    data = _local_date(item.get("eventDate") or "")
    if not data or data < today_iso():
        return None

    localizacao, cidade, estado = _parse_location(item.get("location") or "")
    if not estado:
        return None

    link = item.get("link") or ""
    keycode = ""
    if urlparse(link).hostname in ("mi.minhasinscricoes.com.br", "minhasinscricoes.com.br",
                                    "www.minhasinscricoes.com.br"):
        keycode = (parse_qs(urlparse(link).query).get("keycode") or [""])[0].lower()

    return {
        "titulo": titulo, "data": data, "localizacao": localizacao,
        "cidade": cidade, "estado": estado, "keycode": keycode,
        "redirect_url": link, "imagem_url": _banner_url(item),
    }


def _local_date(raw: str) -> str | None:
    """'2026-12-06T03:00:00Z' (UTC midnight of the local day) → '2026-12-06'."""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.date().isoformat()
    return dt.astimezone(_BRT).date().isoformat()


def _parse_location(raw: str) -> tuple[str, str, str]:
    """'City - UF' → (localizacao, cidade, estado)."""
    raw = re.sub(r"\s+", " ", raw).strip()
    cidade, estado = raw, ""
    m = re.match(r"^(.*?)\s*[-–,/]\s*([A-Z]{2})$", raw)
    if m:
        cidade, estado = m.group(1).strip(), m.group(2)
    if not estado and raw:
        _pais_geo, _estado_geo = _geo.resolve(raw, cidade, "BR")
        estado = _estado_geo or ""
    localizacao = f"{cidade}, {estado}" if estado else cidade
    return localizacao, cidade, estado


def _banner_url(item: dict) -> str | None:
    variants = [b for b in (item.get("banner") or []) if isinstance(b, dict) and b.get("url")]
    if not variants:
        return None
    return max(variants, key=lambda b: b.get("width") or 0)["url"]


def _build_corrida(meta: dict) -> Corrida | None:
    """Fetch the event detail page and assemble a Corrida (runs in a worker)."""
    link_evento, distancias, horario = _fetch_event_page(meta["redirect_url"])
    if not distancias:
        return None
    # Horário no longer mandatory (policy 2026-07-11): keep the event without it.
    if not link_evento:
        link_evento = meta["redirect_url"]

    now = now_iso()
    fonte = FonteInfo(
        nome=SOURCE_NAME,
        link_evento=link_evento,
        links_inscricao=[link_evento],
        tipo="inscricao",
    )
    return Corrida(
        id=f"mi_{meta['keycode']}",
        titulo=meta["titulo"],
        data_evento=meta["data"],
        horario=horario,
        localizacao=meta["localizacao"],
        cidade=meta["cidade"],
        estado=meta["estado"],
        pais="BR",
        distancias=distancias,
        imagem_url=meta["imagem_url"],
        inscricoes_abertas=None,
        periodo_inscricao=None,
        fontes=[fonte],
        miss_count=0,
        first_seen_at=now,
        updated_at=now,
    )


def _fetch_event_page(url: str) -> tuple[str, list[Distancia], str | None]:
    """Fetch the event page; return (canonical_url, distancias, horario)."""
    try:
        resp = get(url, source=SOURCE_NAME)
        resp.raise_for_status()
    except Exception as e:
        print(f"[{SOURCE_NAME}] erro ao buscar evento {url}: {e}")
        return "", [], None

    soup = BeautifulSoup(resp.text, "lxml")

    canonical = ""
    og = soup.find("meta", property="og:url")
    if og and og.get("content"):
        canonical = og["content"]

    # Distances and start time from the full page text
    text = soup.get_text(" ", strip=True)
    distancias = _extract_distances(text)
    horario = normalize_time(text)
    return canonical, distancias, horario


def _extract_distances(text: str) -> list[Distancia]:
    text = _INTERVAL.sub(" ", text)
    return [Distancia(km=km, data=None, horario=None) for km in extract_distances_from_text(text, min_km=1.0, max_km=250.0)]
