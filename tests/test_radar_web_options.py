from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend.main import app
from backend.database.db import connect
from backend.routers import offers
from backend.routers.offers import SyncRequest


def test_radar_submits_web_options(store_db):
    requests = []
    with TestClient(app) as client, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()

        def serve(route):
            path = urlsplit(route.request.url).path
            if path == "/api/offers/sync" and route.request.method == "POST":
                requests.append(SyncRequest.model_validate(route.request.post_data_json))
                route.fulfill(json={"run_id": 1})
            elif path == "/api/offers/sync/1":
                route.fulfill(json={"status": "completed", "errors": []})
            else:
                response = client.get(route.request.url)
                route.fulfill(status=response.status_code, body=response.content,
                              content_type=response.headers.get("content-type", "text/plain"))

        page.route("**/*", serve)
        page.goto("http://127.0.0.1:8765/")
        page.get_by_role("button", name="Synchroniser les offres").click()
        dialog = page.get_by_role("dialog")
        selected = dialog.locator('input[name="source"]:checked').evaluate_all(
            "(inputs) => inputs.map(input => input.value)"
        )
        assert set(selected) == {"hellowork", "indeed", "linkedin", "france_travail_web"}
        dialog.get_by_text("Options France Travail (Web)").click()
        assert dialog.get_by_label("Publication depuis").input_value() == "14"
        assert dialog.get_by_label("Maximum de nouvelles fiches").input_value() == "80"
        dialog.get_by_label("Publication depuis").select_option("7")
        dialog.get_by_label("Maximum de nouvelles fiches").fill("5")
        dialog.get_by_role("button", name="Lancer la collecte").click()
        page.get_by_text("Collecte terminée", exact=False).wait_for()
        assert requests[0].freshness_days == 7
        assert requests[0].max_details == 5
        assert requests[0].connectors == selected
        browser.close()


def test_sync_routes_web_options_to_worker(store_db, monkeypatch):
    calls = []

    async def record(run, names, scope, freshness_days, max_details):
        calls.append((run, names, scope.radius_km, freshness_days, max_details))

    monkeypatch.setattr(offers, "synchronize", record)
    with TestClient(app) as client:
        with connect() as db:
            db.execute("INSERT INTO target_jobs(title, priority_tier) VALUES ('Comptable', 1)")
        assert client.put("/api/settings/home_location", json={"city": "Lille","lat":50.63,"lon":3.06}).is_success
        payload = {"connectors": ["france_travail_web"], "freshness_days": 7, "max_details": 5}
        assert client.post("/api/offers/sync", json={**payload, "max_details": 0}).status_code == 422
        assert client.post("/api/offers/sync", json={**payload, "freshness_days": 5}).status_code == 422
        response = client.post("/api/offers/sync", json=payload)
        assert response.status_code == 202
        assert calls == [(response.json()["run_id"], ["france_travail_web"], 70, 7, 5)]
