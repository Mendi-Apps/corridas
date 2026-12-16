"""Ticket Sports distances from the registration options.

The labels below are real ones from site.ticketsports.com.br registration
pages (category name, option labels), read in December 2026. They pin down how
a label becomes a running distance — or doesn't (walks, kids races, swims,
kit/athlete-group labels) — and when the options are complete enough to
replace the distances read from the event's free-text description.
"""
import pytest

from scraper.models import Distancia

# The scraper's own deps (httpx, bs4) are only installed in the scraper env.
pytest.importorskip("httpx")
pytest.importorskip("bs4")
from scraper.sources.ticket_sports import (  # noqa: E402
    FONTE_INSCRICAO,
    _choose_distances,
    _distancias_das_opcoes,
    _parse_opcoes_html,
)


def _kms(cats):
    return _distancias_das_opcoes(cats)[0]


def test_walk_option_is_not_a_running_distance():
    # 15K Brasília: the site showed 3/5/10/15 — the 3 km is the walk.
    cats = [
        ("KIT VIP", ["Corrida 5km", "Corrida 10km", "Corrida 15km", "Caminhada 3km"]),
        ("INSCRIÇÃO PCD", ["KIT VIP (CAMISETA, SACOCHILA, SQUEEZE, VISEIRA, NÚMERO DE PEITO, PÓS PROVA)",
                           "KIT BÁSICO (NÚMERO DE PEITO, PÓS PROVA)"]),
    ]
    kms, rep = _distancias_das_opcoes(cats)
    assert kms == [5.0, 10.0, 15.0]
    assert rep["caminhada"] == [3.0]
    assert rep["sem_distancia"] == 0  # the PCD kits are ways to buy the same races


def test_run_and_walk_of_same_distance():
    # Gospel Run: the site showed 3 km; it sells a 5 km run (and a 5 km walk).
    cats = [("KIT CAMISETA", ["CORRIDA 5KM - PÚBLICO GERAL", "CAMINHADA 5KM - PÚBLICO GERAL",
                              "CORRIDA 5KM - 60+", "CAMINHADA 5KM - 60+"])]
    assert _kms(cats) == [5.0]


def test_walk_category_with_kit_options():
    # Viradouro: the category says what the race is, the options are kits.
    cats = [
        ("3K - CAMINHADA", ["KIT ECONÔMICO (Número de Peito e Medalha - pós prova)"]),
        ("5K - CORRIDA", ["KIT ECONÔMICO (Número de Peito e Medalha - pós prova)"]),
        ("10K - CORRIDA", ["KIT BÁSICO (Camiseta + Sacola + Número de Peito + Medalha - pós prova)"]),
    ]
    kms, rep = _distancias_das_opcoes(cats)
    assert kms == [5.0, 10.0]
    assert rep["sem_distancia"] == 0


def test_run_or_walk_option_counts_as_run():
    cats = [("KIT", ["5K CORRIDA OU CAMINHADA"])]
    assert _kms(cats) == [5.0]


def test_kids_options_excluded_even_with_km():
    cats = [
        ("KIDS", ["Sub 13 - Masculino (1km)", "Sub 9 (500m)"]),
        ("ADULTO", ["Corrida 10km"]),
        ("CORRIDA KIDS", ["Kit Infantil"]),
    ]
    kms, rep = _distancias_das_opcoes(cats)
    assert kms == [10.0]
    assert rep["sem_distancia"] == 0


def test_distance_from_category_when_option_is_a_profile():
    # Asics Golden Run: "42K - KIT RUN" / "Público Geral".
    cats = [
        ("42K - KIT RUN", ["Público Geral", "Atletas PCD", "Atletas de Elite - 42k Masculino"]),
        ("21K - KIT RUN", ["Público Geral"]),
        ("10K - KIT RUN", ["Público Geral"]),
    ]
    assert _kms(cats) == [10.0, 21.097, 42.195]


def test_named_distances_and_team_entries():
    # Maratona Fila: team entries run the same 42 km course.
    cats = [("Kit Prova | 1º Lote", ["SOLO 42K | PÚBLICO GERAL", "SOLO 21K | PÚBLICO GERAL",
                                     "SOLO 10K | PÚBLICO GERAL", "DUPLA MISTA | PÚBLICO GERAL",
                                     "QUARTETO FEMININO | PÚBLICO GERAL"])]
    kms, rep = _distancias_das_opcoes(cats)
    assert kms == [10.0, 21.097, 42.195]
    assert rep["sem_distancia"] == 0
    assert _kms([("IDOSO", ["KIT BÁSICO - MEIA MARATONA"])]) == [21.097]
    assert _kms([("GERAL", ["MARATONA INDIVIDUAL", "MARATONA REVEZAMENTO"])]) == [42.195]


def test_swim_category_excluded():
    cats = [
        ("SWIMRUN", ["SPRINT - 9km"]),
        ("NATAÇÃO", ["Natação 6,5km", "NATAÇÃO 2km"]),
        ("CORRIDA", ["Corrida 10km"]),
    ]
    assert _kms(cats) == [10.0]


def test_race_category_without_distance_is_unknown():
    # WTR: "TRAIL RUN SHORT" sells a race whose length the page doesn't name.
    cats = [
        ("TRAIL RUN SHORT", ["Kit Básico (Sem Camisa)", "Kit Premium"]),
        ("TRAIL RUN HALF MARATHON", ["Kit Básico (Sem Camisa)"]),
    ]
    kms, rep = _distancias_das_opcoes(cats)
    assert kms == [21.097]
    assert rep["sem_distancia"] == 2  # both SHORT kits


def test_price_is_not_a_distance():
    assert _kms([("KIT", ["Corrida 5km R$ 139,99 + R$ 11,20 taxa de serviço"])]) == [5.0]


def test_parse_opcoes_html_drops_price():
    body = (
        "<div class=\"radio bloco-radio\" data-info='KIT VIP<br />Corrida 10km<br /><b>R$ 130,00</b>'>"
        "<input name='idCE' value='1'><label class=\"km-categoria\"><div class=\"t-categoria\">"
        "Corrida 10km<b>R$ 130,00 + R$ 15,60 taxa de serviço</b></div></label></div>"
    )
    assert _parse_opcoes_html(body) == ["Corrida 10km"]


def _d(*kms, horario=None):
    return [Distancia(km=k, data=None, horario=horario) for k in kms]


def test_complete_options_replace_text_distances():
    texto = _d(3.0, 5.0, 10.0, 6.0, 16.0, 21.097, 32.0, horario="07:00")
    kms, rep = _distancias_das_opcoes([("PÚBLICO GERAL", ["Corrida 3km", "Corrida 5km", "Corrida 10km"])])
    out, fonte = _choose_distances(texto, kms, rep)
    assert [d.km for d in out] == [3.0, 5.0, 10.0]
    assert fonte == FONTE_INSCRICAO
    assert all(d.horario == "07:00" for d in out)  # times read from the text are kept


def test_partial_options_add_text_distances_but_not_walks():
    texto = _d(3.0, 6.0, 13.0, 21.097)
    kms, rep = _distancias_das_opcoes([
        ("TRAIL RUN SHORT", ["Kit Premium"]),
        ("TRAIL RUN HALF MARATHON", ["Kit Premium"]),
        ("CAMINHADA", ["Caminhada 3km"]),
    ])
    out, fonte = _choose_distances(texto, kms, rep)
    assert [d.km for d in out] == [6.0, 13.0, 21.097]
    assert fonte is None


def test_only_non_running_options_yield_no_distances():
    kms, rep = _distancias_das_opcoes([("NATAÇÃO", ["Natação 2km"]), ("SWIMRUN", ["SPRINT - 9km"])])
    assert _choose_distances(_d(9.0), kms, rep) == ([], None)


def test_options_without_any_distance_keep_text():
    kms, rep = _distancias_das_opcoes([("INSCRIÇÃO", ["Inscreva-se"])])
    out, fonte = _choose_distances(_d(6.0, 12.0), kms, rep)
    assert [d.km for d in out] == [6.0, 12.0] and fonte is None
