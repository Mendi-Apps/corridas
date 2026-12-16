"""Scraper for TF Sports (tfsports.com.br) — TF's own running circuits.

The site's event catalog (www.tfsports.com.br/eventos) is served by the public
athlete BFF at api-prod.tfsports.com.br — the same anonymous endpoints the site
itself calls from the browser (no token, no cookies):

    GET /bff-athletes/v2/search?context=activities&page=N&itemsPerPage=50
        &subcategory=Corrida&subcategory=Running
        → {data: [{activityId, name, tfCategory, subcategory, isOnline,
                   address: {city, uf}, coverPhoto, startDate, startTime}],
           pagination: {page, totalPages, total}}

    GET /bff-athletes/activities/<activityId>?type=event
        → {name, address, place, startDate, startTime, timeline, map,
           description, photos, isCancelled, isFinished, isActive,
           subscriptionStartDate, subscriptionEndDate, hasVacancies, ...}

The search card has no distances, so every candidate's detail is fetched (in
parallel). Distances and per-distance start times come from the detail:

  * ``timeline`` — the event schedule, with lines such as "5h15 - Largada 15km"
    or "6h - Largada 21km e 10km" (distance + start time);
  * ``map.description`` — the course list, e.g. "Percursos 5km, 10km e 15km";
  * when neither carries a distance: the rest of the timeline, then the
    description prose. The title is never parsed for distances (CLAUDE.md).

The catalog mixes TF's own events with third-party races sold through the TF
app. This module keeps TF's own circuits: every ``tfCategory`` TF prefixes with
"TF " (TF Run Series, TF Experience, ...). The shared catalog helpers below
(``fetch_catalog`` / ``build_corrida``) are reused by ``tf_sports_app``.
"Treinão de Corrida" (group training sessions, not races) is a separate
subcategory and is never requested.
"""
from __future__ import annotations
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed

from ..http_client import get
from ..models import Corrida, Distancia, FonteInfo, PeriodoInscricao
from ..utils import extract_distances_from_text, normalize_titulo, now_iso, today_iso
from .. import geo as _geo

SOURCE_NAME = "TF Sports"

BASE = "https://www.tfsports.com.br"
API = "https://api-prod.tfsports.com.br/bff-athletes"
SEARCH_URL = f"{API}/v2/search"
DETAIL_URL = f"{API}/activities/{{id}}"
EVENT_URL = f"{BASE}/eventos/{{id}}/"

# Running subcategories of the catalog's "Modalidade" filter. This classifies
# which catalog entries count as running — not event data.
_RUNNING_SUBCATEGORIES = ("Corrida", "Running")
_PAGE_SIZE = 50  # page size only; every page is read until totalPages

_API_HEADERS = {
    "Accept": "application/json",
    "Origin": BASE,
    "Referer": f"{BASE}/",
}

# Non-race entries that can still sit under the "Corrida" subcategory.
# A walk is excluded only when the name doesn't also announce a run
# ("Corrida e Caminhada ..." is a race with a walk).
_NON_RUNNING_KW = re.compile(
    r"\btreino\b|\btreinão\b|\baulão\b|\bfuncional\b|\byoga\b"
    r"|\btriathlon\b|\bduathlon\b|\bciclismo\b|\bpedal\w*\b|\bbike\b"
    r"|\bnatação\b|\bswim\w*\b|\bbeach\s+tennis\b",
    re.IGNORECASE,
)
_WALK_RE = re.compile(r"\bcaminhada\b", re.IGNORECASE)
_RUN_RE = re.compile(r"\bcorrida\b|\brun\b|\brunning\b", re.IGNORECASE)

_BR_STATES = {
    "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA",
    "MG", "MS", "MT", "PA", "PB", "PE", "PI", "PR", "RJ", "RN",
    "RO", "RR", "RS", "SC", "SE", "SP", "TO",
}

# CEP first-5-digits → UF (Correios postal-code ranges). TF addresses have been
# seen with a trailing UF that contradicts the venue; a CEP in the venue address
# wins over it.
_CEP_RANGES: list[tuple[int, int, str]] = [
    (1000,  19999, "SP"), (20000, 28999, "RJ"), (29000, 29999, "ES"),
    (30000, 39999, "MG"), (40000, 48999, "BA"), (49000, 49999, "SE"),
    (50000, 56999, "PE"), (57000, 57999, "AL"), (58000, 58999, "PB"),
    (59000, 59999, "RN"), (60000, 63999, "CE"), (64000, 64999, "PI"),
    (65000, 65999, "MA"), (66000, 68899, "PA"), (68900, 68999, "AP"),
    (69000, 69299, "AM"), (69300, 69399, "RR"), (69400, 69899, "AM"),
    (69900, 69999, "AC"), (70000, 72799, "DF"), (72800, 72999, "GO"),
    (73000, 73699, "DF"), (73700, 76799, "GO"), (76800, 76999, "RO"),
    (77000, 77999, "TO"), (78000, 78899, "MT"), (78900, 78999, "RO"),
    (79000, 79999, "MS"), (80000, 87999, "PR"), (88000, 89999, "SC"),
    (90000, 99999, "RS"),
]

_INTERVAL = re.compile(
    r"a cada \d+(?:[.,]\d+)?\s*km?\b|cada \d+(?:[.,]\d+)?\s*km?\b"
    r"|\d+(?:[.,]\d+)?\s*km?\s*(?:de hidrat|de água|de abastec)",
    re.IGNORECASE,
)
_TIME_RE = re.compile(r"\b(\d{1,2})\s*(?:h|:)\s*(\d{2})?(?:\s*min)?\b", re.IGNORECASE)
_PARENS_RE = re.compile(r"\([^)]*\)")
_KIDS_RE = re.compile(r"\bkids?\b|\binfantil\b|\bcrian[çc]a", re.IGNORECASE)


def _state_from_cep(text: str) -> str | None:
    """Find a CEP in the text and return its UF (state)."""
    if not text:
        return None
    m = re.search(r"\b(\d{5})-?\d{3}\b", text)
    if not m:
        return None
    cep = int(m.group(1))
    for low, high, uf in _CEP_RANGES:
        if low <= cep <= high:
            return uf
    return None


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

def _search_page(page: int) -> dict:
    params = [
        ("context", "activities"),
        ("page", page),
        ("itemsPerPage", _PAGE_SIZE),
        *(("subcategory", s) for s in _RUNNING_SUBCATEGORIES),
    ]
    resp = get(SEARCH_URL, params=params, extra_headers=_API_HEADERS, source=SOURCE_NAME)
    resp.raise_for_status()
    return resp.json()


def _search_all(source_name: str) -> list[dict]:
    """Every running catalog item, across all pages (no page cap).

    Stops at ``pagination.totalPages``, or earlier when a page is empty or adds
    no new activity (guards against a paginator that clamps out-of-range pages).
    """
    items: list[dict] = []
    seen: set[str] = set()
    page = 1
    while True:
        payload = _search_page(page)
        data = payload.get("data") or []
        new = [it for it in data if it.get("activityId") and it["activityId"] not in seen]
        for it in new:
            seen.add(it["activityId"])
        items.extend(new)
        total_pages = (payload.get("pagination") or {}).get("totalPages") or 0
        if not new or page >= total_pages:
            break
        page += 1
    print(f"[{source_name}] catálogo: {len(items)} atividade(s) de corrida")
    return items


def _fetch_detail(activity_id: str) -> dict | None:
    resp = get(
        DETAIL_URL.format(id=activity_id), params={"type": "event"},
        extra_headers=_API_HEADERS, source=SOURCE_NAME,
    )
    resp.raise_for_status()
    detail = resp.json()
    return detail if isinstance(detail, dict) and detail.get("id") else None


def _is_running_name(name: str) -> bool:
    if _NON_RUNNING_KW.search(name):
        return False
    if _WALK_RE.search(name) and not _RUN_RE.search(name):
        return False
    return True


def fetch_catalog(
    keep: Callable[[dict], bool], source_name: str,
) -> list[tuple[dict, dict]]:
    """(search item, detail) for every upcoming running item ``keep`` accepts.

    ``keep`` receives the search item (tfCategory, subcategory, name, ...).
    Details are fetched in parallel; an item whose detail cannot be read is
    logged and skipped.
    """
    today = today_iso()
    candidates = []
    for it in _search_all(source_name):
        if it.get("type") not in (None, "event") or it.get("isOnline"):
            continue
        if it.get("subcategory") not in _RUNNING_SUBCATEGORIES:
            continue
        if (it.get("startDate") or "")[:10] < today:
            continue
        if not keep(it):
            continue
        if not _is_running_name(it.get("name") or ""):
            print(f"[{source_name}] filtrado (não é corrida): {it.get('name')!r}")
            continue
        candidates.append(it)
    print(f"[{source_name}] {len(candidates)} candidato(s); buscando detalhes...")

    out: list[tuple[dict, dict]] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = {ex.submit(_fetch_detail, it["activityId"]): it for it in candidates}
        for fut in as_completed(futures):
            it = futures[fut]
            try:
                detail = fut.result()
            except Exception as e:
                print(f"[{source_name}] erro no detalhe de {it.get('name')!r}: {e}")
                continue
            if detail is None:
                print(f"[{source_name}] detalhe vazio: {it.get('name')!r}")
                continue
            out.append((it, detail))
    return out


# ---------------------------------------------------------------------------
# Field extraction
# ---------------------------------------------------------------------------

def _hhmm(h: int, m: int) -> str | None:
    if 0 <= h <= 23 and 0 <= m <= 59:
        return f"{h:02d}:{m:02d}"
    return None


def _km_list(text: str) -> list[float]:
    return extract_distances_from_text(_INTERVAL.sub(" ", text or ""), min_km=1.0, max_km=250.0)


def _largadas(timeline: str) -> list[tuple[float, str | None]]:
    """(km, horário) pairs from the schedule's "Largada" lines.

    "5h15 - Largada 15km", "6h - Largada 21km e 10km", "6h – 6,5Km Largada
    oficial". Parenthetical notes ("10km (2 voltas de 5km)") and kids' races
    are ignored.
    """
    pairs: list[tuple[float, str | None]] = []
    for line in (timeline or "").splitlines():
        if "largada" not in line.lower() or _KIDS_RE.search(line):
            continue
        line = _PARENS_RE.sub(" ", line)
        horario = None
        m = _TIME_RE.search(line)
        if m:
            horario = _hhmm(int(m.group(1)), int(m.group(2) or 0))
            line = line[:m.start()] + " " + line[m.end():]
        for km in _km_list(line):
            pairs.append((km, horario))
    return pairs


FONTE_LARGADAS = "tf_largadas"

# Run Series stages are named after the venue only ("Iguatemi Brasília"): put
# the circuit's name in front so searches for it find them, and so they match
# other calendars' "Santander Track&Field Run Series - <venue>" in the merge.
_CIRCUITO_RUN_SERIES = "Track&Field Run Series"
_JA_NOMEIA_CIRCUITO = re.compile(r"run\s+series|track\s*&?\s*field", re.IGNORECASE)


def _com_circuito(titulo: str, tf_category: str | None) -> str:
    if tf_category == "TF Run Series" and not _JA_NOMEIA_CIRCUITO.search(titulo):
        return f"{_CIRCUITO_RUN_SERIES} {titulo}"
    return titulo


def _merge_km(kms: list[float], km: float) -> bool:
    """True if ``km`` is already in ``kms`` (within 0.3 km)."""
    return any(abs(k - km) < 0.3 for k in kms)


def _distances(detail: dict) -> list[Distancia]:
    """Race distances, most specific field first.

    The schedule's "Largada" lines are the source of truth: they are the actual
    starts. ``map.description`` is only a fallback — on several Run Series pages
    it is stale, copied from another stage (e.g. "Percursos 5km, 9km e 12km"
    on a stage whose schedule starts 21km/10km/5km).
    """
    timeline = detail.get("timeline") or ""
    kms: list[float] = []
    horarios: dict[float, str | None] = {}
    for km, horario in _largadas(timeline):
        if not _merge_km(kms, km):
            kms.append(km)
            horarios[km] = horario
    if not kms:
        course = (detail.get("map") or {}).get("description") or ""
        kms = (
            _km_list(course)
            or _km_list(timeline)
            or _km_list(detail.get("description") or "")
        )
    return [Distancia(km=km, data=None, horario=horarios.get(km)) for km in sorted(kms)]


def _start_time(raw: str | None) -> str | None:
    """API startTime "HH:MM:SS"; midnight is the unset placeholder."""
    m = re.match(r"^(\d{1,2}):(\d{2})", raw or "")
    if not m or (m.group(1), m.group(2)) in (("0", "00"), ("00", "00")):
        return None
    return _hhmm(int(m.group(1)), int(m.group(2)))


def _location(item: dict, detail: dict) -> tuple[str, str, str]:
    """(pais, estado, cidade) from the structured address fields."""
    addr = item.get("address") or {}
    cidade = (addr.get("city") or "").strip()
    uf = (addr.get("uf") or "").strip().upper()
    venue = detail.get("address") or ""
    if not uf:
        m = re.search(r"\s[-–]\s*([A-Z]{2})\s*$", venue)
        uf = m.group(1) if m else ""
    cep_uf = _state_from_cep(venue)
    if cep_uf and cep_uf != uf:
        uf = cep_uf
    if uf in _BR_STATES:
        return "BR", uf, cidade
    pais, estado = _geo.resolve(venue or cidade, cidade, "BR")
    return (pais if pais and pais != "??" else "BR"), estado or "", cidade


def _inscricoes(detail: dict, today: str) -> tuple[bool | None, PeriodoInscricao | None]:
    ini = (detail.get("subscriptionStartDate") or "")[:10] or None
    fim = (detail.get("subscriptionEndDate") or "")[:10] or None
    periodo = PeriodoInscricao(abertura=ini, encerramento=fim) if (ini or fim) else None
    if detail.get("isSubscriptionsPaused") or detail.get("hasVacancies") is False:
        return False, periodo
    if fim and fim < today:
        return False, periodo
    if ini and ini > today:
        return False, periodo
    if detail.get("hasActivePricing") and detail.get("hasVacancies"):
        return True, periodo
    return None, periodo


def build_corrida(
    item: dict, detail: dict, *, source_name: str, id_prefix: str, tipo: str,
) -> Corrida | None:
    """Assemble a Corrida from a catalog item + its detail, or None to skip."""
    if detail.get("isCancelled") or detail.get("isFinished"):
        return None
    if detail.get("isActive") is False or detail.get("isPrivate") or detail.get("isOnline"):
        return None

    titulo = normalize_titulo(detail.get("name") or item.get("name") or "")
    if len(titulo) < 3:
        return None
    titulo = _com_circuito(titulo, detail.get("tfCategory") or item.get("tfCategory"))
    today = today_iso()
    data = (detail.get("startDate") or item.get("startDate") or "")[:10]
    if not data or data < today:
        return None

    distancias = _distances(detail)
    if not distancias:
        print(f"[{source_name}] pulando {titulo!r} (sem distâncias publicadas)")
        return None

    pais, estado, cidade = _location(item, detail)
    if not estado:
        print(f"[{source_name}] pulando {titulo!r} (sem localização)")
        return None
    localizacao = ", ".join(p for p in (cidade, estado) if p)

    starts = sorted(d.horario for d in distancias if d.horario)
    horario = starts[0] if starts else _start_time(detail.get("startTime") or item.get("startTime"))

    photos = detail.get("photos") or []
    imagem = item.get("coverPhoto") or (photos[0] if photos else None)

    inscricoes_abertas, periodo = _inscricoes(detail, today)
    activity_id = detail.get("id") or item["activityId"]
    link = EVENT_URL.format(id=activity_id)
    now = now_iso()
    return Corrida(
        id=f"{id_prefix}{activity_id}",
        titulo=titulo,
        data_evento=data,
        horario=horario,
        localizacao=localizacao,
        cidade=cidade,
        estado=estado,
        pais=pais,
        distancias=distancias,
        # The schedule's own "Largada" lines — the organizer's actual starts —
        # beat free-text distances from other sources in the merge.
        distancias_fonte=FONTE_LARGADAS if _largadas(detail.get("timeline") or "") else None,
        imagem_url=imagem,
        inscricoes_abertas=inscricoes_abertas,
        periodo_inscricao=periodo,
        fontes=[FonteInfo(nome=source_name, link_evento=link, links_inscricao=[link], tipo=tipo)],
        miss_count=0,
        first_seen_at=now,
        updated_at=now,
    )


def _is_tf_own(item: dict) -> bool:
    return (item.get("tfCategory") or "").startswith("TF ")


def scrape() -> list[Corrida]:
    corridas: list[Corrida] = []
    for item, detail in fetch_catalog(_is_tf_own, SOURCE_NAME):
        try:
            c = build_corrida(item, detail, source_name=SOURCE_NAME, id_prefix="tfs_", tipo="organizador")
        except Exception as e:
            print(f"[{SOURCE_NAME}] erro ao processar {item.get('name')!r}: {e}")
            continue
        if c:
            corridas.append(c)
    print(f"[{SOURCE_NAME}] {len(corridas)} corridas encontradas")
    return corridas
