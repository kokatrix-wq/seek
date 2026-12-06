import asyncio
import hashlib
import json
import math

import pytest

from backend.connectors.base import ConnectorError, NormalizedOffer, SearchScope
from backend.connectors.manual_import import ImportRequest, ManualImportConnector
from backend.database import db
from backend.services import offer_sync
from backend.services.deduplicator import upsert
from backend.services.ft_identity import (
    DETAIL_BASE,
    WEB_SOURCE,
    canonical_id,
    known_offer,
)


def offer(external_id, source=WEB_SOURCE, **fields):
    values = {
        "title": f"Poste {external_id}",
        "description_full": "Description complète du poste.",
        "url": DETAIL_BASE + external_id,
        "lat": 0.0,
        "lon": 0.0,
    }
    return NormalizedOffer(
        source_name=source, external_id=external_id, **(values | fields)
    )


def test_canonical_identity():
    assert (
        canonical_id(DETAIL_BASE + "184abcd/?utm_source=extension#description")
        == "184ABCD"
    )
    assert canonical_id("/offres/recherche/detail/184ABCD") == "184ABCD"
    assert (
        canonical_id(
            "https://candidat.pole-emploi.fr/offres/recherche/detail/%3184abcd"
        )
        == "184ABCD"
    )
    assert canonical_id(DETAIL_BASE + "184ABCD/autre") is None
    assert (
        canonical_id(DETAIL_BASE.replace("francetravail.fr", "example.org") + "184ABCD")
        is None
    )
    assert canonical_id("https://example.org/?url=" + DETAIL_BASE + "184ABCD") is None


@pytest.mark.parametrize(
    "first,second",
    [
        ("extension", WEB_SOURCE),
        (WEB_SOURCE, "extension"),
        ("manual", WEB_SOURCE),
        (WEB_SOURCE, "manual"),
        ("france_travail", WEB_SOURCE),
        (WEB_SOURCE, "france_travail"),
        ("extension", "france_travail"),
        ("france_travail", "manual"),
    ],
)
def test_canonical_dedup_in_both_directions(store_db, first, second):
    canonical = "184ABCD"
    old_url = "https://candidat.pole-emploi.fr/offres/recherche/detail/184abcd?foo=bar"
    legacy_id = hashlib.sha256(old_url.encode()).hexdigest()
    samples = {
        "france_travail": offer(
            canonical, "france_travail", url="https://example.org/emploi/1"
        ),
        "extension": offer(legacy_id, "extension", url=old_url),
        "manual": asyncio.run(
            ManualImportConnector(
                ImportRequest(url=old_url, text="Annonce manuelle complète."), "text"
            ).collect()
        )[0],
        WEB_SOURCE: offer(canonical),
    }
    assert samples["manual"].external_id == canonical
    with db.connect() as conn:
        offer_id, event = upsert(conn, samples[first], {})
        assert event == "new"
    cached = known_offer("184abcd")
    assert cached.source_name == WEB_SOURCE
    assert cached.external_id == canonical
    assert cached.url == DETAIL_BASE + canonical
    assert cached.description_full == samples[first].description_full
    with db.connect() as conn:
        assert upsert(conn, samples[second], {}) == (offer_id, "seen")
        assert conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM offer_sources").fetchone()[0] == 2


def test_new_extension_import_reuses_existing_hashed_source(store_db):
    canonical = "184ABCD"
    old_url = DETAIL_BASE + canonical + "?ancien=1"
    legacy_id = hashlib.sha256(old_url.encode()).hexdigest()
    legacy = offer(legacy_id, "extension", url=old_url, description_full=" ")
    with db.connect() as conn:
        offer_id, _ = upsert(conn, legacy, {})
    assert known_offer(canonical) is None
    imported = asyncio.run(
        ManualImportConnector(
            ImportRequest(
                url=DETAIL_BASE + canonical + "?nouveau=1", text="Offre complète."
            ),
            "extension",
        ).collect()
    )[0]
    with db.connect() as conn:
        assert upsert(conn, imported, {}) == (offer_id, "seen")
        sources = conn.execute("SELECT external_id, url FROM offer_sources").fetchall()
        assert [tuple(row) for row in sources] == [(legacy_id, imported.url)]
    assert known_offer(canonical).description_full == imported.description_full


def run_sync(scope, names=(WEB_SOURCE,), **options):
    with db.connect() as conn:
        run_id = conn.execute(
            "INSERT INTO sync_runs(status) VALUES('running')"
        ).lastrowid
    asyncio.run(offer_sync.synchronize(run_id, names, scope, **options))
    with db.connect() as conn:
        return dict(
            conn.execute("SELECT * FROM sync_runs WHERE id=?", (run_id,)).fetchone()
        )


@pytest.fixture
def offline_geo(monkeypatch):
    async def no_route(*args):
        return None

    async def no_lookup(query, **kwargs):
        pytest.fail(f"Géocodage non prévu pour {query}")

    monkeypatch.setattr(offer_sync, "route_minutes", no_route)
    monkeypatch.setattr(offer_sync, "autocomplete", no_lookup)


def test_web_sync_filters_exact_radius_and_respects_priority(
    store_db, offline_geo, monkeypatch
):
    with db.connect() as conn:
        targets = [
            dict(row)
            for row in conn.execute(
                """INSERT INTO target_jobs(rome_code,title,priority_tier)
                   VALUES('N1101','Agent logistique',3), ('N1101','Agent logistique',1)
                   RETURNING id,rome_code,title,priority_tier"""
            )
        ]
    scope = SearchScope({"lat": 0.0, "lon": 0.0}, 70, targets)

    async def lookup(query, *, municipality):
        assert municipality
        assert query == "62000 Arras"
        return [
            {"city": "Autre commune", "postal_code": "62000", "lat": 0.0, "lon": 1.0},
            {"city": "Arras", "postal_code": "62000", "lat": 0.0, "lon": 0.5},
        ]

    class Web:
        async def collect(self, collection_scope):
            assert [target["priority_tier"] for target in collection_scope.targets] == [
                1,
                3,
            ]
            return [
                offer(
                    "IN",
                    rome_code="N1101",
                    lat=None,
                    lon=None,
                    location_city="Arras",
                    postal_code="62000",
                ),
                offer("BOUNDARY", lon=math.degrees(70 / 6371)),
                offer("OUT", lon=math.degrees(70.001 / 6371)),
                offer("UNKNOWN", lat=None),
            ]

    def create(freshness_days, max_details):
        assert (freshness_days, max_details) == (7, 42)
        return Web()

    monkeypatch.setattr(offer_sync, "autocomplete", lookup)
    monkeypatch.setattr(offer_sync, "web_connector", create)
    run = run_sync(scope, freshness_days=7, max_details=42)
    assert run["status"] == "partial"
    assert run["new_count"] == 2
    assert "coordonnées" in json.loads(run["errors_json"])[0]
    with db.connect() as conn:
        row = conn.execute(
            "SELECT title, priority_tier, matched_target_job_id FROM offers WHERE title='Poste IN'"
        ).fetchone()
        assert tuple(row) == ("Poste IN", 1, targets[1]["id"])
        assert (
            conn.execute(
                "SELECT distance_km FROM offers WHERE title='Poste BOUNDARY'"
            ).fetchone()[0]
            == 70
        )


@pytest.mark.parametrize(
    "city,postal,parent_code,borough,borough_code",
    [
        ("PARIS", "75019", "75056", "Paris 19e Arrondissement", "75119"),
        ("Lyon", "69003", "69123", "Lyon 3e Arrondissement", "69383"),
        ("Marseille", "13008", "13055", "Marseille 8e Arrondissement", "13208"),
    ],
)
@pytest.mark.parametrize("with_parent_insee", [False, True])
def test_web_geocodes_arrondissement_from_parent_city_and_postal_code(
    store_db,
    offline_geo,
    monkeypatch,
    city,
    postal,
    parent_code,
    borough,
    borough_code,
    with_parent_insee,
):
    async def lookup(query, *, municipality):
        assert municipality
        assert query == f"{postal} {city}"
        return [
            {
                "city": city.title(),
                "postal_code": postal[:2] + "001",
                "insee_code": parent_code,
                "lat": 48.0,
                "lon": 2.0,
            },
            {
                "city": borough,
                "postal_code": postal,
                "insee_code": borough_code,
                "lat": 48.1,
                "lon": 2.1,
            },
        ]

    sample = offer(
        "217DVBQ",
        lat=None,
        lon=None,
        location_city=city,
        postal_code=postal,
        insee_code=parent_code if with_parent_insee else "",
    )
    scope = SearchScope({"lat": 48.1, "lon": 2.1}, 1, [])
    warnings = []
    monkeypatch.setattr(offer_sync, "autocomplete", lookup)
    prepared = asyncio.run(
        offer_sync.prepare([sample], scope, strict_radius=True, warnings=warnings)
    )
    assert not warnings
    [(located, details)] = prepared
    assert (located.lat, located.lon) == (48.1, 2.1)
    assert details["distance_km"] == 0


def test_arrondissement_requires_same_parent_city_and_postal_code():
    sample = offer("217DVBQ", location_city="PARIS", postal_code="75019")
    places = [
        {
            "city": "Lyon 3e Arrondissement",
            "postal_code": "75019",
            "lat": 45.0,
            "lon": 4.0,
        },
        {
            "city": "Paris 18e Arrondissement",
            "postal_code": "75018",
            "lat": 48.0,
            "lon": 2.0,
        },
    ]
    assert offer_sync.matching_municipality(places, sample) is None


def test_web_sync_reuses_description_and_records_seen_and_reposted(
    store_db, offline_geo, monkeypatch
):
    sample = offer("184ABCD")
    detail_calls = 0

    class Web:
        async def collect(self, scope):
            nonlocal detail_calls
            cached = known_offer(sample.external_id)
            if cached:
                return [cached]
            detail_calls += 1
            return [sample]

    def reset_sighting(sql):
        with db.connect() as conn:
            conn.execute(sql)
            conn.execute("UPDATE offer_sources SET last_seen_at='2000-01-01'")

    monkeypatch.setattr(offer_sync, "web_connector", lambda *_: Web())
    scope = SearchScope({"lat": 0.0, "lon": 0.0}, 70, [])
    assert run_sync(scope)["new_count"] == 1
    reset_sighting("UPDATE offers SET last_seen_at='2000-01-01', is_favorite=1")
    assert run_sync(scope)["updated_count"] == 1
    reset_sighting(
        "UPDATE offers SET status='removed', removed_at=CURRENT_TIMESTAMP, last_seen_at='2000-01-01'"
    )
    assert run_sync(scope)["reposted_count"] == 1
    assert detail_calls == 1
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status, repost_count, last_seen_at, removed_at, is_favorite FROM offers"
        ).fetchone()
        assert tuple(row)[:2] == ("reposted", 1)
        assert row["last_seen_at"] > "2000-01-01"
        assert row["removed_at"] is None
        assert row["is_favorite"] == 1
        assert (
            conn.execute("SELECT last_seen_at FROM offer_sources").fetchone()[0]
            > "2000-01-01"
        )
        assert [
            row[0]
            for row in conn.execute(
                "SELECT event_type FROM offer_sightings ORDER BY id"
            )
        ] == ["new", "seen", "reposted"]


@pytest.mark.parametrize("raises", [False, True])
def test_web_failure_keeps_offers_and_runs_other_connectors(
    store_db, offline_geo, monkeypatch, raises
):
    scope = SearchScope({"lat": 0.0, "lon": 0.0}, 70, [])
    with db.connect() as conn:
        upsert(conn, offer("OLD"), {}, scope_key=offer_sync.scope_key(scope))

    class Web:
        exhaustive = True
        warnings = ("Collecte Web interrompue après une page.",)

        async def collect(self, scope):
            if raises:
                raise ConnectorError("France Travail Web indisponible.")
            return [offer("FIRST")]

        async def check_offer_alive(self, external_id):
            pytest.fail("L'absence d'une offre des résultats Web ne suffit pas.")

    class JobSpy:
        exhaustive = False

        async def collect(self, scope):
            return [offer("JOB", "hellowork"),offer("UNCERTAIN","hellowork",lat=None)]

    monkeypatch.setattr(offer_sync, "web_connector", lambda *_: Web())
    monkeypatch.setattr(offer_sync, "JobSpyConnector", lambda _: JobSpy())
    run = run_sync(scope, [WEB_SOURCE, "hellowork"])
    assert run["status"] == "partial"
    assert run["progress"] == 100
    assert run["removed_count"] == 0
    assert run["new_count"] == (1 if raises else 2)
    assert "Web" in json.loads(run["errors_json"])[0]
    with db.connect() as conn:
        assert (
            conn.execute(
                "SELECT status FROM offers WHERE title='Poste OLD'"
            ).fetchone()[0]
            == "active"
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM offer_sources WHERE source_name='hellowork'"
            ).fetchone()[0]
            == 1
        )
