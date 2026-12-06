import asyncio
import json
import httpx
import pytest
from backend.connectors.base import ConnectorError
from backend.connectors.active_listing import validate_listing

from fastapi.testclient import TestClient

from backend.connectors.base import NormalizedOffer, SearchScope
from backend.database.db import connect
from backend.main import app
from backend.services import offer_sync


@pytest.mark.parametrize(
    "code,expiry,button,eligible",
    [
        (200, "2099-01-01", "Postuler", True),
        (200, "2020-01-01", "Postuler", False),
        (200, "2099-01-01", "Voir les autres offres", False),
        (410, "2099-01-01", "Postuler", False),
        (403, "2099-01-01", "Postuler", False),
    ],
)
def test_jobspy_requires_active_detail(code, expiry, button, eligible):
    async def verify():
        offer = NormalizedOffer(
            source_name="hellowork",
            external_id="42",
            title="Agent",
            url="https://www.hellowork.com/fr-fr/emplois/42.html",
        )
        html = (
            '<script type="application/ld+json">'
            + json.dumps({"@type": "JobPosting", "validThrough": expiry})
            + "</script><button>"
            + button
            + "</button>"
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda req: httpx.Response(code, text=html))
        ) as c:
            if code == 403:
                with pytest.raises(ConnectorError):
                    await validate_listing(c, offer)
            else:
                assert await validate_listing(c, offer) == eligible

    asyncio.run(verify())


def test_count_committed_before_source_finishes(store_db, monkeypatch):
    async def check():
        scope = SearchScope({"lat": 49, "lon": 6}, 40, [])
        release = asyncio.Event()

        class Feed:
            exhaustive = False
            warnings = []

            async def collect_stream(self, scope, emit):
                offer = NormalizedOffer(
                    source_name="indeed",
                    external_id="one",
                    title="Agent",
                    lat=49,
                    lon=6,
                )
                emit(
                    [
                        offer,
                        offer.model_copy(update={"external_id": "far", "lat": 50}),
                        offer.model_copy(
                            update={"external_id": "unknown", "lat": None}
                        ),
                    ]
                )
                await release.wait()

        async def routes(*_):
            pass

        monkeypatch.setattr(offer_sync, "routes", routes)
        monkeypatch.setattr(offer_sync, "JobSpyConnector", lambda _: Feed())
        with connect() as db:
            rid = db.execute(
                "INSERT INTO sync_runs(status) VALUES('running')"
            ).lastrowid
        task = asyncio.create_task(offer_sync.synchronize(rid, ["indeed"], scope))
        try:
            async with asyncio.timeout(5):
                while True:
                    with connect() as db:
                        count, status = db.execute(
                            "SELECT new_count,status FROM sync_runs WHERE id=?", (rid,)
                        ).fetchone()
                    if count:
                        break
                    await asyncio.sleep(0.01)
            assert (count, status) == (1, "running")
        finally:
            release.set()
            await task
        with connect() as db:
            assert db.execute("SELECT count(*) FROM offers").fetchone()[0] == 1

    asyncio.run(check())


def test_clean_preserves_files_and_abandoned_application(store_db):
    with TestClient(app) as c:
        with connect() as db:
            db.executemany("INSERT INTO offers(title) VALUES(?)", [("A",), ("B",)])
            db.execute(
                "INSERT INTO applications(offer_id,status) VALUES(1,'applied')"
            )
        assert c.post("/api/applications/1/abandon").is_success
        row = c.get("/api/applications").json()[0]
        assert row["status"] == "abandoned" and "next_followup_at" not in row
        with connect() as db:
            db.execute("INSERT INTO scan_pages VALUES('test','indeed',1,'{}',0,1)")
        assert c.delete("/api/offers").is_success
        with connect() as db:
            assert db.execute("SELECT COUNT(*) FROM scan_pages").fetchone()[0] == 0
        assert c.get("/api/offers?include_hidden=true").json()["total"] == 0
        assert (
            c.get("/api/offers/1").is_success
            and c.get("/api/offers/2").status_code == 404
        )
        assert (
            c.get("/api/applications").json()[0]["history"][-1]["status"] == "abandoned"
        )


def test_verifiable_priority_and_job_preferences(store_db):
    with TestClient(app) as c:
        with connect() as db:
            db.execute(
                "INSERT INTO master_profile(profile_json) VALUES(?)",
                (json.dumps({"experience": [{"title": "Cariste confirmé"}]}),),
            )
            db.execute(
                "INSERT INTO target_jobs(title,priority_tier,criteria_met_json) VALUES('Cariste',1,?)",
                (json.dumps(["Expérience en manutention"]),),
            )
        data = {"criterion": "Expérience en manutention", "quote": "Cariste confirmé"}
        assert c.put("/api/jobs/1/proof", json=data).is_success
        assert (
            c.put(
                "/api/jobs/1/proof", json={**data, "quote": "Qualification inventée"}
            ).status_code
            == 422
        )
        job = c.get("/api/jobs").json()[0]
        assert job["proofs"][data["criterion"]]["field"] == "experience 1 / title"
        assert c.put(
            "/api/jobs/1/filters",
            json={"required": ["permis B"], "preferred": ["nuit"]},
        ).is_success
        target = offer_sync.current_scope().targets[0]
        offer = NormalizedOffer(
            source_name="hellowork",
            external_id="one",
            title="Cariste",
            lat=49,
            lon=6,
            description_full="Permis B demandé.",
            search_target_id=1,
        )
        scope = SearchScope({"lat": 49, "lon": 6}, 40, [target])
        rows = asyncio.run(
            offer_sync.prepare([offer], scope, within_radius=True, strict_radius=True)
        )
        assert rows[0][1]["filter_report"]["preferred"]["nuit"] == "non renseigné"
        offer.description_full = ""
        assert (
            asyncio.run(
                offer_sync.prepare(
                    [offer], scope, within_radius=True, strict_radius=True
                )
            )
            == []
        )
