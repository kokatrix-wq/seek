import re
from random import uniform
from urllib.parse import urlencode, urlsplit

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from .base import ConnectorError
from .france_travail_web_parse import SEARCH_URL, detail_offer, dom_cards, folded, json_cards, soup

RESULT = 'li[data-id-offre], a[href*="/offres/recherche/detail/"]'
NEXT = (
    'a[href*="afficherplusderesultats"], a[rel="next"], '
    'button:has-text("Afficher plus d\'offres"), button:has-text("offres suivantes")'
)
DESCRIPTION = '[data-cy="descriptif"], [itemprop="description"], .offer-detail-description'
JOB_POSTING_SCRIPT = 'script[type="application/ld+json"]:has-text("JobPosting")'
NO_RESULTS = re.compile(r"aucune offre|pas d.offres? correspondant|\b0 offres?\b")
BLOCKED = {401, 403, 429, 503}
RADII = (0, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100)


def search_radius(radius_km):
    return next((palier for palier in RADII if palier >= radius_km), RADII[-1])


def blocked(status):
    return ConnectorError(
        f"France Travail (Web) a bloqué ou limité l’accès (HTTP {status}). Collecte arrêtée."
    )


class BrowserSearch:
    def __init__(self, browser):
        context = browser.new_context(
            locale="fr-FR", timezone_id="Europe/Paris",
            viewport={"width": 1366, "height": 768},
        )
        self.results = context.new_page()
        self.detail = context.new_page()
        self.loaded = False
        self.responses = []
        self.block_status = None
        for page in (self.results, self.detail):
            page.set_default_timeout(10000)
            page.on("response", self.on_response)

    def on_response(self, response):
        address = urlsplit(response.url)
        path = address.path
        if address.hostname != "candidat.francetravail.fr":
            return
        kind = response.request.resource_type
        relevant = (
            kind == "document" or path.startswith("/api-descriptifoffre/offre/")
            or path.startswith("/offres/recherche") and "blocentreprisesquirecrutent" not in path
        )
        if relevant and response.status in BLOCKED:
            self.block_status = response.status
            self.retry_after = response.headers.get("retry-after")
        if (
            kind in ("xhr", "fetch") and path.startswith("/offres/recherche")
            and "blocentreprisesquirecrutent" not in path
            and "json" in response.headers.get("content-type", "")
            and response.ok
        ):
            self.responses.append(response)

    def check_access(self, page):
        if self.block_status:
            raise blocked(self.block_status)
        title = folded(page.title())
        if (
            re.search(r"captcha|just a moment|access denied|acces refuse|verification de securite", title)
            or re.search(r"/(?:captcha|challenge)(?:/|$)", urlsplit(page.url).path, re.I)
            or page.locator(
                'iframe[src*="/captcha"]:visible, #captcha:visible, '
                '#challenge-form:visible, iframe[title*="challenge" i]:visible'
            ).count()
            or page.get_by_text(
                re.compile(r"^vérifiez que vous êtes humain|^accès (?:refusé|interdit)$", re.I)
            ).first.is_visible()
        ):
            raise ConnectorError(
                "France Travail (Web) affiche un CAPTCHA ou une vérification d’accès. Collecte arrêtée."
            )

    def pace(self, page):
        if self.loaded:
            page.wait_for_timeout(uniform(1000, 2200))
            self.check_access(page)
        self.loaded = True

    def reject_cookies(self, page):
        button = page.get_by_role(
            "button", name=re.compile(r"continuer sans accepter|tout refuser|refuser les cookies", re.I)
        ).first
        if button.is_visible():
            button.click(timeout=2000)

    def visit(self, page, url):
        self.pace(page)
        response = page.goto(url, wait_until="domcontentloaded")
        self.check_access(page)
        self.reject_cookies(page)
        if response is None:
            raise ConnectorError("France Travail (Web) n’a pas renvoyé de page.")
        return response.status

    def check_filters(self, params):
        form = soup(self.results.content())
        for key, value in params.items():
            field = form.select_one(f'input[name="{key}"][type="hidden"]')
            if field is None:
                return False
            actual = field.get("value", "")
            if key == "motsCles":
                actual = re.sub(r"['’\s]+", " ", actual).strip()
                value = re.sub(r"['’\s]+", " ", value).strip()
            if actual != str(value):
                return False
        return True

    def apply_form(self, params, city):
        page = self.results
        keyword = page.locator("#idmotsCles-selectized")
        location = page.locator("#idlieux-selectized")
        if not keyword.count() or not location.count():
            raise ConnectorError("Le formulaire de recherche France Travail (Web) a changé.")
        for item, name in ((keyword, "motsCles"), (location, "lieux")):
            selected = page.locator(f"#id{name} option:checked").first
            if selected.count() and selected.get_attribute("value") == str(params[name]):
                continue
            if selected.count():
                page.locator(f'#id{name} + .selectize-control button').first.click()
            if name == "motsCles":
                item.fill(params[name])
                item.press("Enter")
            else:
                item.fill(city or params[name])
                page.locator(
                    f'.selectize-dropdown [data-value="{params[name]}"]:visible'
                ).first.click()
        page.locator("#idrayon").select_option(str(params["rayon"]))
        self.pace(page)
        self.reject_cookies(page)
        page.locator("#btnSubmitRechercheForm").click()
        page.wait_for_load_state("domcontentloaded")
        self.check_access(page)
        date_filter = page.locator(f'input[name="emissionRadioGroup"][value="{params["emission"]}"]')
        if not date_filter.is_checked():
            page.locator("#filter-date-creation").click()
            self.pace(page)
            page.locator(f'label[for="{date_filter.get_attribute("id")}"]').click()
            page.wait_for_load_state("domcontentloaded")
            self.check_access(page)
        if not self.check_filters(params):
            raise ConnectorError("France Travail (Web) n’a pas appliqué les filtres demandés.")

    def enter_search(self, keyword, home, radius, freshness):
        self.responses.clear()
        params = dict(motsCles=keyword, lieux=home["insee_code"], rayon=radius, emission=freshness)
        status = self.visit(self.results, SEARCH_URL + "?" + urlencode(params))
        if status >= 400:
            raise ConnectorError(f"Recherche France Travail (Web) indisponible (HTTP {status}).")
        if not self.check_filters(params):
            self.apply_form(params, home.get("city"))

    def read_cards(self):
        page = self.results
        offers = {}
        for response in self.responses:
            try:
                offers.update(json_cards(response.json()))
            except (ValueError, PlaywrightError):
                continue
        self.responses.clear()
        document = soup(page.content())
        for external_id, card in dom_cards(document).items():
            offers.setdefault(external_id, card)
        if not offers and not NO_RESULTS.search(folded(document.get_text(" ", strip=True))):
            self.check_access(page)
            raise ConnectorError("La liste d’offres France Travail (Web) est introuvable.")
        return offers

    def next_button(self):
        return self.results.locator(f":is({NEXT}):visible").last

    def next_page(self, button):
        page = self.results
        previous = page.locator(RESULT).evaluate_all(
            "(elements) => elements.map(e => e.getAttribute('data-id-offre') || e.getAttribute('href'))"
        )
        self.pace(page)
        self.reject_cookies(page)
        button.click()
        try:
            page.wait_for_function(
                """({selector, previous}) => {
                    const old = new Set(previous);
                    return [...document.querySelectorAll(selector)].some(
                        e => !old.has(e.getAttribute('data-id-offre') || e.getAttribute('href'))
                    );
                }""",
                arg={"selector": RESULT, "previous": previous},
            )
        except PlaywrightTimeout:
            self.check_access(page)
            raise ConnectorError("La pagination France Travail (Web) ne renvoie plus d’offres.") from None
        self.check_access(page)

    def full_offer(self, card):
        self.expired = False
        page = self.detail
        status = self.visit(page, card.url)
        if status in (404, 410):
            self.expired = True
            return None
        if status >= 400:
            raise ConnectorError(f"Une fiche France Travail (Web) est indisponible (HTTP {status}).")
        try:
            page.locator(f"{DESCRIPTION}, {JOB_POSTING_SCRIPT}").first.wait_for(
                state="attached", timeout=8000
            )
        except PlaywrightTimeout:
            self.check_access(page)
        self.check_access(page)
        # Current detail cards render inside a web component's shadow DOM.
        live_detail = page.locator(".offer-detail").first
        fragment = live_detail.evaluate("(element) => element.outerHTML") if live_detail.count() else ""
        document = soup(page.content() + fragment)
        if re.search(r"cette offre (?:n.est plus disponible|a expiré|a été pourvue)",document.get_text(" ",strip=True),re.I):
            self.expired = True
            return None
        return detail_offer(card, document)

