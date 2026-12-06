import re
from urllib.parse import unquote, urlsplit

from backend.connectors.base import NormalizedOffer
from backend.database.db import connect

WEB_SOURCE = "france_travail_web"
FT_SOURCES = ("france_travail", WEB_SOURCE)
DETAIL_PATH = "/offres/recherche/detail/"
DETAIL_BASE = "https://candidat.francetravail.fr" + DETAIL_PATH
FT_HOSTS = {
    "candidat.francetravail.fr",
    "www.francetravail.fr",
    "francetravail.fr",
    "candidat.pole-emploi.fr",
    "www.pole-emploi.fr",
    "pole-emploi.fr",
}
OFFER_ID = re.compile(r"[a-zA-Z0-9]{1,32}")


def canonical_id(url: str) -> str | None:
    """Extract the France Travail identity from an official offer link."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        if parts.netloc:
            if (
                parts.scheme not in {"", "http", "https"}
                or parts.hostname not in FT_HOSTS
                or parts.username is not None
                or parts.port not in {None, 80, 443}
            ):
                return None
        elif parts.scheme:
            return None
    except ValueError:
        return None
    if not parts.path.startswith(DETAIL_PATH):
        return None
    external_id = unquote(parts.path[len(DETAIL_PATH) :].removesuffix("/"))
    return external_id.upper() if OFFER_ID.fullmatch(external_id) else None


def source_identity(source_name, external_id, url):
    if source_name in FT_SOURCES and external_id and OFFER_ID.fullmatch(external_id):
        return external_id.upper()
    return canonical_id(url)


def canonical_sources(db, external_id):
    rows = db.execute(
        """SELECT id, offer_id, source_name, external_id, url
           FROM offer_sources
           WHERE (source_name IN (?, ?) AND upper(external_id)=?)
              OR instr(url, ?) > 0
           ORDER BY id""",
        (*FT_SOURCES, external_id, DETAIL_PATH),
    )
    return [
        row
        for row in rows
        if source_identity(row["source_name"], row["external_id"], row["url"])
        == external_id
    ]


def known_offer(external_id: str) -> NormalizedOffer | None:
    """Reuse complete stored content, even when the offer was marked removed."""
    if not OFFER_ID.fullmatch(external_id):
        return None
    external_id = external_id.upper()
    fields = ("title", "company_name", "contract_type", "working_time", "remote_policy",
              "salary_min", "salary_max", "salary_raw", "location_city", "postal_code",
              "insee_code", "lat", "lon", "description_full", "rome_code", "published_at")
    with connect() as db:
        sources = canonical_sources(db, external_id)
        sources.sort(key=lambda row: row["source_name"] != WEB_SOURCE)
        for source in sources:
            row = db.execute(
                f"SELECT {','.join(fields)} FROM offers WHERE id=?",
                (source["offer_id"],),
            ).fetchone()
            if row and (row["description_full"] or "").strip():
                return NormalizedOffer(
                    source_name=WEB_SOURCE,
                    external_id=external_id,
                    url=DETAIL_BASE + external_id,
                    **{field: row[field] for field in fields if row[field] is not None},
                )
    return None
