"""Central da Corrida: distances from the event's registration modalities
(modalidades-por-evento), with the regulamento prose only as a fallback.
Labels are real ones from the API (2026-12)."""
import pytest

from scraper.models import Distancia

pytest.importorskip("httpx")
from scraper.sources import central_da_corrida as cc  # noqa: E402


def _event(**kw):
    ev = {
        "id": "1793037936054x279053002989371400",
        "Publicado": "sim",
        "Ativo": "sim",
        "Nome_evento": "Black Bull Night Run",
        "Data_evento": "2027-01-23T22:00:00+00:00",
        "Cidade": "Goiânia",
        "Estado": "GO",
        "slug": "black-bull-night-run",
        "regulamento": "Percursos de 3km e 5km.",
    }
    ev.update(kw)
    return ev


def _parse(monkeypatch, labels, **kw):
    monkeypatch.setattr(cc, "_fetch_modalidades", lambda _id: labels)
    monkeypatch.setattr(cc, "_fetch_distances_from_url", lambda _u: [])
    return cc._parse_event(_event(**kw), "2026-12-16")


def test_modalities_replace_text_and_drop_walk(monkeypatch):
    c = _parse(monkeypatch, ["3 KM (CAMINHADA)", "5 KM (CORRIDA)"])
    assert [d.km for d in c.distancias] == [5.0]
    assert c.distancias_fonte == cc.FONTE_MODALIDADES


def test_modalities_add_distance_missing_from_text(monkeypatch):
    c = _parse(monkeypatch, ["5 km", "10 km"], regulamento="Corrida de 3km de caminhada")
    assert [d.km for d in c.distancias] == [5.0, 10.0]


def test_profile_and_kids_options(monkeypatch):
    labels = ["Público Geral 5 km [CORRIDA]", "Público Geral 3 km [CAMINHADA]",
              "PCD 5 Km [CORRIDA]", "Idoso 10 Km {CORRIDA]", "Público Geral 10 km [CORRIDA]",
              "MASCULINO - INFANTIL"]
    c = _parse(monkeypatch, labels)
    assert [d.km for d in c.distancias] == [5.0, 10.0]


def test_kangoo_is_not_a_run(monkeypatch):
    c = _parse(monkeypatch, ["5km", "2km Kangoo", "Infantil"], regulamento="")
    assert [d.km for d in c.distancias] == [5.0]


def test_profile_only_labels_fall_back_to_text(monkeypatch):
    c = _parse(monkeypatch, ["IDOSO", "GERAL", "PCD"])
    assert [d.km for d in c.distancias] == [3.0, 5.0]
    assert c.distancias_fonte is None


def test_api_unavailable_keeps_text(monkeypatch):
    c = _parse(monkeypatch, None)
    assert [d.km for d in c.distancias] == [3.0, 5.0]
    assert c.distancias_fonte is None


def test_virtual_only_options_drop_event(monkeypatch):
    assert _parse(monkeypatch, ["Corrida ou Caminhada 50km Virtual"], regulamento="Desafio de 50km") is None


def test_virtual_title_dropped(monkeypatch):
    assert _parse(monkeypatch, ["Desafio 70KM"], Nome_evento="MOVALT - Desafio Virtual 70KM Dezembro (SP)") is None
