import re
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from .base import ConnectorError
from .france_travail_web_parse import description_text, iso_date, salary_fields, soup, structured_offer


def identity(site, url):
    p = urlsplit(url)
    if p.scheme != "https" or p.username or p.password or p.port not in (443, None):
        return None
    if (
        site == "indeed"
        and p.hostname in {"fr.indeed.com", "www.indeed.com"}
        and p.path == "/viewjob"
    ):
        return next(iter(parse_qs(p.query).get("jk", [])), None)
    patterns = {
        "hellowork": ("www.hellowork.com", r"/fr-fr/emplois/(\d+)\.html"),
        "linkedin": ("www.linkedin.com", r"/jobs/view/(?:[^/]*-)?(\d+)/?"),
    }
    if site in patterns:
        host, path = patterns[site]
        m = re.fullmatch(path, p.path)
        if m and p.hostname in {
            host,
            "fr.linkedin.com" if site == "linkedin" else host,
        }:
            return m[1]


class ListingBlocked(ConnectorError):
    def __init__(self, source, response):
        super().__init__(f"{source} refuse la vérification des fiches (HTTP {response.status_code}).")
        self.retry_after = response.headers.get("Retry-After")


async def validate_listing(client, offer):
    return await listing_state(client, offer) == "confirmée"


async def listing_state(client, offer):
    key = identity(offer.source_name, offer.url)
    if not key:
        return "à vérifier"
    response = await client.get(offer.url)
    for _ in range(2):
        if not response.is_redirect:
            break
        url = str(response.url.join(response.headers.get("location", "")))
        if identity(offer.source_name, url) != key:
            return "à vérifier"
        response = await client.get(url)
    if response.status_code in {403, 429}:
        raise ListingBlocked(offer.source_name, response)
    if response.status_code in {404, 410}:
        return "expirée"
    if response.status_code != 200:
        return "à vérifier"
    page = soup(response.text)
    posting = structured_offer(page)
    canonical = page.select_one('link[rel="canonical"][href]')
    for candidate in (canonical.get("href") if canonical else None, posting.get("url")):
        if (
            candidate
            and identity(offer.source_name, str(response.url.join(candidate))) != key
        ):
            return "à vérifier"
    if not posting:
        # La page publique LinkedIn porte parfois l’identité dans <code>
        # et le bouton de candidature dans l’en-tête, sans JSON-LD.
        marker = page.select_one("code#decoratedJobPostingId")
        if not (
            offer.source_name == "linkedin"
            and marker
            and re.fullmatch(
                r'\s*<!--\s*"?' + re.escape(key) + r'"?\s*-->\s*',
                marker.decode_contents(),
            )
            and page.select_one(".top-card-layout__cta--primary:not([disabled])")
        ):
            return "à vérifier"
        location = page.select_one(".topcard__flavor--bullet")
        if location:
            offer.location_city = (
                location.get_text(" ", strip=True).split(",")[0].strip()
            )
    if posting.get("validThrough"):
        try:
            expiry = datetime.fromisoformat(
                posting["validThrough"].replace("Z", "+00:00")
            )
            if expiry.replace(tzinfo=expiry.tzinfo or UTC) <= datetime.now(UTC):
                return "expirée"
        except ValueError:
            return "à vérifier"
    if re.search(
        r"n.accepte plus de candidatures|no longer accepting applications|cette offre a expiré|this job has expired",
        page.get_text(" ", strip=True),
        re.I,
    ):
        return "expirée"
    if not any(
        re.match(r"^(postuler|apply|candidater)\b", el.get_text(" ", strip=True), re.I)
        for el in page.select("a,button:not([disabled])")
    ):
        return "à vérifier"
    place = posting.get("jobLocation")
    if isinstance(place, dict):
        address = place.get("address") or {}
        if isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            if country and country.casefold() not in {"fr", "france", "fra"}:
                return "pays exclu"
            offer.location_city = address.get("addressLocality") or offer.location_city
            offer.postal_code = address.get("postalCode") or offer.postal_code
    description = posting.get("description")
    if not description:
        fragment = page.select_one(".show-more-less-html__markup, #jobDescriptionText, [itemprop=description]")
        description = str(fragment) if fragment else None
    if isinstance(description, str) and description:
        offer.description_full = description_text(description) or offer.description_full
    if isinstance(posting.get("datePosted"), str):
        offer.published_at = iso_date(posting["datePosted"]) or offer.published_at
    contract = posting.get("employmentType")
    if contract and not offer.contract_type:
        offer.contract_type = " / ".join(map(str, contract)) if isinstance(contract,list) else str(contract)
    if posting.get("baseSalary") and not offer.salary_raw:
        raw, low, high = salary_fields(posting, page)
        offer.salary_raw = raw
        try:
            offer.salary_min = float(low) if low is not None else None
            offer.salary_max = float(high) if high is not None else None
        except (ValueError,TypeError):
            pass
    return "confirmée"
