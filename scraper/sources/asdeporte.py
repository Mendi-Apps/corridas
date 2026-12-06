"""Scraper for Asdeporte.com — Mexican multi-sport event platform.

The /eventos search page is a Next.js App Router page. Its server-rendered RSC
payload (the ``self.__next_f.push([1, "..."])`` chunks) carries the React Query
state of the event search, including the full page of hits:

    "state": {"data": {"events": [{id, official_name, date, sports, distances,
                                   address, event_type, uri, image_desktop,
                                   inscription_allow, date_start, date_end, ...}],
                       "page": 1, "totalPages": 5, "totalHits": 77}}

``/eventos?pagina=N`` serves page N (16 hits, ascending date, past events
excluded). We read every page up to ``totalPages`` — no page cap.

Every field we need is structured on the hit itself:
  * ``sports`` — the platform's own sport classification ("Carrera", "Trail",
    "Ciclismo", "Acuatlón", ...);
  * ``distances`` — the race's category labels ("5km", "21 km", "100 mt",
    "Caminata", ...); km/mile values are read from these labels only, never
    from the title;
  * ``date`` — start instant in UTC, converted to the venue's local time;
  * ``address`` — venue text, resolved to a Mexican state.
"""
from __future__ import annotations
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..http_client import get
from ..models import Corrida, Distancia, FonteInfo, PeriodoInscricao
from ..utils import normalize_titulo, now_iso, today_iso, extract_distances_from_text
from .. import geo as _geo

SOURCE_NAME = "Asdeporte"
_BASE       = "https://www.asdeporte.com"
_LIST_URL   = f"{_BASE}/eventos"
_EVENT_URL  = f"{_BASE}/evento/{{uri}}"

_MX_STATES: dict[str, str] = {
    "aguascalientes": "AGU", "baja california": "BCN", "baja california sur": "BCS",
    "campeche": "CAM", "chiapas": "CHP", "chihuahua": "CHH",
    "coahuila": "COA", "coahuila de zaragoza": "COA",
    "colima": "COL", "cdmx": "CMX", "ciudad de mexico": "CMX",
    "ciudad de méxico": "CMX", "df": "CMX", "distrito federal": "CMX",
    "durango": "DUR", "guanajuato": "GUA", "guerrero": "GRO", "hidalgo": "HID",
    "jalisco": "JAL", "estado de mexico": "MEX", "estado de méxico": "MEX",
    "michoacan": "MIC", "michoacán": "MIC", "morelos": "MOR",
    "nayarit": "NAY", "nuevo leon": "NLE", "nuevo león": "NLE", "oaxaca": "OAX",
    "puebla": "PUE", "queretaro": "QUE", "querétaro": "QUE",
    "quintana roo": "ROO", "san luis potosi": "SLP", "san luis potosí": "SLP",
    "sinaloa": "SIN", "sonora": "SON", "tabasco": "TAB", "tamaulipas": "TAM",
    "tlaxcala": "TLA", "veracruz": "VER", "yucatan": "YUC", "yucatán": "YUC",
    "zacatecas": "ZAC",
}

_MX_CITY_STATE: dict[str, str] = {
    "guadalajara": "JAL", "zapopan": "JAL", "tonala": "JAL", "tlaquepaque": "JAL",
    "monterrey": "NLE", "san nicolas de los garza": "NLE", "montemorelos": "NLE",
    "san pedro garza garcia": "NLE", "apodaca": "NLE", "linares": "NLE",
    "cdmx": "CMX", "ciudad de mexico": "CMX", "ciudad de méxico": "CMX",
    "puebla": "PUE", "cholula": "PUE",
    "queretaro": "QUE", "querétaro": "QUE",
    "cancun": "ROO", "cancún": "ROO", "playa del carmen": "ROO", "cozumel": "ROO",
    "merida": "YUC", "mérida": "YUC",
    "tijuana": "BCN", "ensenada": "BCN", "mexicali": "BCN",
    "san luis potosi": "SLP", "san luis potosí": "SLP",
    "aguascalientes": "AGU",
    "oaxaca": "OAX",
    "toluca": "MEX", "ecatepec": "MEX", "naucalpan": "MEX", "metepec": "MEX",
    "huehuetoca": "MEX", "texcoco": "MEX", "tlalnepantla": "MEX",
    "bosque de aragon": "CMX", "bosque de aragón": "CMX",
    "azcapotzalco": "CMX", "iztapalapa": "CMX", "xochimilco": "CMX",
    "morelia": "MIC", "uruapan": "MIC",
    "veracruz": "VER", "xalapa": "VER",
    "chihuahua": "CHH", "ciudad juarez": "CHH", "ciudad juárez": "CHH",
    "culiacan": "SIN", "culiacán": "SIN", "mazatlan": "SIN", "mazatlán": "SIN",
    "hermosillo": "SON",
    "acapulco": "GRO",
    "tuxtla gutierrez": "CHP", "tuxtla gutiérrez": "CHP",
    "tepic": "NAY",
    "colima": "COL",
    "campeche": "CAM",
    "zacatecas": "ZAC",
    "durango": "DUR",
    "villahermosa": "TAB",
    "chetumal": "ROO", "la paz": "BCS",
    "guanajuato": "GUA", "leon": "GUA", "léon": "GUA", "irapuato": "GUA",
    "tlaxcala": "TLA",
    "cuernavaca": "MOR",
    "ciudad victoria": "TAM", "tampico": "TAM", "matamoros": "TAM", "reynosa": "TAM",
    "saltillo": "COA", "torreon": "COA", "torreón": "COA",
    "pachuca": "HID", "pachuca de soto": "HID", "tulancingo": "HID",
}

# Skip these event types
_NON_RUNNING = re.compile(
    r"\btriath?lon\b|\bduath?lon\b|\baqua\b|\bciclismo\b|\bciclovia\b"
    r"|\bnado\b|\bnataci[oó]n\b|\bpaddl\b|\bkayak\b|\bspartan\b"
    r"|\bobst[aá]culo\b|\btower.?run\b|\biroman\b|\bironman\b",
    re.IGNORECASE,
)

_RUNNING_KW = re.compile(
    r"\b(?:carre?ra|maraton|marath|run|running|5k|10k|21k|42k"
    r"|medio.?marat[oó]n|half.?marathon|trail|ultra)\b",
    re.IGNORECASE,
)

_VENUE_KW = re.compile(
    r"\b(calle|paseo|avenida|av\.|blvd|boulevard|parque|plaza|estadio"
    r"|interior|km\s*\d|carretera|periférico|periferico|circuito|jardines"
    r"|prolongacion|prolongación|glorieta|andador|privada)\b",
    re.IGNORECASE,
)


# The platform's sport labels that are running. "Carrera Vertical" (stair
# climbs) is deliberately not matched — only whole labels count.
_RUNNING_SPORTS = re.compile(r"^(?:carrera|trail|running|ultra\w*|marat[oó]n)$", re.IGNORECASE)
_CANCELLED = re.compile(r"\bcancelad[oa]\b|\bsuspendid[oa]\b", re.IGNORECASE)

# Venue time zones. Mexico dropped DST in 2022 (border municipalities follow
# the US); IANA zones handle both. The fixed offsets are only a fallback for a
# host without a tz database.
_STATE_TZ: dict[str, tuple[str, int]] = {
    "ROO": ("America/Cancun", -5),
    "BCN": ("America/Tijuana", -8),
    "BCS": ("America/Mazatlan", -7),
    "SIN": ("America/Mazatlan", -7),
    "NAY": ("America/Mazatlan", -7),
    "SON": ("America/Hermosillo", -7),
    "CHH": ("America/Chihuahua", -6),
}
_DEFAULT_TZ = ("America/Mexico_City", -6)

# React Query state of the search: {"events": [...], "page": N, "totalPages": M, ...}
_PUSH_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)')
_SEARCH_STATE = '"data":{"events":['


def scrape() -> list[Corrida]:
    today = today_iso()
    corridas: list[Corrida] = []
    seen_ids: set[str] = set()

    pagina = 1
    while True:
        try:
            resp = get(_LIST_URL, params={"pagina": pagina}, source=SOURCE_NAME, timeout=30)
            resp.raise_for_status()
        except Exception as e:
            print(f"[{SOURCE_NAME}] página {pagina} erro: {e}")
            break

        state = _extract_search_state(resp.text)
        if state is None:
            print(f"[{SOURCE_NAME}] página {pagina}: estado da busca não encontrado no payload RSC")
            break
        events = state.get("events") or []
        new = 0
        for ev in events:
            ev_id = ev.get("id") or ev.get("eventid") or ""
            if not ev_id or ev_id in seen_ids:
                continue
            seen_ids.add(ev_id)
            new += 1
            try:
                c = _parse_event(ev, today)
            except Exception as e:
                print(f"[{SOURCE_NAME}] erro em {ev.get('official_name')!r}: {e}")
                continue
            if c:
                corridas.append(c)

        total_pages = state.get("totalPages") or 0
        print(f"[{SOURCE_NAME}] página {pagina}/{total_pages}: {len(events)} evento(s)")
        # Stop at the last page, or when a page adds nothing new (guards
        # against a paginator that clamps out-of-range pages).
        if not new or pagina >= total_pages:
            break
        pagina += 1

    print(f"[{SOURCE_NAME}] {len(seen_ids)} evento(s) no catálogo → {len(corridas)} corrida(s)")
    return corridas


def _rsc_text(html: str) -> str:
    parts = []
    for m in _PUSH_RE.finditer(html):
        try:
            parts.append(json.loads(f'"{m.group(1)}"'))
        except ValueError:
            continue
    return "".join(parts)


def _extract_search_state(html: str) -> dict | None:
    """The event-search query state ({"events", "page", "totalPages", ...})."""
    text = _rsc_text(html)
    i = text.find(_SEARCH_STATE)
    if i < 0:
        return None
    try:
        state, _ = json.JSONDecoder().raw_decode(text, i + len('"data":'))
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def _is_running(ev: dict, titulo: str) -> bool:
    sports = [s.strip() for s in ev.get("sports") or [] if isinstance(s, str)]
    if sports:
        if not any(_RUNNING_SPORTS.match(s) for s in sports):
            return False
    elif not _RUNNING_KW.search(titulo):
        return False
    if _NON_RUNNING.search(titulo) and not _RUNNING_KW.search(titulo):
        return False
    return True


def _local(iso_utc: str | None, estado: str) -> datetime | None:
    """UTC ISO instant → aware datetime in the venue's time zone."""
    if not iso_utc:
        return None
    try:
        dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    name, offset = _STATE_TZ.get(estado, _DEFAULT_TZ)
    try:
        tz = ZoneInfo(name)
    except ZoneInfoNotFoundError:
        tz = timezone(timedelta(hours=offset))
    return dt.astimezone(tz)


def _parse_event(ev: dict, today: str) -> Corrida | None:
    titulo_raw = (ev.get("official_name") or "").strip()
    if not titulo_raw:
        return None
    titulo = normalize_titulo(titulo_raw)

    if ev.get("deleted") or ev.get("disabled") or ev.get("test") or ev.get("published") is False:
        return None
    if (ev.get("event_type") or "physical") == "virtual":
        return None
    if _CANCELLED.search(titulo_raw):
        return None
    if not _is_running(ev, titulo):
        return None

    distancias = _parse_distances(ev.get("distances") or [])
    if not distancias:
        print(f"[{SOURCE_NAME}] sem distâncias de corrida, pulando: {titulo!r}")
        return None

    address = (ev.get("address") or "").strip()
    ciudad, estado = _parse_location(address)
    if not estado:
        # Every hit carries the venue's coordinates, and Nominatim's search
        # resolves a "lat,lng" query to the place there. They come before the
        # venue text: venue-only addresses ("Preserve Juriquilla") don't geocode
        # by name, and a bare street name ("Paseo de la Reforma") geocodes to a
        # same-named street in another state.
        coords = _coords(ev)
        if coords:
            _, estado = _geo.resolve(coords, "", "MX")
    if not estado:
        _, estado = _geo.resolve(address, "", "MX")
    if not estado:
        # estado must come from the venue address/coordinates or the geo
        # resolver — never scanned out of the event title. Skip if unknown.
        print(f"[{SOURCE_NAME}] estado indeterminável, pulando: {titulo!r} ({address!r})")
        return None

    start = _local(ev.get("date"), estado)
    if start is None:
        return None
    data_evento = start.date().isoformat()
    if data_evento < today:
        return None
    # Local midnight is the platform's "no start time" placeholder.
    horario = start.strftime("%H:%M") if (start.hour, start.minute) != (0, 0) else None

    abre = _local(ev.get("date_start"), estado)
    fecha = _local(ev.get("date_end"), estado)
    periodo = None
    if abre or fecha:
        periodo = PeriodoInscricao(
            abertura=abre.date().isoformat() if abre else None,
            encerramento=fecha.date().isoformat() if fecha else None,
        )
    allow = ev.get("inscription_allow")
    inscricoes_abertas = allow if isinstance(allow, bool) else None

    uri = ev.get("uri") or ""
    event_link = _EVENT_URL.format(uri=uri) if uri else _LIST_URL
    imagem = ev.get("image_desktop") or ev.get("cover") or None

    ev_id = ev.get("id") or ev.get("eventid")
    now = now_iso()
    return Corrida(
        id=f"asdeporte_{ev_id}",
        titulo=titulo,
        data_evento=data_evento,
        horario=horario,
        localizacao=ciudad,  # already "City, México"
        cidade=ciudad,
        estado=estado,
        pais="MX",
        distancias=distancias,
        imagem_url=imagem,
        inscricoes_abertas=inscricoes_abertas,
        periodo_inscricao=periodo,
        fontes=[FonteInfo(nome=SOURCE_NAME, link_evento=event_link, links_inscricao=[event_link], tipo="inscricao")],
        miss_count=0,
        first_seen_at=now,
        updated_at=now,
    )


def _coords(ev: dict) -> str:
    """The venue's "lat,lng" (4 decimals ≈ 10 m), or "" when absent/invalid."""
    try:
        lat, lng = float(ev.get("lat")), float(ev.get("lng"))
    except (TypeError, ValueError):
        loc = ev.get("_geoloc") or []
        try:
            lat, lng = float(loc[0]), float(loc[1])
        except (TypeError, ValueError, IndexError):
            return ""
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat, lng) == (0.0, 0.0):
        return ""
    return f"{lat:.4f},{lng:.4f}"


def _parse_distances(labels: list) -> list[Distancia]:
    """Race distances from the event's category labels ("5km", "21 km", "10 mi").

    Each label is a short structured value, so a standalone "Maratón" /
    "Medio Maratón" label counts (named_in_prose). Kids' sprints ("100 mt"),
    "Caminata", "Individual" etc. carry no km and are dropped.
    """
    result: list[Distancia] = []
    seen: set = set()
    for label in labels:
        if not isinstance(label, str):
            continue
        for km in extract_distances_from_text(label, min_km=1.0, named_in_prose=True):
            key = round(float(km), 1)
            if key not in seen:
                seen.add(key)
                result.append(Distancia(km=km, data=None, horario=None))
        # Miles are preserved verbatim as "N mi" strings (formatKm passes them
        # through); the km helper only handles kilometres.
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*mi(?:les?)?\b", label, re.IGNORECASE):
            mi = f"{m.group(1)} mi"
            if mi not in seen:
                seen.add(mi)
                result.append(Distancia(km=mi, data=None, horario=None))
    return sorted(result, key=lambda d: d.km if isinstance(d.km, float) else 1e9)


_CITY_SUBSTR_RE: dict[str, tuple[re.Pattern, str]] = {
    city: (re.compile(r"\b" + re.escape(city) + r"\b"), code)
    for city, code in sorted(_MX_CITY_STATE.items(), key=lambda x: -len(x[0]))
}


def _parse_location(text: str, api_city: str = "", api_state: str = "") -> tuple[str, str]:
    """Returns (ciudad, estado_code). All Asdeporte events are in Mexico."""

    def _norm(s: str) -> str:
        return re.sub(r"[^\w\s]", "", s).lower().strip()

    # If the API already gave us separate state/city fields, use them first
    if api_state:
        estado = _MX_STATES.get(_norm(api_state)) or _MX_CITY_STATE.get(_norm(api_state)) or ""
        ciudad = api_city or text or ""
        if not ciudad or ciudad.lower() in ("mexico", "méxico"):
            ciudad = "México"
        elif not ciudad.endswith("México"):
            ciudad = f"{ciudad}, México"
        return ciudad, estado

    if not text and not api_city:
        return "México", ""

    combined = text or api_city
    parts = [p.strip() for p in combined.split(",")]

    # Scan reversed parts for a known Mexican state name
    for part in reversed(parts):
        key = _norm(part)
        if key in _MX_STATES:
            estado = _MX_STATES[key]
            ciudad = parts[0]
            if _looks_like_venue(ciudad):
                return "México", estado
            return f"{ciudad}, México", estado

    # No state name found — try exact city lookup on each comma-part
    for part in parts:
        estado = _MX_CITY_STATE.get(_norm(part), "")
        if estado:
            ciudad = part if not _looks_like_venue(part) else "México"
            if ciudad != "México" and not ciudad.endswith("México"):
                ciudad = f"{ciudad}, México"
            return ciudad, estado

    # Substring search: find any known city name anywhere in the full text
    norm_full = _norm(combined)
    for city, (pattern, code) in _CITY_SUBSTR_RE.items():
        if pattern.search(norm_full):
            return f"{city.title()}, México", code

    # Fallback: unknown city
    ciudad = parts[0] if parts else combined
    if _looks_like_venue(ciudad) or not ciudad or ciudad.lower() in ("mexico", "méxico"):
        return "México", ""
    return f"{ciudad}, México", ""


def _looks_like_venue(text: str) -> bool:
    return bool(re.search(r"\d", text) or _VENUE_KW.search(text) or len(text) > 50)


