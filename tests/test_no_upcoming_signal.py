"""A calendar that answered but has nothing upcoming is healthy, not failing.

``scraper.test_source`` treats 0 events as a failure unless the scraper explains
it: ``SINGLE_EVENT`` sources between editions, or a calendar source that sets
``NO_UPCOMING_REASON`` during scrape(). Ativo sets it only when its feed was
read, has running events, and the newest one is recent but already past — so a
broken, empty, stale feed, or a dropped upcoming event, still fails.
"""
import sys
import types
from datetime import date, timedelta

import pytest

ativo = pytest.importorskip("scraper.sources.ativo")
test_source = pytest.importorskip("scraper.test_source")

TODAY = "2026-12-06"


def _ev(day: str, tipo: str = "Corrida de Rua") -> dict:
    return {"dt_evento": f"{day} 00:00:00", "ds_tipo_evento": tipo}


def _days_ago(n: int) -> str:
    return (date.fromisoformat(TODAY) - timedelta(days=n)).isoformat()


def test_recent_past_season_is_healthy():
    reason = ativo._no_upcoming_reason([_ev(_days_ago(200)), _ev(_days_ago(21))], TODAY)
    assert reason and _days_ago(21) in reason and "2 corrida" in reason


def test_upcoming_running_event_is_not_excused():
    # A future race exists but scrape() dropped it → a real failure.
    assert ativo._no_upcoming_reason([_ev(_days_ago(21)), _ev("2027-01-10")], TODAY) is None


def test_stale_feed_is_not_excused():
    assert ativo._no_upcoming_reason([_ev(_days_ago(ativo._RECENT_DAYS + 1))], TODAY) is None


def test_feed_without_running_events_is_not_excused():
    assert ativo._no_upcoming_reason([], TODAY) is None
    assert ativo._no_upcoming_reason([_ev(_days_ago(5), tipo="Ciclismo")], TODAY) is None


def _fake_source(monkeypatch, reason):
    mod = types.ModuleType("scraper.sources._fake_empty")
    mod.scrape = lambda: []
    if reason is not None:
        mod.NO_UPCOMING_REASON = reason
    monkeypatch.setitem(sys.modules, "scraper.sources._fake_empty", mod)


def test_test_source_accepts_explained_empty(monkeypatch, capsys):
    _fake_source(monkeypatch, "catálogo sem corridas futuras")
    assert test_source.run("_fake_empty") == 0
    out = capsys.readouterr().out
    assert "EVENT_COUNT:0" in out and "FAILURE_NOTE" not in out


@pytest.mark.parametrize("reason", [None, ""])
def test_test_source_still_fails_unexplained_empty(monkeypatch, capsys, reason):
    _fake_source(monkeypatch, reason)
    assert test_source.run("_fake_empty") == 1
    assert "FAILURE_NOTE:0 eventos" in capsys.readouterr().out
