"""Distances sold on a registration page, read from its option labels.

Registration platforms (TicketSports, Central da Corrida) list what they sell
as short labels — "Corrida 10km", "Caminhada 3km - Kit", "PCD 5 Km [CORRIDA]",
"Infantil". These labels are the authoritative list of an event's races, far
more reliable than a regex over the event's prose. ``distancias_das_opcoes``
turns them into running distances (walks, kids races and other sports
excluded) and ``escolher_distancias`` decides how they combine with the
distances found in the text.
"""
from __future__ import annotations

import re

from .models import Distancia


def escolher_distancias(
    texto: list[Distancia], kms: list[float | str], rep: dict, fonte: str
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
        return out, fonte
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
    r"|\bswim\b|\bremo\b|\bcanoa\b|\bsup\b|\bvirtual\b|\bkangoo\b",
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


def distancias_das_opcoes(categorias: list[tuple[str, list[str]]]) -> tuple[list[float | str], dict]:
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
