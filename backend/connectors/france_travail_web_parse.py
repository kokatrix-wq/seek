import json
import re
import unicodedata
from datetime import date, datetime, timedelta
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from bs4.element import NavigableString

from backend.services.ft_identity import canonical_id

from .base import NormalizedOffer

ORIGIN = "https://candidat.francetravail.fr"
SEARCH_URL = ORIGIN + "/offres/recherche"
DETAIL_URL = SEARCH_URL + "/detail/"
SOURCE = "france_travail_web"

MONTHS = (
    "janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet",
    "aout", "septembre", "octobre", "novembre", "decembre",
)


def soup(html):
    return BeautifulSoup(html, "html.parser")


def folded(text):
    return "".join(
        char for char in unicodedata.normalize("NFD", text.casefold())
        if not unicodedata.combining(char)
    )


def content(doc, selector, separator=" "):
    element = doc.select_one(selector)
    return element.get_text(separator, strip=True) if element else ""


def iso_date(value, today=None):
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        pass

    today = today or datetime.now(ZoneInfo("Europe/Paris")).date()
    value = folded(value)
    if "aujourd'hui" in value or "aujourd’hui" in value:
        return today.isoformat()
    if "hier" in value:
        return (today - timedelta(days=1)).isoformat()
    relative = re.search(r"il y a (\d+) jours?", value)
    if relative:
        return (today - timedelta(days=int(relative[1]))).isoformat()
    absolute = re.search(r"(\d{1,2})\s+([a-z]+)\s+(\d{4})", value)
    if absolute and absolute[2] in MONTHS:
        try:
            return date(int(absolute[3]), MONTHS.index(absolute[2]) + 1, int(absolute[1])).isoformat()
        except ValueError:
            pass
    return None


def city_fields(label):
    label = re.sub(r"\s+", " ", label).strip()
    prefix = re.match(r"^(\d{5}|\d{2,3}|2[AB])\s*-?\s+(.+)$", label, re.I)
    if prefix:
        return prefix[2], prefix[1] if len(prefix[1]) == 5 else ""
    return re.sub(r"\s+\((?:\d{2,3}|2[AB])\)$", "", label, flags=re.I), ""


def listing_row(url, title, *, company="", location="", contract="", published="", **fields):
    external_id = canonical_id(url)
    if not external_id or not title:
        return None
    city, postal = city_fields(location)
    return NormalizedOffer(
        source_name=SOURCE, external_id=external_id, url=DETAIL_URL + external_id,
        title=title, company_name=company, location_city=city,
        postal_code=fields.get("postal_code") or postal,
        insee_code=fields.get("insee_code") or "", contract_type=contract,
        published_at=iso_date(published),
    )


def dom_cards(document):
    rows = {}
    for link in document.select('a[href*="/offres/recherche/detail/"]'):
        card = link.find_parent("li", attrs={"data-id-offre": True}) or link
        title = content(card, ".media-heading-title, [data-intitule-offre], h2, h3")
        location = content(card, ".subtext > span")
        company = ""
        if subtext := card.select_one(".subtext"):
            company = " ".join(
                part.strip() for part in subtext.children if isinstance(part, NavigableString)
            ).strip().rstrip("-").strip()
        contract = card.select_one(".media-right .contrat, .contrat")
        contract_label = ""
        if contract:
            contract_label = " ".join(
                part.strip() for part in contract.children if isinstance(part, NavigableString)
            ).split(" - ")[0].strip()
        date_element = card.select_one("time[datetime]")
        row = listing_row(
            link["href"], title or link.get("aria-label", "") or link.get_text(" ", strip=True),
            company=company, location=location, contract=contract_label,
            published=date_element["datetime"] if date_element else content(card, "time, .date"),
        )
        if row:
            rows.setdefault(row.external_id, row)
    return rows


def json_cards(payload):
    rows = {}
    if isinstance(payload, list):
        candidates = payload
    elif isinstance(payload, dict):
        candidates = next(
            (payload[key] for key in ("resultats", "offres", "results") if isinstance(payload.get(key), list)),
            [],
        )
    else:
        return rows
    for item in candidates:
        if not isinstance(item, dict):
            continue
        place = item.get("lieuTravail") or {}
        company = item.get("entreprise") or {}
        href = item.get("detail_url") or item.get("detailUrl") or DETAIL_URL + str(item.get("id") or "")
        row = listing_row(
            href, item.get("intitule") or item.get("title") or "",
            company=company.get("nom", "") if isinstance(company, dict) else company,
            location=place.get("libelle", "") if isinstance(place, dict) else place,
            contract=item.get("typeContrat") or item.get("contract_type") or "",
            published=item.get("dateCreation") or item.get("published_at") or "",
            postal_code=place.get("codePostal") if isinstance(place, dict) else None,
            insee_code=place.get("commune") if isinstance(place, dict) else None,
        )
        if row:
            rows[row.external_id] = row
    return rows


def job_posting(node):
    if isinstance(node, dict):
        types = node.get("@type", [])
        if types == "JobPosting" or isinstance(types, list) and "JobPosting" in types:
            return node
        return job_posting(node.get("@graph"))
    if isinstance(node, list):
        for entry in node:
            if posting := job_posting(entry):
                return posting
    return {}


def structured_offer(document):
    for script in document.select('script[type="application/ld+json"]'):
        try:
            node = json.loads(script.get_text())
        except ValueError:
            continue
        if posting := job_posting(node):
            return posting
    return {}


def salary_fields(posting, document):
    base = posting.get("baseSalary") or {}
    amounts = base.get("value", {}) if isinstance(base, dict) else base
    if isinstance(amounts, dict):
        minimum = amounts.get("minValue", amounts.get("value"))
        maximum = amounts.get("maxValue", amounts.get("value"))
    else:
        minimum = maximum = amounts
    raw = content(document, '[data-cy="salaire"] p > span:last-child, [itemprop="baseSalary"]')
    if not raw and (minimum is not None or maximum is not None):
        values = [str(value) for value in (minimum, maximum) if value is not None]
        amount_text = " – ".join(dict.fromkeys(values))
        raw = " ".join(filter(None, [
            amount_text, base.get("currency") if isinstance(base, dict) else None,
            amounts.get("unitText") if isinstance(amounts, dict) else None,
        ]))
    if raw and minimum is None and maximum is None:
        text = re.split(r"\bsur\s+\d+\s+mois", raw, flags=re.I)[0].replace("\xa0", " ").replace("\u202f", " ")
        values = [
            float(value.replace(" ", "").replace(",", "."))
            for value in re.findall(r"(?<!\d)\d{1,3}(?: \d{3})+(?:[,.]\d+)?|\d+(?:[,.]\d+)?", text)[:2]
        ]
        minimum, maximum = min(values, default=None), max(values, default=None)
    return raw, minimum, maximum


def description_text(html):
    document = soup(html)
    for element in document.select("br"):
        element.replace_with("\n")
    for element in document.select("p, li"):
        element.append("\n")
    return document.get_text().strip()


def detail_offer(card, document):
    posting = structured_offer(document)
    description = description_text(posting.get("description") or "")
    description = description or description_text(
        str(document.select_one('[data-cy="descriptif"], [itemprop="description"], .offer-detail-description') or "")
    )
    if not description:
        return None

    experience = content(document, '[data-cy="experience"]')
    if experience and folded(experience) not in folded(description):
        description += f"\n\nExpérience demandée · {experience}"

    employer = posting.get("hiringOrganization") or {}
    employment = posting.get("employmentType") or ""
    if isinstance(employment, list):
        employment = " / ".join(employment)
    location = posting.get("jobLocation") or {}
    if isinstance(location, list):
        location = location[0] if location else {}
    addr = location.get("address") or {}
    geo = location.get("geo") or {}
    city, postal = city_fields(content(document, '[data-cy="lieuTravail"], [data-cy="lieuTravail_entete"]'))
    map_link = document.select_one('[data-cy="lieuTravail_mappy"]')
    if map_link:
        match = re.search(r"/plan/(\d{5})(?:\s|$)", unquote(urlsplit(map_link.get("href", "")).path))
        if match:
            postal = postal or match[1]
    raw, minimum, maximum = salary_fields(posting, document)
    rome = re.search(r"\b[A-Z]\d{4}\b", content(document, '[data-cy="appellationRome"]'))
    return NormalizedOffer.model_validate({
        **card.model_dump(),
        "title": posting.get("title") or content(document, '[data-cy="intituleOffre"], .offer-detail-title') or card.title,
        "description_full": description,
        "company_name": employer.get("name") or content(document, '[data-cy="nom-etablissement"], .offer-detail-company .emphasis') or card.company_name,
        "location_city": addr.get("addressLocality") or city or card.location_city,
        "postal_code": str(addr.get("postalCode") or postal or card.postal_code),
        "lat": geo.get("latitude"),
        "lon": geo.get("longitude"),
        "contract_type": card.contract_type or employment or content(document, '[data-cy="synthese-contrat"]').split(" - ")[0],
        "working_time": content(document, '[data-cy="condition-horaire"] ul'),
        "rome_code": rome[0] if rome else "",
        "published_at": iso_date(posting.get("datePosted")) or card.published_at
        or iso_date(content(document, '[data-cy="datePublication"]')),
        "salary_raw": raw,
        "salary_min": minimum,
        "salary_max": maximum,
    })
