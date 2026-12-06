import asyncio

import httpx

from backend.connectors import jobspy_connector as jobs
from backend.connectors.active_listing import ListingBlocked
from backend.connectors.base import SearchScope
from backend.database.db import connect
from backend.services import offer_sync
from backend.services.scan_journal import ScanJournal


def test_resume_after_refusal_keeps_strict_radius(store_db, monkeypatch):
    with connect() as db:
        target = dict(
            db.execute("""INSERT INTO target_jobs(title,rome_code,priority_tier)
            VALUES('Logistique','N1301',1) RETURNING id,title,rome_code,priority_tier""").fetchone()
        )
    scope = SearchScope({"city": "Lille", "lat": 50.63, "lon": 3.06}, 40, [target])
    positions = []

    async def search(self, scope, title, offset, hours):
        positions.append((offset, hours))
        if hours or offset:
            return []
        return [
            {
                "id": ref,
                "title": title,
                "job_url": "https://fr.indeed.com/viewjob?jk=" + ref,
            }
            for ref in ("a", "b")
        ]

    async def blocked(client, offer):
        raise ListingBlocked(
            "indeed", httpx.Response(429, headers={"Retry-After": "120"})
        )

    async def validated(client, offer):
        if offer.external_id == "a":
            offer.lat, offer.lon = 50.63, 3.06
        return "confirmée"

    async def skip(*args):
        pass

    def scan():
        with connect() as db:
            run = db.execute(
                "INSERT INTO sync_runs(status) VALUES('running')"
            ).lastrowid
        asyncio.run(offer_sync.synchronize(run, ["indeed"], scope))
        return ScanJournal.for_search(scope, "indeed", run)

    monkeypatch.setattr(jobs.JobSpyConnector, "_search", search)
    monkeypatch.setattr(jobs, "RESULT_LIMIT", 2)
    monkeypatch.setattr(jobs, "listing_state", blocked)
    monkeypatch.setattr(offer_sync, "routes", skip)
    j = scan()
    assert positions == [(0, None), (2, None)]
    assert j.summary(target["id"]) == {"à vérifier": 2}
    assert j.paused()
    scan()
    assert len(positions) == 2
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 0
        db.execute("DELETE FROM scan_cooldowns")
    monkeypatch.setattr(jobs, "listing_state", validated)
    j = scan()
    assert positions[-1][1] >= 24
    assert j.summary(target["id"]) == {"confirmée": 1, "coordonnées incertaines": 1}
    with connect() as db:
        assert db.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 1


def test_final_status_survives_logging_failure(store_db):
    with connect() as db:
        run = db.execute("INSERT INTO sync_runs(status) VALUES('running')").lastrowid
        db.execute("""CREATE TRIGGER reject_cleanup_log BEFORE INSERT ON activity_log
            WHEN NEW.event LIKE 'Nettoyage%' BEGIN SELECT RAISE(FAIL, 'test'); END""")
    asyncio.run(offer_sync.synchronize(run, [], SearchScope({}, 40, [])))
    with connect() as db:
        assert tuple(
            db.execute(
                "SELECT status,finished_at IS NOT NULL FROM sync_runs WHERE id=?",
                (run,),
            ).fetchone()
        ) == ("completed", 1)
