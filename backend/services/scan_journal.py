"""Durable discovery and page checkpoints, separate from offers shown on the Radar."""

import hashlib
import json
import time
from dataclasses import asdict
from email.utils import parsedate_to_datetime

from backend.connectors.base import NormalizedOffer
from backend.database.db import connect


class ScanJournal:
    def __init__(self, scope, source, run):
        self.scope = scope
        self.source = source
        self.run = run

    @classmethod
    def for_search(cls, scope, source, run, freshness=None):
        data = asdict(scope)
        data["targets"] = sorted(data["targets"], key=lambda t: t["id"])
        home = scope.home
        data["home"] = {
            k: home.get(k) for k in ("insee_code", "city", "postal_code", "lat", "lon")
        }
        key = hashlib.sha256(
            json.dumps([data, freshness], sort_keys=True).encode()
        ).hexdigest()
        return cls(key, source, run if run is not None else -time.time_ns())

    def paused(self):
        with connect() as db:
            row = db.execute(
                "SELECT until FROM scan_cooldowns WHERE source=?", (self.source,)
            ).fetchone()
            return bool(row and row[0] > time.time())

    def defer(self, retry_after):
        if not retry_after:
            return
        try:
            value = retry_after.strip()
            until = (
                time.time() + int(value)
                if value.isdigit()
                else parsedate_to_datetime(value).timestamp()
            )
        except (OverflowError, TypeError, ValueError):
            return
        with connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO scan_cooldowns VALUES(?,?)",
                (self.source, until),
            )

    def params(self, target):
        return self.scope, self.source, target

    def page(self, target):
        with connect() as db:
            row = db.execute(
                "SELECT cursor,completed_at,touched FROM scan_pages WHERE scope=? AND source=? AND target=?",
                self.params(target),
            ).fetchone()
        return (json.loads(row[0]), row[1], row[2]) if row else ({}, 0, 0)

    def save_page(self, target, offers, cursor, *, complete=False, watermark=None):
        now = time.time()
        with connect() as db:
            for offer in offers:
                db.execute(
                    """INSERT INTO scan_candidates(scope,source,target,ref,payload,seen_run)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(scope,source,target,ref) DO UPDATE SET
                    payload=excluded.payload,seen_run=excluded.seen_run,
                    state=CASE WHEN seen_run=excluded.seen_run THEN state ELSE 'à vérifier' END""",
                    (
                        *self.params(target),
                        offer.external_id,
                        offer.model_dump_json(),
                        self.run,
                    ),
                )
            db.execute(
                """INSERT INTO scan_pages VALUES(?,?,?,?,?,?)
                ON CONFLICT(scope,source,target) DO UPDATE SET cursor=excluded.cursor,touched=excluded.touched,
                completed_at=CASE WHEN excluded.completed_at>0 THEN excluded.completed_at ELSE completed_at END""",
                (
                    *self.params(target),
                    json.dumps(cursor),
                    (watermark or now) if complete else 0,
                    now,
                ),
            )

    def pending(self, target=None):
        with connect() as db:
            rows = db.execute(
                """WITH pending AS (
                    SELECT ref,min(tried) AS priority FROM scan_candidates
                    WHERE scope=? AND source=? AND state='à vérifier' AND (? IS NULL OR target=?)
                    GROUP BY ref
                )
                SELECT c.ref,c.target,c.payload FROM pending p JOIN scan_candidates c ON c.ref=p.ref
                WHERE c.scope=? AND c.source=? ORDER BY p.priority,c.ref,c.seen_run DESC,c.rowid DESC""",
                (self.scope, self.source, target, target, self.scope, self.source),
            ).fetchall()
        offers = {}
        for row in rows:
            ref = row["ref"]
            if ref not in offers:
                offers[ref] = NormalizedOffer.model_validate_json(row["payload"])
                offers[ref].search_target_ids = []
            offers[ref].search_target_ids.append(row["target"])
        return offers.values()

    def attempted(self, offer):
        with connect() as db:
            db.execute(
                "UPDATE scan_candidates SET tried=? WHERE scope=? AND source=? AND ref=?",
                (time.time(), self.scope, self.source, offer.external_id),
            )

    def mark(self, db, offer, state):
        db.executemany(
            """UPDATE scan_candidates SET state=?,seen_run=? WHERE scope=? AND source=? AND target=? AND ref=?""",
            [
                (state, self.run, *self.params(target), offer.external_id)
                for target in offer.search_target_ids
            ],
        )

    def summary(self, target):
        with connect() as db:
            rows = db.execute(
                """SELECT state,count(*) FROM scan_candidates WHERE scope=? AND source=? AND target=?
                AND (seen_run=? OR state='à vérifier') GROUP BY state""",
                (*self.params(target), self.run),
            ).fetchall()
        return dict(rows)
