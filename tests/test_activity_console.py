from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend.main import app
from backend.services.cover_letter_engine import render_letter


def test_console_records_requests_without_payloads(store_db):
    with TestClient(app) as client:
        response = client.put("/api/settings/llm_config", json={"api_key": "test-key-not-for-logs"})
        assert response.is_success
        client.get("/api/documents/99999")
        rows = client.get("/api/console").json()
        assert "test-key-not-for-logs" not in str(rows)
        assert any(row["event"].startswith("PUT ") and row["detail"] == "En cours" for row in rows)
        assert any(row["level"] == "erreur" and "404" in row["detail"] for row in rows)
        older = client.get("/api/console", params={"before": rows[1]["id"]}).json()
        assert older == rows[2:]


def test_letter_density_can_increase_after_automatic_fit():
    html = render_letter({
        "design": {"architecture": "B", "accent": "#123456", "key": "logistique", "motif_count": 0},
        "header": {"name": "Camille", "title": "Logistique", "contact": "Paris"},
        "subject": "Candidature", "paragraphs": ["Expérience en logistique. " * 18] * 3,
    })
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(html)
        page.wait_for_function("document.documentElement.dataset.autofitDone")
        initial = int(page.locator("html").get_attribute("data-fill-ratio"))
        page.get_by_role("button", name="Aérer").click()
        page.wait_for_function("n => Number(document.documentElement.dataset.fillRatio) > n", arg=initial)
        assert page.locator("html").get_attribute("data-overflow") == "0"
        page.get_by_role("button", name="Condenser").click()
        page.wait_for_function("n => Number(document.documentElement.dataset.fillRatio) === n", arg=initial)
        browser.close()
