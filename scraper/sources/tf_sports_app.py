"""Scraper for TF Sports (tfsports.com.br) — third-party races sold in the TF app.

TF's event catalog (www.tfsports.com.br/eventos, served by the public athlete
BFF at api-prod.tfsports.com.br — see ``tf_sports``) mixes TF's own circuits
with races run by other organizers and sold through the TF app. ``tf_sports``
keeps TF's own circuits (``tfCategory`` "TF ..."); this module keeps every
other running item: Running Experience, Assessorias, Projetos, ...

Catalog paging, detail fetches, distance/start-time extraction and location
resolution are shared with ``tf_sports`` (``fetch_catalog`` / ``build_corrida``).
TF is the registration platform here, not the organizer, so ``tipo`` is
"inscricao".
"""
from __future__ import annotations

from ..models import Corrida
from .tf_sports import build_corrida, fetch_catalog

SOURCE_NAME = "TF Sports App"


def _is_third_party(item: dict) -> bool:
    return not (item.get("tfCategory") or "").startswith("TF ")


def scrape() -> list[Corrida]:
    corridas: list[Corrida] = []
    for item, detail in fetch_catalog(_is_third_party, SOURCE_NAME):
        try:
            c = build_corrida(item, detail, source_name=SOURCE_NAME, id_prefix="tfsapp_", tipo="inscricao")
        except Exception as e:
            print(f"[{SOURCE_NAME}] erro ao processar {item.get('name')!r}: {e}")
            continue
        if c:
            corridas.append(c)
    print(f"[{SOURCE_NAME}] {len(corridas)} corridas encontradas")
    return corridas
