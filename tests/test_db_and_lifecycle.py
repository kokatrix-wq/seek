from backend.connectors.base import NormalizedOffer
from backend.database import db
from backend.services.deduplicator import apply_blacklist, reconcile, upsert


def test_fts_wal_fuzzy_and_exact(store_db):
    with db.connect() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        ft = NormalizedOffer(
            source_name="france_travail",
            external_id="FT1",
            title="Technicien de maintenance",
            company_name="Ateliers de l'Artois",
            location_city="Arras",
            description_full="Intervenir sur les automates industriels.",
        )
        oid, event = upsert(conn, ft, {})
        assert event == "new"
        assert upsert(conn, ft, {}) == (oid, "seen")
        other = ft.model_copy(
            update={
                "source_name": "hellowork",
                "external_id": "H2",
                "title": "Technicien de maintenance H/F",
                "company_name": "Ateliers de l’Artois SAS",
            }
        )
        assert upsert(conn, other, {}) == (oid, "seen")
        assert conn.execute("SELECT COUNT(*) FROM offer_sources").fetchone()[0] == 2
        assert (
            conn.execute(
                "SELECT rowid FROM offers_fts WHERE offers_fts MATCH 'automates'"
            ).fetchall()[0][0]
            == oid
        )
        assert conn.execute("SELECT COUNT(*) FROM offers").fetchone()[0] == 1


def test_lifecycle_and_blacklist(store_db):
    with db.connect() as conn:
        offer = NormalizedOffer(
            source_name="test",
            external_id="123",
            title="Mécanicien agricole",
            company_name="Ferme du Bois",
            description_full="Réparer le matériel moteur et préparer les tracteurs.",
        )
        oid, _ = upsert(conn, offer, {}, scope_key="arras:70")
        sid = conn.execute("SELECT id FROM offer_sources").fetchone()[0]

        def state():
            return conn.execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()

        assert state()["status"] == "active"
        reconcile(conn, sid, "arras:70", None, None)
        assert state()["status"] == "to_verify"
        reconcile(conn, sid, "arras:70", None, None)
        assert state()["status"] == "removed"
        assert state()["description_full"] == offer.description_full
        assert upsert(conn, offer, {}, scope_key="arras:70") == (oid, "reposted")
        assert state()["repost_count"] == 1
        assert state()["removed_at"] is None
        assert [
            r[0]
            for r in conn.execute("SELECT event_type FROM offer_sightings ORDER BY id")
        ] == ["new", "missing", "removed", "reposted"]
        for rule_type, pattern in [
            ("company", "Ferme"),
            ("keyword_title", "mecanicien"),
        ]:
            conn.execute(
                "INSERT INTO blacklist_rules(rule_type,pattern) VALUES(?,?)",
                (rule_type, pattern),
            )
            apply_blacklist(conn)
            assert state()["is_hidden"] == 1
            conn.execute("DELETE FROM blacklist_rules")
            apply_blacklist(conn)
            assert state()["is_hidden"] == 0


def test_other_live_source_preserves_offer(store_db):
    with db.connect() as conn:
        offer = NormalizedOffer(
            source_name="a",
            external_id="1",
            title="Agent de quai",
            company_name="Transports",
            location_city="Paris",
        )
        oid, _ = upsert(conn, offer, {}, scope_key="paris:70")
        upsert(conn, offer.model_copy(update={"source_name": "b"}), {})
        sid = conn.execute(
            "SELECT id FROM offer_sources WHERE source_name='a'"
        ).fetchone()[0]
        reconcile(conn, sid, "paris:70", False, None)
        assert (
            conn.execute("SELECT status FROM offers WHERE id=?", (oid,)).fetchone()[0]
            == "active"
        )


def test_sync_failure_and_other_scope_do_not_retire_offer(store_db, monkeypatch):
    import asyncio

    from backend.connectors.base import ConnectorError, SearchScope
    from backend.services import offer_sync

    sample = NormalizedOffer(
        source_name="france_travail", external_id="FT1", title="Agent de quai",lat=49.12,lon=6.18
    )
    responses = [[sample], ConnectorError("API indisponible"), [], [], [], [sample]]

    class Feed:
        exhaustive = True

        async def collect(self, scope):
            batch = responses.pop(0)
            if isinstance(batch, Exception):
                raise batch
            return batch

        async def check_offer_alive(self, external_id):
            return None

    monkeypatch.setattr(offer_sync, "FranceTravailConnector", Feed)

    def run(radius):
        with db.connect() as conn:
            run_id = conn.execute(
                "INSERT INTO sync_runs(status) VALUES('running')"
            ).lastrowid
        asyncio.run(
            offer_sync.synchronize(
                run_id, ["france_travail"], SearchScope({"lat":49.12,"lon":6.18}, radius, [])
            )
        )
        with db.connect() as conn:
            run_state = conn.execute(
                "SELECT status,progress FROM sync_runs WHERE id=?", (run_id,)
            ).fetchone()
            assert run_state["progress"] == 100
            return run_state["status"], conn.execute(
                "SELECT status FROM offers"
            ).fetchone()[0]

    assert run(70) == ("completed", "active")
    assert run(70) == ("failed", "active")
    assert run(20) == ("completed", "active")
    assert run(70) == ("completed", "to_verify")
    assert run(70) == ("completed", "removed")
    assert run(70) == ("completed", "reposted")
