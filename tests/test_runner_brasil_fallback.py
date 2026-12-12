"""runner_brasil falls back to Playwright when the direct request times out.

From 2026-12-08 runnerbrasil.com.br stopped answering GitHub's runners (httpx
"timed out" on every run) while loading normally elsewhere. A timeout is not a
WAF status, so the source returned 0 events instead of trying the browser.
"""
from __future__ import annotations

import pytest

# The frontend CI job runs tests/ without the scraper's requirements installed.
httpx = pytest.importorskip("httpx")
rb = pytest.importorskip("scraper.sources.runner_brasil")

HOME = """
<html><body>
<article class="caixa3"><a href="/Runner_CalendarioDetalhe.aspx?idEvento=111">20/12 - Avaré</a></article>
<article class="caixa3"><a href="/Runner_CalendarioDetalhe.aspx?idEvento=222">10/01 - Recife</a></article>
</body></html>
"""

DETAIL = """
<html><body>
<span id="Main_label_Nome">Corrida de Teste {n}</span>
<span id="Main_label_Dt_Evento">Data: 20/12/2099 - 07h00</span>
<span id="Main_label_Percurso">Percurso: 5 / 10 km</span>
<span id="Main_label_Local">Local: Avaré - SP</span>
</body></html>
"""


def _timeout(url, **kw):
    raise httpx.ReadTimeout("timed out")


def test_timeout_falls_back_to_playwright(monkeypatch):
    monkeypatch.setattr(rb, "get", _timeout)
    seen = []

    def fake_browser(url):
        seen.append(url)
        if url == rb.URL:
            return HOME
        return DETAIL.format(n=url.rsplit("=", 1)[1])

    monkeypatch.setattr(rb, "_get_html_browser", fake_browser)
    out = rb.scrape()
    assert len(out) == 2
    assert {c.id for c in out} == {"runnerbrasil_111", "runnerbrasil_222"}
    assert seen[0] == rb.URL and len(seen) == 3


def test_both_failing_returns_empty(monkeypatch):
    monkeypatch.setattr(rb, "get", _timeout)
    monkeypatch.setattr(rb, "_get_html_browser", lambda url: None)
    assert rb.scrape() == []
