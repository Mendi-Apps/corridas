"""Scraper for ticketsports.com.br — JSON API"""
from __future__ import annotations
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO

import httpx
from bs4 import BeautifulSoup

from ..http_client import HEADERS, get, get_direct
from ..models import Corrida, Distancia, FonteInfo
from ..utils import (
    normalize_titulo, slugify, infer_estado, now_iso, today_iso,
    extract_distances_from_text, is_cancelled,
)
from .. import geo as _geo

BASE = "https://www.ticketsports.com.br"
API_URL = "https://www.ticketsports.app/api/events/list"
DETAIL_URL = "https://www.ticketsports.app/api/events/detail"
SOURCE_NAME = "Ticket Sports"

INSCRICAO_BASE = "https://site.ticketsports.com.br/Inscricao/"
# Distances read from the registration options (authoritative) are marked with
# this value in Corrida.distancias_fonte; the merger then lets them win.
FONTE_INSCRICAO = "ticket_sports_inscricao"

_BATCH = 2000
_DETAIL_WORKERS = 8

# Keywords that indicate award/ceremony context — not a race start time
_AWARD_KW = re.compile(
    r"premia[çc]|cerim[oô]n|trof[eé]u|award|entrega\s+de\s+kits?",
    re.IGNORECASE,
)

# Keywords that indicate non-running events (triathlon, swimming, cycling, etc.)
_NON_RUNNING_KW = [
    "triathlon", "triathon", "ironman", "duathlon",
    "aquabike", "aqua bike", "aquathlon",
    "natação", "natacao", "águas abertas", "aguas abertas", "swimrun",
    "federação de triathlon", "federacao de triathlon",
    "granfondo", "gran fondo", "gran-fondo",
    "l'étape", "l etape", "letape",  # Tour de France cycling sportives
    " gf ",  # Gran Fondo abbreviation (e.g. "6ª GF João Pessoa")
    "ciclismo", "ciclístic", "ciclistic", "pedalada", "pedalando", "bike tour",
    "bike and run", "bike & run",
    "travessia",  # open-water swim crossings (Travessia Poliana Okimoto etc.)
    "wakeboard", "hyrox",
]

_TRI_DIGIT_RE = re.compile(r'\btri\d', re.IGNORECASE)
_CYCLING_RE = re.compile(r'\bxco\b|\bxcm\b|\bmtb\b|\bmountain\s+bike\b', re.IGNORECASE)

_KIDS_RE = re.compile(
    r'\bmaratona\s+kids?\b|\bmaratoninha\s+kids?\b|\bpezinho\s+veloz\b',
    re.IGNORECASE,
)

# Addresses / title keywords that indicate a virtual/online event with no fixed location
_VIRTUAL_ADDR_KW = {
    "de onde você estiver", "de onde voce estiver",
    "não informado", "nao informado",
    "virtual", "online",
}
_VIRTUAL_TITLE_RE = re.compile(r"\bvirtual\b", re.IGNORECASE)

# City/country fragments that conclusively identify an international event
_INTL_CITY_KW = {
    "buenos aires", "assunção", "assuncao", "montevideo", "montevidéu",
    "punta del este", "santiago", "lima", "bogotá", "bogota",
    "paris", "london", "londres", "berlin", "berlim", "amsterdam",
    "amsterdam", "rotterdam", "madrid", "barcelona", "rome", "roma",
    "veneza", "venice", "venezia", "florença", "florence",
    "colonia agip", "nove colli",
    "porto", "lisboa", "lisbon",          # Portugal — not Porto Alegre (has ", RS")
    "new york", "boston", "chicago", "tokyo", "tóquio", "sydney",
    "patagonia argentina", "patagônia argentina",
    "durazno",
}

# Maps city keyword → (country name PT, ISO2)
_CITY_TO_COUNTRY: list[tuple[str, str, str]] = [
    ("buenos aires", "Argentina", "AR"), ("patagonia argentina", "Argentina", "AR"),
    ("patagônia argentina", "Argentina", "AR"),
    ("assunção", "Paraguai", "PY"), ("assuncao", "Paraguai", "PY"),
    ("montevideo", "Uruguai", "UY"), ("montevidéu", "Uruguai", "UY"),
    ("punta del este", "Uruguai", "UY"), ("durazno", "Uruguai", "UY"),
    ("santiago", "Chile", "CL"),
    ("lima", "Peru", "PE"),
    ("bogotá", "Colômbia", "CO"), ("bogota", "Colômbia", "CO"),
    ("paris", "França", "FR"),
    ("london", "Reino Unido", "GB"), ("londres", "Reino Unido", "GB"),
    ("berlin", "Alemanha", "DE"), ("berlim", "Alemanha", "DE"),
    ("amsterdam", "Holanda", "NL"), ("rotterdam", "Holanda", "NL"),
    ("madrid", "Espanha", "ES"), ("barcelona", "Espanha", "ES"),
    ("veneza", "Itália", "IT"), ("venice", "Itália", "IT"), ("venezia", "Itália", "IT"),
    ("florença", "Itália", "IT"), ("florence", "Itália", "IT"),
    ("rome", "Itália", "IT"), ("roma", "Itália", "IT"),
    ("colonia agip", "Itália", "IT"), ("nove colli", "Itália", "IT"),
    ("porto", "Portugal", "PT"), ("lisboa", "Portugal", "PT"), ("lisbon", "Portugal", "PT"),
    ("new york", "EUA", "US"), ("boston", "EUA", "US"), ("chicago", "EUA", "US"),
    ("tokyo", "Japão", "JP"), ("tóquio", "Japão", "JP"),
    ("sydney", "Austrália", "AU"),
]


def scrape() -> list[Corrida]:
    today = today_iso()
    try:
        resp = get(API_URL, params={"quantity": _BATCH, "atlheteId": 0, "term": ""})
        resp.raise_for_status()
        events: list[dict] = json.loads(resp.content.decode("utf-8"))
    except Exception as e:
        print(f"[{SOURCE_NAME}] erro ao buscar API: {e}")
        return []

    corridas: list[Corrida] = []
    for ev in events:
        try:
            corrida = _parse_event(ev, today)
            if corrida:
                corridas.append(corrida)
        except Exception as e:
            print(f"[{SOURCE_NAME}] erro ao parsear '{ev.get('title')}': {e}")

    # Always fetch detail for every event — detail description is authoritative
    _enrich_all_distances(corridas)

    # Horário não é mais obrigatório (política 2026-07-11): eventos sem horário
    # publicado são mantidos. Guarda original preservada para reativação:
    # no_horario = [c for c in corridas if c.horario is None]
    # for c in no_horario:
    #     print(f"[{SOURCE_NAME}] pulando '{c.titulo}' (sem horário publicado)")
    # corridas = [c for c in corridas if c.horario is not None]

    no_distancias = [c for c in corridas if not c.distancias]
    for c in no_distancias:
        print(f"[{SOURCE_NAME}] pulando '{c.titulo}' (sem distâncias)")
    corridas = [c for c in corridas if c.distancias]

    print(f"[{SOURCE_NAME}] {len(corridas)} corridas encontradas")
    return corridas


_DAY_RE = re.compile(
    r"(?:^|\n)\s*dia\s+(\d{1,2})\s+de\s+([a-záéíóúãõâêô]+)\s+de\s+(\d{4})",
    re.IGNORECASE,
)

_PT_MONTHS = {
    "janeiro": "01", "fevereiro": "02", "março": "03", "marco": "03",
    "abril": "04", "maio": "05", "junho": "06", "julho": "07",
    "agosto": "08", "setembro": "09", "outubro": "10",
    "novembro": "11", "dezembro": "12",
}


def _extract_schedule(text: str) -> dict[float, tuple[str | None, str | None]]:
    day_hits = list(_DAY_RE.finditer(text))
    if not day_hits:
        return {}

    schedule: dict[float, tuple[str | None, str | None]] = {}

    for i, m in enumerate(day_hits):
        mo = _PT_MONTHS.get(m.group(2).lower())
        if not mo:
            continue
        date = f"{m.group(3)}-{mo}-{m.group(1).zfill(2)}"
        end = day_hits[i + 1].start() if i + 1 < len(day_hits) else len(text)
        day_block = text[m.end():end]

        sub_blocks = re.split(r"(?i)atletas inscritos", day_block)

        if len(sub_blocks) == 1:
            sub_blocks = [day_block]

        for sub in sub_blocks:
            if not sub.strip():
                continue

            sub_lower = sub.lower()
            raw = re.findall(r"\b(\d+(?:[.,]\d+)?)\s*k(?:m)?\b", sub, re.IGNORECASE)
            kms: list[float] = [float(n.replace(",", ".")) for n in raw]
            kms = [k for k in kms if 3 <= k <= 200]
            kms = _canonicalize(kms)

            if "meia maratona" in sub_lower or "half marathon" in sub_lower:
                if 21.097 not in kms:
                    kms.append(21.097)
            if re.search(r"(?<!meia )\bmaratona\b", sub_lower) and 42.195 not in kms:
                kms.append(42.195)

            if not kms:
                continue

            times = [
                f"{int(h):02d}:{mn}"
                for h, mn in re.findall(r"(\d{1,2})h(\d{2})", sub, re.IGNORECASE)
                if 4 <= int(h) <= 22
            ]
            earliest = min(times) if times else None

            for km in kms:
                if km not in schedule:
                    schedule[km] = (date, earliest)

    return schedule


def _fetch_detail_distances(corrida: Corrida) -> None:
    event_id = corrida.id.removeprefix("ts_")
    try:
        resp = get(DETAIL_URL, params={"eventId": event_id})
        resp.raise_for_status()
        detail = resp.json()
    except Exception as e:
        print(f"[{SOURCE_NAME}] detalhe '{corrida.titulo}' falhou: {e}")
        return

    # The detail API also carries the cancellation status (sticky — a listing
    # that momentarily omits it must not un-cancel the event).
    if is_cancelled(detail.get("status")):
        corrida.cancelado = True

    texts_nl: list[str] = []
    texts_sp: list[str] = []
    for item in detail.get("eventContents") or []:
        for key in ("description", "content", "text", "value"):
            val = item.get(key)
            if isinstance(val, str) and val:
                if "<" in val:
                    texts_nl.append(BeautifulSoup(val, "lxml").get_text("\n"))
                    texts_sp.append(BeautifulSoup(val, "lxml").get_text(" "))
                else:
                    texts_nl.append(val)
                    texts_sp.append(val)
    for key in ("description", "details", "eventDescription"):
        val = detail.get(key)
        if isinstance(val, str) and val:
            texts_nl.append(val)
            texts_sp.append(val)

    schedule = _extract_schedule("\n".join(texts_nl))
    if schedule:
        corrida.distancias = [
            Distancia(km=km, data=date, horario=horario)
            for km, (date, horario) in sorted(schedule.items())
        ]
    else:
        dists = _extract_distances_from_text(" ".join(texts_sp))
        if dists:
            section_times = _extract_times_from_sections(texts_nl)
            for d in dists:
                km_key = next((k for k in section_times if abs(k - d.km) < 0.5), None)
                if km_key is not None:
                    d.horario = section_times[km_key]
            corrida.distancias = dists

    if not corrida.distancias:
        _fetch_regulation_distances(corrida, detail)

    _apply_inscricao_distances(corrida, event_id)

    per_dist_times = [d.horario for d in corrida.distancias if d.horario]
    if per_dist_times:
        corrida.horario = min(per_dist_times)
    elif corrida.horario is None:
        real_date = detail.get("realDate") or ""
        m = re.search(r"\d{4}-\d{2}-\d{2}\s+(\d{1,2}):(\d{2})", real_date)
        if m:
            corrida.horario = f"{int(m.group(1)):02d}:{m.group(2)}"


_PDF_MAX_BYTES = 15 * 1024 * 1024
_PDF_MAX_PAGES = 20


def _pdf_to_text(blob: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(blob))
    pages: list[str] = []
    for page in reader.pages[:_PDF_MAX_PAGES]:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pass
    return "\n".join(pages)


def _fetch_regulation_distances(corrida: Corrida, detail: dict) -> None:
    """Fallback: extract distances from the regulation PDF when the event
    description carries none (e.g. Hoka Speed Run lists distances only in the
    regulation). PDFs live on Azure blob storage — get_direct skips the proxy
    chain since there's no WAF in front of them."""
    url = detail.get("regulationDocument") or ""
    if not url.lower().split("?")[0].endswith(".pdf"):
        return
    try:
        resp = get_direct(url, timeout=30)
        resp.raise_for_status()
        if len(resp.content) > _PDF_MAX_BYTES:
            return
        text = _pdf_to_text(resp.content)
    except Exception as e:
        print(f"[{SOURCE_NAME}] regulamento '{corrida.titulo}' falhou: {e}")
        return

    schedule = _extract_schedule(text)
    if schedule:
        corrida.distancias = [
            Distancia(km=km, data=date, horario=horario)
            for km, (date, horario) in sorted(schedule.items())
        ]
    else:
        corrida.distancias = _extract_distances_from_text(text)
    if corrida.distancias:
        print(f"[{SOURCE_NAME}] distâncias de '{corrida.titulo}' obtidas do regulamento")


def _enrich_all_distances(corridas: list[Corrida]) -> None:
    with ThreadPoolExecutor(max_workers=_DETAIL_WORKERS) as ex:
        futures = {ex.submit(_fetch_detail_distances, c): c for c in corridas}
        for fut in as_completed(futures):
            pass  # errors already logged inside


def _is_running(titulo_lower: str) -> bool:
    if any(kw in titulo_lower for kw in _NON_RUNNING_KW):
        return False
    if _TRI_DIGIT_RE.search(titulo_lower):
        return False
    if _CYCLING_RE.search(titulo_lower):
        return False
    return True


def _parse_event(ev: dict, today: str) -> Corrida | None:
    titulo_raw = ev.get("title") or ""
    titulo = normalize_titulo(titulo_raw)
    if not titulo or len(titulo) < 3:
        return None

    titulo_lower = titulo.lower()
    addr = ev.get("address") or ""

    if not _is_running(titulo_lower):
        return None

    if _KIDS_RE.search(titulo):
        return None

    if _VIRTUAL_TITLE_RE.search(titulo) or addr.lower().strip() in _VIRTUAL_ADDR_KW:
        return None

    cidade, estado = _split_address(addr)
    pais_iso2 = "BR"
    if not estado:
        combined = (addr + " " + titulo).lower()
        if any(kw in combined for kw in _INTL_CITY_KW):
            addr_lower = (addr or "").lower()
            # Match keyword against combined string (addr + titulo) to catch
            # events where the address is empty but the title encodes the location
            combined_lower = combined
            for kw, country, iso2 in _CITY_TO_COUNTRY:
                if kw in addr_lower or (not addr_lower.strip() and kw in combined_lower):
                    if "," not in addr:
                        addr = f"{kw}, {country}" if not addr_lower.strip() else f"{addr}, {country}"
                    cidade = cidade or kw.title()
                    pais_iso2 = iso2
                    break
            _r_pais, _r_estado = _geo.resolve(addr_lower or combined_lower, "", pais_iso2)
            estado = _r_estado if _r_pais == pais_iso2 else ""
        else:
            _pais_geo, _estado_geo = _geo.resolve(addr, "", "BR")
            if _pais_geo and _pais_geo != "BR":
                pais_iso2 = _pais_geo
            # estado from the structured address only (+ geo fallback) — never the title.
            estado = infer_estado(addr) or _estado_geo or ""

    data_evento = _parse_date(ev.get("date") or "")
    if not data_evento or data_evento < today:
        return None

    status_raw = (ev.get("status") or "").lower()
    # The listing API keeps cancelled editions with status "Cancelado" (also
    # exposed via the detail API and the event page's schema.org eventStatus).
    cancelado = is_cancelled(ev.get("status"))
    if cancelado or ev.get("isSoldOut"):
        inscricoes_abertas: bool | None = False
    elif any(kw in status_raw for kw in ("encerrado", "esgotado", "fechado", "sold")):
        inscricoes_abertas = False
    elif "aberto" in status_raw:
        inscricoes_abertas = True
    else:
        inscricoes_abertas = None

    link = ev.get("uri") or BASE
    if link.startswith("//"):
        link = "https:" + link

    now = now_iso()
    fonte = FonteInfo(
        nome=SOURCE_NAME,
        link_evento=link,
        links_inscricao=[link],
        tipo="inscricao",
    )

    return Corrida(
        id=f"ts_{ev['eventId']}",
        titulo=titulo,
        data_evento=data_evento,
        horario=None,
        localizacao=addr or cidade,
        cidade=cidade,
        estado=estado,
        pais=pais_iso2,
        distancias=[],  # filled from the authoritative detail description in _enrich_all_distances; never the title
        imagem_url=ev.get("logoImageSource") or None,
        inscricoes_abertas=inscricoes_abertas,
        periodo_inscricao=None,
        fontes=[fonte],
        miss_count=0,
        first_seen_at=now,
        updated_at=now,
        cancelado=cancelado,
    )


def _split_address(addr: str) -> tuple[str, str]:
    parts = addr.rsplit(",", 1)
    if len(parts) == 2:
        state = parts[1].strip()
        if len(state) == 2 and state.isupper():
            return parts[0].strip(), state
    return addr.strip(), ""


def _parse_date(raw: str) -> str | None:
    if not raw:
        return None
    matches = re.findall(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if matches:
        dates = [f"{y}-{m.zfill(2)}-{d.zfill(2)}" for d, m, y in matches]
        return sorted(dates)[0]
    _MONTHS = {
        "janeiro": "01", "fevereiro": "02", "março": "03", "marco": "03",
        "abril": "04", "maio": "05", "junho": "06", "julho": "07",
        "agosto": "08", "setembro": "09", "outubro": "10",
        "novembro": "11", "dezembro": "12",
    }
    m = re.search(r"(\d{1,2})\s+de\s+([a-záéíóúãõâêô]+)\s+de\s+(\d{4})", raw, re.IGNORECASE)
    if m:
        mo = _MONTHS.get(m.group(2).lower())
        if mo:
            return f"{m.group(3)}-{mo}-{m.group(1).zfill(2)}"
    return None


_INTERVAL_RE = re.compile(
    r"a cada \d+(?:[.,]\d+)?\s*k(?:m)?\b"
    r"|cada \d+(?:[.,]\d+)?\s*k(?:m)?\b"
    r"|\d+(?:[.,]\d+)?\s*k(?:m)?\s*(?:de hidrat|de água|de abastec)",
    re.IGNORECASE,
)

_CANONICAL = [(42.195, 41.5, 43.0), (21.097, 20.5, 21.5)]

_DIST_TIME_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*k(?:m)?\b\s*[:\-–]?\s*(\d{1,2})[h:](\d{2})",
    re.IGNORECASE,
)

_SECTION_TIME_RE = re.compile(r"^\s*(\d{1,2})h(\d{2})\b")


def _canonicalize(kms: list[float]) -> list[float]:
    out: list[float] = []
    seen: set[float] = set()
    for km in kms:
        for canon, lo, hi in _CANONICAL:
            if lo <= km <= hi:
                km = canon
                break
        if km not in seen:
            seen.add(km)
            out.append(km)
    return out


def _extract_times_from_sections(texts: list[str]) -> dict[float, str]:
    result: dict[float, str] = {}
    lines = [ln.strip() for text in texts for ln in text.split("\n") if ln.strip()]
    for i, line in enumerate(lines):
        if not line.endswith(":"):
            continue
        if _AWARD_KW.search(line):
            continue
        kms: list[float] = []
        for m in re.finditer(r"(?<![.,])\b(\d+(?:[.,]\d+)?)\s*km\b", line, re.IGNORECASE):
            try:
                km = float(m.group(1).replace(",", "."))
                for canon, lo, hi in _CANONICAL:
                    if lo <= km <= hi:
                        km = canon
                        break
                if 3 <= km <= 200:
                    kms.append(km)
            except ValueError:
                pass
        if not kms:
            continue
        for j in range(i + 1, min(i + 5, len(lines))):
            tm = _SECTION_TIME_RE.match(lines[j])
            if tm:
                h, mn = int(tm.group(1)), tm.group(2)
                if 4 <= h <= 22:
                    horario = f"{h:02d}:{mn}"
                    for km in kms:
                        if km not in result:
                            result[km] = horario
                break
    return result


def _extract_distances_from_text(text: str) -> list[Distancia]:
    time_map: dict[float, str] = {}
    for m in _DIST_TIME_RE.finditer(text):
        ctx = text[max(0, m.start() - 80): m.end() + 20]
        if _AWARD_KW.search(ctx):
            continue
        km = float(m.group(1).replace(",", "."))
        h = int(m.group(2))
        mi = m.group(3)
        if 5 <= h <= 22:
            time_map[km] = f"{h:02d}:{mi}"

    clean = _INTERVAL_RE.sub(" ", text)
    # Shared-suffix-aware numeric extraction ("5 e 10 km" → [5, 10]); named
    # distances are handled by the keyword fallback below (allow_named=False).
    kms = extract_distances_from_text(clean, min_km=3.0, allow_named=False)

    result = []
    for k in sorted(kms):
        horario = time_map.get(k)
        if not horario:
            for tk, tv in time_map.items():
                if abs(tk - k) <= 0.5:
                    horario = tv
                    break
        result.append(Distancia(km=k, data=None, horario=horario))

    # Keyword fallback: catch "meia maratona" / "maratona" when no km token appears
    if not result:
        tl = text.lower()
        if re.search(r"\bmeia\s+maratona\b|half[\s\-]marathon", tl):
            result.append(Distancia(km=21.097, data=None, horario=None))
        if re.search(r"(?<!meia )\bmaratona\b(?!\s+kids?)|(?<!half.)\bmarathon\b(?!\s+kids?)", tl):
            if not any(d.km == 42.195 for d in result):
                result.append(Distancia(km=42.195, data=None, horario=None))

    return result


# ---------------------------------------------------------------------------
# Registration options — the authoritative distance list
# ---------------------------------------------------------------------------
#
# The event description is free text written for marketing: it also mentions
# hydration points ("a cada 2 km"), walks, kids races, past editions and route
# notes, so a regex over it adds phantom distances (2026-12 measurement: ~28% of
# Ticket Sports events showed a wrong set on the site). The registration page
# (site.ticketsports.com.br/Inscricao/categoria.aspx) lists what is actually
# sold: categories (kits/lots, e.g. "KIT VIP", "CORRIDA - 10KM") and, inside
# each, the options an athlete picks ("Corrida 10km", "Caminhada 3km").
# CategoriaController.ashx returns both as HTML fragments in JSON — read-only,
# no login. The detail API's own ``modalities`` field is always null.

_INSCRICAO_TIMEOUT = 20


def _fetch_inscricao_opcoes(event_id: str) -> list[tuple[str, list[str] | None]] | None:
    """[(category name, [option label, ...]), ...] from the registration page,
    or None when it can't be read (closed, unavailable, network error). A
    category whose options couldn't be read has None instead of a list."""
    ctrl = INSCRICAO_BASE + "Controller/CategoriaController.ashx"
    try:
        with httpx.Client(headers=HEADERS, timeout=_INSCRICAO_TIMEOUT, follow_redirects=True) as cl:
            # Opens the ASP.NET session the category controller expects.
            cl.get(INSCRICAO_BASE + "categoria.aspx", params={"__idEvento": event_id, "lang": "pt-BR"})
            r = cl.get(ctrl, params={"eventoId": event_id, "tagO": "", "action": "categoria", "lang": "pt-BR"})
            j = r.json()
            if j.get("erro") or not isinstance(j.get("body"), str):
                return None
            cats = BeautifulSoup(j["body"], "lxml").select(".bloco-menor[data-id]")
            if not cats:
                return None
            out: list[tuple[str, list[str]]] = []
            for b in cats:
                nome_el = b.select_one(".titulo-categoria-menor")
                nome = (nome_el or b).get_text(" ", strip=True)
                p = cl.post(ctrl, data={"__idMOD": b["data-id"], "__idEV": event_id})
                pj = p.json()
                if pj.get("erro") or not isinstance(pj.get("body"), str):
                    out.append((nome, None))
                    continue
                out.append((nome, _parse_opcoes_html(pj["body"])))
            return out
    except Exception as e:
        print(f"[{SOURCE_NAME}] inscrição {event_id} indisponível: {e}")
        return None


def _parse_opcoes_html(body: str) -> list[str]:
    """Option labels from a category's options fragment: the ``.t-categoria``
    text without its price (``<b>R$ …</b>``)."""
    labels: list[str] = []
    for t in BeautifulSoup(body, "lxml").select(".t-categoria"):
        for b in t.find_all("b"):
            b.decompose()
        txt = t.get_text(" ", strip=True)
        if txt:
            labels.append(txt)
    return labels


def _apply_inscricao_distances(corrida: Corrida, event_id: str) -> None:
    """Replace text-derived distances with the registration options when the
    options name every running distance; see _choose_distances."""
    cats = _fetch_inscricao_opcoes(event_id)
    if cats is None:
        return
    lidas = [(nome, ops) for nome, ops in cats if ops is not None]
    kms, rep = _distancias_das_opcoes(lidas)
    # An unreadable category may sell a distance we didn't see: not complete.
    rep["sem_distancia"] += len(cats) - len(lidas)
    corrida.distancias, corrida.distancias_fonte = _choose_distances(corrida.distancias, kms, rep)


def _choose_distances(
    texto: list[Distancia], kms: list[float | str], rep: dict
) -> tuple[list[Distancia], str | None]:
    """Combine text-derived distances with the registration options.

    - Options give distances and every running option has one: they are the
      distances (authoritative). Times/dates found in the text are kept for the
      matching distance.
    - Options give some distances but some running options carry none ("TRAIL
      RUN SHORT", "Atleta Local"): the options are a lower bound, so the text
      distances are added, except those the options sell as walks — not
      authoritative.
    - Options exist but none is a running distance (only walks, kids races or
      other sports) and none lacks a distance: the event sells no race; return
      no distances (the scraper then skips it).
    - Otherwise the text distances stand, not authoritative.
    """
    def _same(a, b) -> bool:
        if isinstance(a, str) or isinstance(b, str):
            return a == b
        return abs(a - b) < 0.3

    if kms and not rep["sem_distancia"]:
        out = []
        for k in kms:
            t = next((d for d in texto if _same(d.km, k)), None)
            out.append(Distancia(km=k, data=t.data if t else None, horario=t.horario if t else None))
        return out, FONTE_INSCRICAO
    if kms:
        out = [Distancia(km=k, data=None, horario=None) for k in kms]
        for d in texto:
            match = next((o for o in out if _same(o.km, d.km)), None)
            if match:
                match.data, match.horario = d.data, d.horario
            elif not any(_same(w, d.km) for w in rep["caminhada"]):
                out.append(d)
        out.sort(key=lambda d: (isinstance(d.km, str), d.km if not isinstance(d.km, str) else 0))
        return out, None
    if rep["opcoes"] and not rep["sem_distancia"]:
        return [], None
    return texto, None


# Parsing of registration option labels ("Corrida 10km", "Caminhada 3km - Kit").
_OPT_KM_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[.,]\d{1,3})?)\s*(?:km|k|quil[ôo]metros?)(?![a-z])",
    re.IGNORECASE,
)
_OPT_MILES_RE = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d)?)\s*(?:mi|milhas?|miles?)\b", re.IGNORECASE)
_OPT_HALF_RE = re.compile(r"meia[\s-]?maratona|half[\s-]?marathon|medi[oa][\s-]?marat[oó]n", re.IGNORECASE)
_OPT_FULL_RE = re.compile(r"(?<!meia )(?<!meia-)\b(?:maratona|marathon|marat[oó]n)\b", re.IGNORECASE)
# Not a running distance: walks, kids races, non-running add-ons.
_OPT_WALK_RE = re.compile(r"\bcaminhada\b|\bwalk(?:ing)?\b|\bcaminata\b|\bpasseio\b", re.IGNORECASE)
_OPT_KIDS_RE = re.compile(
    r"\bkids?\b|\binfantil\b|\bcrian[çc]as?\b|\bmirim\b|\bmotoca\b|\bbaby\b|\bteen\b"
    r"|\bsub[\s-]?\d{1,2}\b|\bde\s+\d{1,2}\s+a\s+\d{1,2}\s+anos\b",
    re.IGNORECASE,
)
_OPT_NON_RUN_RE = re.compile(
    r"\bbike\b|\bciclismo\b|\bpedal\b|\bpatins\b|\bpatina[çc][aã]o\b|\bskate|\bnata[çc][aã]o\b|\bswim"
    r"|\bswim\b|\bremo\b|\bcanoa\b|\bsup\b|\bvirtual\b",
    re.IGNORECASE,
)
_OPT_RUN_RE = re.compile(r"\bcorrida\b|\brun\b|\bcorre\b|\btrail\b|\bcarrera\b", re.IGNORECASE)
_OPT_MIXED_RE = re.compile(
    r"corrida\s*(?:e|ou|/|&|\+)\s*caminhada|caminhada\s*(?:e|ou|/|&|\+)\s*corrida", re.IGNORECASE
)
# Team entries of the same race ("DUPLA MISTA", "QUARTETO FEMININO"): with no
# distance of their own they add no distance, rather than an unknown one.
_OPT_TEAM_RE = re.compile(r"\bdupla\b|\btrio\b|\bquarteto\b|\brevezamento\b|\brelay\b", re.IGNORECASE)
# Labels that name a kit, a price tier or an athlete group, not a race
# ("KIT VIP (CAMISETA, ...)", "Público Geral", "PCD", "Idoso"). Without a
# distance anywhere they are another way to buy one of the event's races.
_OPT_PERFIL_RE = re.compile(
    r"\bkit\b|\bpcd\b|\bidos[oa]s?\b|\b60\s*\+|p[úu]blico|\bgeral\b|\blote\b|\belite\b"
    r"|pelot[ãa]o|acompanhante|\bvip\b|\bcamis",
    re.IGNORECASE,
)
_CANON = [(42.195, 41.5, 43.0), (21.097, 20.5, 21.5)]


def _opt_canon(km: float) -> float:
    for c, lo, hi in _CANON:
        if lo <= km <= hi:
            return c
    return km


def _opt_kms(text: str) -> list[float | str]:
    out: list[float | str] = []
    for m in _OPT_KM_RE.finditer(text):
        try:
            km = _opt_canon(float(m.group(1).replace(",", ".")))
        except ValueError:
            continue
        if 0.5 <= km <= 250:
            out.append(km)
    for m in _OPT_MILES_RE.finditer(text):
        out.append(f"{m.group(1).replace(',', '.')} mi")
    if not out:
        if _OPT_HALF_RE.search(text):
            out.append(21.097)
        elif _OPT_FULL_RE.search(text):
            out.append(42.195)
    return out


def _distancias_das_opcoes(categorias: list[tuple[str, list[str]]]) -> tuple[list[float | str], dict]:
    """Running distances sold on the registration page.

    ``categorias`` is ``[(category_name, [option_label, ...]), ...]``. An option's
    distance comes from its own label; when the label carries none, the
    category name supplies it ("CORRIDA - 10KM" / "KIT COMPLETO"). Walks, kids
    races and non-running options are excluded. Returns the sorted distances and
    a small report: options seen, options without any distance, walks excluded.
    """
    kms: list[float | str] = []
    rep = {"opcoes": 0, "sem_distancia": 0, "perfil": 0, "caminhada": [], "kids": 0, "outra_modalidade": 0}
    for cat, opcoes in categorias:
        for op in opcoes:
            rep["opcoes"] += 1
            own = _opt_kms(op)
            found = own or _opt_kms(cat)
            both = f"{cat} {op}"
            if _OPT_KIDS_RE.search(both):
                rep["kids"] += 1
                continue
            # A walk: the option says so, or its category does and the option
            # doesn't name a run ("CAMINHADA 2 KM" / "2 km - Kit Premium").
            # "5K CORRIDA OU CAMINHADA" sells the run too: not a walk-only option.
            mixed = _OPT_MIXED_RE.search(op) or _OPT_MIXED_RE.search(cat)
            if not mixed and (
                (_OPT_WALK_RE.search(op) and not _OPT_RUN_RE.search(op))
                or (not _OPT_WALK_RE.search(op) and _OPT_WALK_RE.search(cat)
                    and not _OPT_RUN_RE.search(op) and not _OPT_RUN_RE.search(cat))
            ):
                rep["caminhada"].extend(found)
                continue
            if _OPT_NON_RUN_RE.search(op) or (_OPT_NON_RUN_RE.search(cat) and not _OPT_RUN_RE.search(op)):
                rep["outra_modalidade"] += 1
                continue
            if not found:
                # ...unless the category names a race of its own ("TRAIL RUN
                # SHORT" / "Kit Premium"): that race's distance is unknown.
                if _OPT_TEAM_RE.search(op) or (_OPT_PERFIL_RE.search(op) and not _OPT_RUN_RE.search(cat)):
                    rep["perfil"] += 1
                else:
                    rep["sem_distancia"] += 1
                continue
            kms.extend(found)
    uniq: dict[object, float | str] = {}
    for k in kms:
        key = k if isinstance(k, str) else round(k, 3)
        uniq.setdefault(key, k)
    nums = sorted(v for v in uniq.values() if not isinstance(v, str))
    # Team entries and kit/athlete-group labels only count as another way to
    # buy a race the event sells; with no distance anywhere they are unknowns.
    if not uniq:
        rep["sem_distancia"] += rep["perfil"]
    return nums + sorted(v for v in uniq.values() if isinstance(v, str)), rep
