import json
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

from backend import config
from backend.database.db import connect
from backend.main import app
from backend.services.cv_engine import render_cv


def test_studio_library_and_followed_offers(store_db, monkeypatch):
    monkeypatch.setattr(config, "DATA", store_db)
    content = {
        "cv": {"name": "Camille", "title": "Technicien", "summary": "Maintenance"},
        "design": {
            "accent": "#123456",
            "key": "ondes",
            "motif_count": 1,
            "architecture": "B",
        },
    }
    original = render_cv(content["cv"], content["design"])
    with TestClient(app) as client, sync_playwright() as pw:
        with connect() as db:
            db.execute(
                "INSERT INTO offers(title,company_name,is_favorite,published_at) VALUES ('Poste test','Atelier',1,'2026-03-10')"
            )
            db.execute(
                "INSERT INTO applications(offer_id,status,applied_at) VALUES (1,'applied','2026-03-11')"
            )
            db.execute(
                """INSERT INTO generated_documents(doc_type,title,content_json,html_content)
                VALUES ('cv_master','Technicien',?,?)""",
                (json.dumps(content), original),
            )
        page = pw.chromium.launch().new_page()
        page.set_default_timeout(6000)

        def serve(route):
            req = route.request
            if urlsplit(req.url).path == "/api/cv/generate":
                return route.fulfill(json={"id": 1})
            r = client.request(
                req.method,
                req.url,
                content=req.post_data_buffer,
                headers={"content-type": req.headers.get("content-type", "")},
            )
            route.fulfill(
                status=r.status_code,
                body=r.content,
                content_type=r.headers.get("content-type", "text/plain"),
            )

        page.route("**/*", serve)
        page.goto("http://127.0.0.1:8765/#studio")
        page.locator("#editor").wait_for()
        assert page.locator("#preview").inner_html() == ""
        def graphic_options(container):
            return container.locator("select").evaluate_all("""selects =>
                Object.fromEntries(selects.map(s => [s.name, Array.from(s.options,
                    opt => [opt.value, opt.textContent])]))""")
        generator_options = graphic_options(page.locator("#generation"))
        assert len(generator_options["accent_color"]) >= 11
        assert page.locator('input[type=color]').count() == 0
        pending_reads = []
        page.route("**/api/test-read*", lambda route: pending_reads.append(route))
        page.evaluate("""async () => {
            const {api} = await import('/static/js/api.js');
            window.pendingReads = Promise.all([1,2,3].map(i=>api('/test-read'+i)));
        }""")
        page.wait_for_function("document.querySelectorAll('.operation-status[data-state=busy]').length === 3")
        assert page.locator(".operation-status:visible").count() == 1
        for route in pending_reads:
            route.fulfill(json={})
        page.evaluate("window.pendingReads")
        assert page.locator(".operation-status").count() == 0
        save = page.get_by_role("button", name="Sauvegarder", exact=True)
        assert save.is_disabled()
        page.get_by_role("button", name="Générer le CV A4").click()
        save.click()
        page.get_by_role("dialog").get_by_label("Nom du CV").fill("CV atelier")
        page.get_by_role("dialog").get_by_role("button", name="Sauvegarder").click()
        page.get_by_role("dialog").wait_for(state="hidden")
        page.get_by_role("link", name="CVthèque").click()
        page.get_by_role("button", name="CV atelier").wait_for()
        page.locator("#library-preview form").wait_for()
        library_options = graphic_options(page.locator("#library-preview form"))
        assert library_options["accent_color"].pop()[0] == "#123456"
        assert library_options == generator_options
        assert page.locator('input[type=color]').count() == 0
        page.get_by_label("Couleur d’accent").select_option(label="Terracotta")
        page.get_by_label("Motif métier").select_option("losanges")
        page.get_by_label("Décoration").select_option(label="En-tête et pied de page")
        page.locator("#library-preview [name=header_style]").select_option("editorial")
        page.wait_for_function(
            "document.querySelector('#library-preview iframe')?.srcdoc.includes('Georgia')"
        )
        page.get_by_role("button", name="Enregistrer", exact=True).click()
        page.wait_for_function(
            "document.querySelector('#library-preview iframe')?.src.endsWith('/2/html')"
        )
        assert client.get("/api/documents/1").json()["html_content"] == original
        version = client.get("/api/documents/2").json()
        assert version["accent_color"] == "#88442F"
        assert version["svg_motif_key"] == "losanges"
        assert version["content"]["design"]["motif_count"] == 2
        assert 'class="foot-motif"' in version["html_content"]
        page.get_by_role("link", name="Candidatures", exact=True).click()
        page.get_by_role("cell", name="Atelier", exact=True).wait_for()
        assert page.locator("#kpi, [data-layout]").count()==0
        assert page.get_by_role("button", name="Abandonner", exact=True).is_visible()
        assert "11 mars 2026" in page.locator("tbody").inner_text()
        page.get_by_role("link", name="Atelier dossier", exact=True).click()
        assert page.locator("[data-offer]").input_value() == "1"
        page.get_by_role("link", name="Radar d’offres").click()
        page.locator(".offer-marks [aria-label=Favori]").wait_for()
        assert page.locator(
            ".offer-marks [aria-label='Dans Candidatures']"
        ).is_visible()
        assert "10 mars 2026" in page.locator(".offer-row time").inner_text()
        page.get_by_role("link", name="Console", exact=True).click()
        page.locator(".log-line").first.wait_for()
        page.get_by_label("Filtrer les logs").fill("/cv-library")
        page.get_by_role("button", name="Filtrer", exact=True).click()
        page.wait_for_function("""() => [...document.querySelectorAll('.log-line span')]
            .length > 0 && [...document.querySelectorAll('.log-line span')]
            .every(el=>el.textContent.includes('/cv-library'))""")
        page.locator('[name=level]').select_option("erreur")
        page.get_by_label("Filtrer les logs").fill("test-direct")
        page.get_by_text("Aucun événement.",exact=True).wait_for()
        with connect() as db:
            db.execute("INSERT INTO activity_log(event,detail,level) VALUES('test-direct','Arrivée en direct','erreur')")
        page.get_by_text("Arrivée en direct",exact=True).wait_for(timeout=5000)


def test_radar_radius_priorities_and_live_withdrawal(store_db):
    with TestClient(app) as client, sync_playwright() as pw:
        with connect() as db:
            db.executemany("INSERT INTO offers(title,priority_tier) VALUES(?,?)",
                           [("Première piste", 1), ("Autre piste", 3)])
            db.executemany("INSERT INTO applications(offer_id) VALUES(?)", [(1,), (2,)])
            original_url = "https://example.org/offres/premiere-piste"
            db.executemany(
                "INSERT INTO offer_sources(offer_id,url,is_alive) VALUES(1,?,?)",
                [("https://example.org/ancienne", 0), ("javascript:void(0)", 1), (original_url, 1)],
            )
        context = pw.chromium.launch().new_context()
        def serve(route):
            req = route.request
            response = client.request(req.method, req.url, content=req.post_data_buffer,
                                      headers={"content-type": req.headers.get("content-type", "")})
            route.fulfill(status=response.status_code, body=response.content,
                          content_type=response.headers.get("content-type", "text/plain"))
        context.route("**/*", serve)
        radar, other = context.new_page(), context.new_page()
        base = "http://127.0.0.1:8765/"
        radar.goto(base + "#radar")
        other.goto(base + "#settings")
        field = other.get_by_label("Rayon par défaut (km)")
        assert field.input_value() == "70"
        radar.get_by_role("button", name="Modifier le rayon").click()
        dialog = radar.get_by_role("dialog")
        dialog.get_by_role("spinbutton").fill("64")
        dialog.get_by_role("button", name="Enregistrer").click()
        other.wait_for_function("document.querySelector('[name=default_radius_km]').value === '64'")
        field.fill("43")
        other.locator('[data-config="home_location"] button.primary').click()
        radar.get_by_text("43", exact=True).wait_for()
        assert client.get("/api/settings").json()["home_location"]["default_radius_km"] == 43
        radar.get_by_role("button", name="Synchroniser les offres").click()
        assert dialog.locator("[name=radius_km]").input_value() == "43"
        dialog.get_by_role("button", name="Fermer").click()
        assert radar.get_by_role("button", name="Priorités 1 et 2").count() == 0
        radar.get_by_role("button", name="Priorité 3", exact=True).click()
        radar.wait_for_function("document.querySelectorAll('.offer-row').length === 1")
        assert "Autre piste" in radar.locator(".offer-row").inner_text()

        radar.get_by_role("button", name="Filtres", exact=True).click()
        favorites = radar.get_by_label("Favoris uniquement")
        favorites.check()
        apply_filters = radar.get_by_role("button", name="Rafraîchir", exact=True)
        assert "primary" in apply_filters.get_attribute("class").split()
        favorites.uncheck()
        assert radar.get_by_role("button", name="Rechercher", exact=True).is_visible()
        favorites.check()
        radar.get_by_label("Trier par").select_option("published_at")
        assert "Autre piste" in radar.locator(".offer-row").inner_text()
        apply_filters.click()
        radar.locator("#advanced").wait_for(state="hidden")
        assert radar.locator(".offer-row").count() == 0
        assert radar.get_by_role("button", name="Rechercher", exact=True).is_visible()
        radar.get_by_role("button", name="Filtres", exact=True).click()
        assert favorites.is_checked()

        other.goto(base + "#dossier/1/cv")
        assert other.locator("[data-offer]").input_value() == "1"
        assert other.get_by_role("link", name="Voir l’offre originale").get_attribute("href") == original_url
        radar.goto(base + "#crm")
        row = radar.get_by_role("row").filter(has_text="Première piste")
        title_link = row.get_by_role("link", name="Première piste")
        assert title_link.get_attribute("href") == original_url
        assert title_link.get_attribute("target") == "_blank"
        row.get_by_role("button", name="Ouvrir").click()
        assert radar.get_by_role("dialog").get_by_role("link", name="Voir l’offre originale").get_attribute("href") == original_url
        radar.get_by_role("button", name="Fermer").click()
        row.get_by_role("button", name="Abandonner").click()
        radar.get_by_role("button", name="Confirmer l’abandon").click()
        row.wait_for(state="detached")
        other.wait_for_function("document.querySelector('[data-offer]')?.value === '2'")
        assert other.locator("[data-offer] option").all_text_contents() == ["Autre piste"]
        assert other.get_by_role("link", name="Voir l’offre originale").count() == 0
        radar.reload()
        radar.get_by_role("cell", name="Autre piste").wait_for()
        assert row.count() == 0
        assert client.get("/api/applications?active_only=true").json()[0]["offer_id"] == 2
