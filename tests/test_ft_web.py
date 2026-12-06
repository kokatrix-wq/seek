import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.connectors.base import ConnectorError, SearchScope
from backend.connectors.france_travail_web import FranceTravailWebConnector
from backend.connectors.france_travail_web_browser import BrowserSearch, search_radius
from backend.connectors.france_travail_web_parse import DETAIL_URL, detail_offer, dom_cards, iso_date, soup
from backend.connectors.france_travail_web_worker import collect_in_browser

FIXTURES = Path(__file__).parent / "fixtures" / "ft_web"


@pytest.fixture
def documents():
    return {
        file.stem: soup(file.read_text(encoding="utf-8-sig"))
        for file in FIXTURES.glob("*.html")
    }


@pytest.fixture
def card(documents):
    return dom_cards(documents["list"])["184ABCD"]


def test_list_and_dom_detail(card, documents):
    assert card.url == DETAIL_URL + "184ABCD"
    assert card.title == "Comptable général"
    assert card.company_name == "Société de test"
    assert card.contract_type == "CDI"
    assert card.location_city == "PARIS"
    offer = detail_offer(card, documents["detail_dom"])
    assert "préparation du bilan.\nCoordination des clôtures." in offer.description_full
    assert "2 ans" in offer.description_full
    assert offer.postal_code == "75019"
    assert offer.rome_code == "M1203"
    assert offer.working_time == "35H/semaine"
    assert (offer.salary_min, offer.salary_max) == (2300, 2700)


def test_job_posting_year_and_location(card, documents):
    offer = detail_offer(card, documents["detail_jsonld"])
    assert offer.title == "Comptable confirmé"
    assert offer.description_full == "Tenue des comptes.\nPréparer le bilan."
    assert offer.company_name == "Entreprise détaillée"
    assert offer.published_at == "2026-12-01"
    assert offer.postal_code == "75010"
    assert (offer.lat, offer.lon) == (48.87, 2.36)
    assert (offer.salary_min, offer.salary_max) == (2300, 2700)
    assert iso_date("Publié le 02 décembre 2026") == "2026-12-02"


def test_read_cards_prefers_json_and_keeps_dom_fallback(documents, card):
    search = Mock(spec=BrowserSearch)
    search.responses = [Mock()]
    search.responses[0].json.return_value = {"resultats": [
        {"id": card.external_id, "intitule": "Titre réseau"},
        {"id": "184EFGH", "intitule": "Autre offre"},
    ]}
    search.results = Mock()
    search.results.content.return_value = str(documents["list"])
    rows = BrowserSearch.read_cards(search)
    assert list(rows) == ["184ABCD", "184EFGH"]
    assert rows["184ABCD"].title == "Titre réseau"
    assert BrowserSearch.read_cards(search)["184ABCD"].title == card.title


def test_browser_stops_on_access_refusal():
    search = Mock(spec=BrowserSearch)
    search.block_status = 429
    page = Mock()
    with pytest.raises(ConnectorError, match="HTTP 429"):
        BrowserSearch.check_access(search, page)
    page.title.assert_not_called()


def request_for(*targets, max_details=1, max_offers=3):
    return {
        "scope": {
            "home": {"insee_code": "75056", "city": "Paris"},
            "radius_km": 64,
            "targets": list(targets),
        },
        "freshness_days": 14,
        "max_details": max_details,
        "max_offers_per_target": max_offers,
    }


def test_worker_pagination_cache_and_limits(card, monkeypatch):
    already_known = card.model_copy(update={"description_full": "Description sauvegardée"})
    second = card.model_copy(update={"external_id": "184EFGH"})
    third = card.model_copy(update={"external_id": "184IJKL"})
    search = Mock(spec=BrowserSearch)
    search.read_cards.side_effect = [
        {card.external_id: card}, {c.external_id: c for c in (card, second, third)},
        {card.external_id: card},
    ]
    search.next_button.return_value.count.side_effect = [1, 0, 0]
    search.full_offer.return_value = second.model_copy(update={"description_full": "Nouvelle description"})
    monkeypatch.setattr(
        "backend.connectors.france_travail_web_worker.known_offer",
        lambda key: already_known if key == card.external_id else None,
    )
    events = []
    collect_in_browser(
        search, request_for(
            {"title": "second", "priority_tier": 2},
            {"title": "premier", "priority_tier": 1},
        ), events.append,
    )
    first_call = search.enter_search.call_args_list[0]
    assert first_call.args == ("premier", {"insee_code": "75056", "city": "Paris"}, 70, 14)
    assert search_radius(71) == 80
    search.next_page.assert_called_once()
    search.full_offer.assert_called_once_with(second)
    assert [event["offer"]["description_full"] for event in events if "offer" in event] == [
        "Description sauvegardée", "Nouvelle description",
    ]
    assert any("limite" in event.get("warning", "") for event in events)


def test_connector_preserves_partial_offers(card, monkeypatch):
    async def worker(request, timeout):
        assert request["freshness_days"] == 7
        assert request["max_details"] == 5
        assert timeout == 30
        return [{"offer": card.model_dump()}, {"warning": "Collecte partielle"}]

    monkeypatch.setattr("backend.connectors.france_travail_web.run_worker", worker)
    connector = FranceTravailWebConnector(freshness_days=7, max_details=5, timeout=30)
    scope = SearchScope({"insee_code": "75056"}, 70, [{"title": "comptable"}])
    assert asyncio.run(connector.collect(scope)) == [card]
    assert connector.warnings == ["Collecte partielle"]
    assert not connector.exhaustive

def test_web_resumes_after_page_budget(store_db, card, monkeypatch):
    from backend.services.scan_journal import ScanJournal

    second = card.model_copy(update={"external_id": "184EFGH"})
    target = {"id": 7, "title": "comptable", "priority_tier": 1}
    request = request_for(target, max_details=1, max_offers=1)
    monkeypatch.setattr("backend.connectors.france_travail_web_worker.known_offer", lambda _: None)
    for run in (1, 2):
        journal = ScanJournal("test", "france_travail_web", run)
        request["journal"] = vars(journal)
        browser = Mock(spec=BrowserSearch)
        browser.read_cards.side_effect = [{card.external_id: card}, {second.external_id: second}]
        browser.next_button.return_value.count.side_effect = [1, 0]
        browser.full_offer.side_effect = lambda value: value
        events = []
        collect_in_browser(browser, request, events.append)
        offers = [event["offer"]["external_id"] for event in events if "offer" in event]
        assert offers == [card.external_id if run == 1 else second.external_id]
        if run == 1:
            from backend.database.db import connect
            with connect() as db:
                journal.mark(db, next(iter(journal.pending())), "confirmée")
    assert journal.page(7)[0] == {}
