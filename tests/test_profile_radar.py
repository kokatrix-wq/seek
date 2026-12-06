from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend.database.db import connect
from backend.main import app


def test_target_edits_refresh_priority_filters(store_db):
    with TestClient(app) as client:
        with connect() as db:
            db.execute("INSERT INTO offers(title) VALUES ('Responsable logistique')")
        job = client.post("/api/jobs/custom", json={"title": "Responsable logistique"}).json()
        def count(**filters):
            return client.get("/api/offers", params=filters).json()["total"]
        assert count(priority_tier=2) == count(max_priority_tier=2) == 1
        client.patch(f"/api/jobs/{job['id']}", json={"priority_tier": 1})
        assert count(priority_tier=2) == 0
        assert count(priority_tier=1) == 1
        client.patch(f"/api/jobs/{job['id']}", json={"is_selected": False})
        assert count(max_priority_tier=2) == 0


def test_profile_actions_display_progress_until_response(store_db):
    pending = []
    with TestClient(app) as client, sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        def serve(route):
            if route.request.method == "POST":
                pending.append(route)
                return
            response = client.get(urlsplit(route.request.url).path)
            route.fulfill(status=response.status_code, body=response.content,
                          content_type=response.headers.get("content-type", "text/plain"))
        page.route("**/*", serve)
        for view, selector in [("jobs", "[data-discover]"), ("studio", "#extract")]:
            page.goto("http://127.0.0.1:8765/#" + view)
            button = page.locator(selector)
            with page.expect_request(lambda request: request.method == "POST"):
                button.click()
            progress = page.locator("progress:not([value])")
            progress.wait_for()
            assert button.is_disabled()
            status = page.locator(".heading h1 + .operation-status")
            assert status.locator("progress").is_visible()
            assert progress.evaluate("el => getComputedStyle(el).animationName") == "seek-loading"
            title = page.locator("h1").bounding_box()
            assert title["x"] + title["width"] <= progress.bounding_box()["x"]
            pending.pop().fulfill(status=502, json={"detail": "Service indisponible"})
            progress.wait_for(state="detached")
            assert status.inner_text() == "Échec · Service indisponible"
            assert button.is_enabled()
            with page.expect_request(lambda request: request.method == "POST"):
                button.click()
            progress.wait_for()
            pending.pop().fulfill(json=[] if view == "jobs" else {"profile": {}})
            progress.wait_for(state="detached")
            assert status.get_attribute("data-state") == "success"
            assert ("Analyse terminée" if view == "jobs" else "Profil fusionné et audité") in status.inner_text()
        browser.close()
