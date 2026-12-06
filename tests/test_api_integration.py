from fastapi.testclient import TestClient

from backend.main import app


def test_local_workflow(store_db):
    with TestClient(app) as c:
        config = c.get("/api/settings").json()
        assert config["home_location"]["default_radius_km"] == 70
        assert (
            "test-secret"
            not in c.put(
                "/api/settings/llm_config", json={"api_key": "test-secret"}
            ).text
        )
        assert "test-secret" not in c.get("/api/settings").text
        offer = {
            "title": "Technicien réseau",
            "company_name": "Atelier Seine",
            "location_city": "Paris",
            "contract_type": "CDI",
            "text": "Maintenance des routeurs industriels.",
        }
        r = c.post("/api/offers/import-text", json=offer)
        assert r.status_code == 200, r.text
        id = r.json()["id"]
        assert c.patch(f"/api/offers/{id}", json={"is_favorite": True}).is_success
        assert (
            c.get(
                "/api/offers",
                params={
                    "q": "routeurs",
                    "contract_type": "CDI",
                    "favorites_only": True,
                },
            ).json()["total"]
            == 1
        )
        assert (
            c.get(
                "/api/offers", params={"q": "routeurs", "contract_type": "CDD"}
            ).json()["total"]
            == 0
        )
        assert (
            c.post(f"/api/applications/{id}", json={}).json()["status"] == "shortlisted"
        )
        result = c.patch(
            f"/api/applications/{id}",
            json={"status": "applied", "notes": "Dossier transmis."},
        ).json()
        assert (
            result["history"][-1]["status"] == "applied"
        )
        assert c.get("/api/applications/stats").json()["applied"] == 1
        ext = {"Origin": "moz-extension://abcd-1234"}
        assert (
            c.options("/api/offers/import-extension", headers=ext).headers[
                "access-control-allow-origin"
            ]
            == ext["Origin"]
        )
        captured = c.post(
            "/api/offers/import-extension",
            json={**offer, "url": "https://example.org/offres/1"},
            headers=ext,
        )
        assert captured.is_success and captured.json()["duplicate"]
        assert c.get("/api/settings/backup", headers=ext).status_code == 403
        assert c.get("/api/settings/backup").content.startswith(b"SQLite format 3")
