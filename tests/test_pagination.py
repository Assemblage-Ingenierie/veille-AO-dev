"""Lecture complète des sources paginées (régressions relevées le 10/12/2026)."""
import pytest
from bs4 import BeautifulSoup

from sources import bm, expertise_france as ef


# ── Banque mondiale : plus de 500 avis ouverts ───────────────────────────────

class _Resp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


def _bm_item(i):
    return {"id": f"OP{i}", "notice_status": "Published", "bid_description": f"Consulting services {i}",
            "notice_lang_name": "English", "project_name": "Projet", "submission_date": "2026-12-01"}


def test_bm_pagine_au_dela_de_500(monkeypatch):
    total = 563
    offsets = []

    def fake_get(url, params, timeout):
        offsets.append(params["os"])
        start = params["os"]
        batch = [_bm_item(i) for i in range(start, min(start + params["rows"], total))]
        return _Resp({"total": str(total), "procnotices": batch})

    monkeypatch.setattr("requests.get", fake_get)
    notices = bm.fetch_bm()
    assert offsets == [0, 500]
    assert len(notices) == total


# ── Expertise France : pages en erreur passagère ─────────────────────────────

def _ef_page(ids, last_page=4, link="/search/list/page-{p}"):
    items = "".join(
        f'<div class="list-group-item"><a href="https://expertise-france.gestmax.fr/{i}/1/x">x</a>'
        f'<h2>Mission {i}</h2></div>' for i in ids)
    pager = "".join(f'<a href="{link.format(p=p)}">{p}</a>' for p in range(1, last_page + 1))
    return BeautifulSoup(f"<html><body>{items}{pager}</body></html>", "html.parser")


def _fake_soups(failing):
    import re
    pages = {1: [1, 2], 2: [3, 4], 3: [5, 6], 4: [7, 8]}

    def fake(session, url):
        page = 1 if url == ef.EF_SEARCH_URL else int(re.search(r"(\d+)$", url.rstrip("/")).group(1))
        if page in failing:
            raise RuntimeError("500 Server Error")
        return _ef_page(pages[page])
    return fake


def test_ef_une_page_en_erreur_n_arrete_plus_la_lecture(monkeypatch):
    monkeypatch.setattr(ef, "_get_soup", _fake_soups(failing={2}))
    monkeypatch.setattr(ef.time, "sleep", lambda s: None)
    ids = sorted(int(n["id"].split("-")[-1]) for n in ef.fetch_expertise_france())
    assert ids == [1, 2, 5, 6, 7, 8]          # pages 3 et 4 lues malgré l'échec de la page 2


def test_ef_lecture_trop_incomplete_signalee(monkeypatch):
    monkeypatch.setattr(ef, "_get_soup", _fake_soups(failing={2, 3}))
    monkeypatch.setattr(ef.time, "sleep", lambda s: None)
    with pytest.raises(RuntimeError, match="lecture incomplète"):
        ef.fetch_expertise_france()


def test_ef_derniere_page_lue_dans_la_pagination():
    assert ef._last_page(_ef_page([1], last_page=15)) == 15                       # format actuel
    assert ef._last_page(_ef_page([1], last_page=17, link="/search/index/page/{p}")) == 17  # ancien
    assert ef._last_page(BeautifulSoup("<html></html>", "html.parser")) == 1
    assert ef.EF_PAGE_URL.format(page=2).endswith("/search/list/page-2")


def test_bm_met_a_jour_les_dates_limites_republiees():
    # La Banque mondiale republie un avis sous le même identifiant avec une date
    # limite repoussée : la collecte doit écraser l'ancienne date (refresh=True).
    import collector
    assert collector.SOURCES["bm"][3] is True
