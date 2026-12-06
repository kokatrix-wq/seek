import json
import statistics
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

from backend.database.db import connect
from backend.models.schemas import ApplicationEdit

router = APIRouter(prefix="/applications")
QUERY = """SELECT a.*,EXISTS(SELECT 1 FROM abandoned_applications w WHERE w.offer_id=a.offer_id) AS abandoned,o.title,o.company_name,o.published_at,o.status AS offer_status,o.location_city,o.description_full
FROM applications a JOIN offers o ON o.id=a.offer_id"""


def unpack(row):
    result = dict(row)
    if result["abandoned"]:
        result["status"] = "abandoned"
    result["history"] = json.loads(result["history_json"] or "[]")
    return result


@router.get("")
def applications(active_only: bool = False):
    where = " WHERE a.offer_id NOT IN (SELECT offer_id FROM abandoned_applications)" if active_only else ""
    with connect() as db:
        db.execute("BEGIN")
        rows = [
            unpack(r)
            for r in db.execute(QUERY + where + " ORDER BY a.updated_at DESC,a.id DESC")
        ]
        by_offer = {row["offer_id"]: row for row in rows}
        for row in rows:
            row["sources"] = []
        for source in db.execute(
            """SELECT a.offer_id, s.url, s.is_alive, s.last_seen_at FROM applications a
               JOIN offer_sources s ON s.offer_id=a.offer_id""" + where + " ORDER BY s.id"
        ):
            by_offer[source["offer_id"]]["sources"].append(dict(source))
        return rows


@router.get("/stats")
def stats():
    with connect() as db:
        rows = db.execute(
            """SELECT CASE WHEN offer_id IN (SELECT offer_id FROM abandoned_applications)
               THEN 'abandoned' ELSE status END AS status,applied_at,history_json FROM applications"""
        ).fetchall()
        lifetimes = [
            max(r[0], 0)
            for r in db.execute(
                "SELECT julianday(removed_at)-julianday(first_seen_at) FROM offers WHERE julianday(removed_at) IS NOT NULL AND julianday(first_seen_at) IS NOT NULL"
            )
        ]
        counts = dict(db.execute("SELECT status,count(*) FROM offers GROUP BY status"))
    sent = [r for r in rows if r["applied_at"]]
    replies = sum(
        any(
            e.get("status") in ("interview", "rejected", "offer")
            for e in json.loads(r["history_json"] or "[]")
        )
        or r["status"] in ("interview", "rejected", "offer")
        for r in sent
    )
    return dict(
        followed=len(rows),
        applied=len(sent),
        interviews=sum(r["status"] == "interview" for r in rows),
        response_rate=round(100 * replies / len(sent), 1) if sent else 0,
        median_lifetime=statistics.median(lifetimes) if lifetimes else None,
        mean_lifetime=statistics.mean(lifetimes) if lifetimes else None,
        active=counts.get("active", 0),
        removed=counts.get("removed", 0),
        reposted=counts.get("reposted", 0),
    )


def change(offer_id, body, create):
    now = datetime.now(timezone.utc)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("applied_at"):
        try:
            datetime.fromisoformat(changes["applied_at"])
        except ValueError:
            raise HTTPException(422, "Date invalide.")
    if "status" in changes and changes["status"] is None:
        raise HTTPException(422, "Statut obligatoire.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM offers WHERE id=?", (offer_id,)).fetchone():
            raise HTTPException(404, "Offre introuvable.")
        row = db.execute(
            "SELECT * FROM applications WHERE offer_id=?", (offer_id,)
        ).fetchone()
        if not row:
            if not create:
                raise HTTPException(404, "Candidature introuvable.")
            db.execute("INSERT INTO applications(offer_id) VALUES(?)", (offer_id,))
        elif create and not changes and db.execute(
            "SELECT 1 FROM abandoned_applications WHERE offer_id=?", (offer_id,)
        ).fetchone():
            changes["status"] = "shortlisted"
        elif not changes:
            return unpack(
                db.execute(QUERY + " WHERE a.offer_id=?", (offer_id,)).fetchone()
            )
        for field, types in [
            ("cv_doc_id", ("cv_tailored", "cv_master")),
            ("cover_letter_doc_id", ("cover_letter",)),
        ]:
            if changes.get(field):
                doc = db.execute(
                    "SELECT offer_id,doc_type FROM generated_documents WHERE id=?",
                    (changes[field],),
                ).fetchone()
                if (
                    not doc
                    or doc["offer_id"] not in (None, offer_id)
                    or doc["doc_type"] not in types
                ):
                    raise HTTPException(
                        422, "Ce document ne correspond pas au dossier."
                    )
        status = changes.get("status", row["status"] if row else "shortlisted")
        if status == "applied" and not (row and row["applied_at"]):
            changes["applied_at"] = changes.get("applied_at") or now.date().isoformat()
        history = json.loads(row["history_json"] or "[]") if row else []
        history.append(dict(at=now.isoformat(), status=status, changes=changes.copy()))
        changes["history_json"] = json.dumps(history, ensure_ascii=False)
        if "status" in changes:
            db.execute("DELETE FROM abandoned_applications WHERE offer_id=?", (offer_id,))
        db.execute(
            "UPDATE applications SET "
            + ",".join(k + "=?" for k in changes)
            + ",updated_at=CURRENT_TIMESTAMP WHERE offer_id=?",
            (*changes.values(), offer_id),
        )
        return unpack(db.execute(QUERY + " WHERE a.offer_id=?", (offer_id,)).fetchone())


@router.post("/{offer_id}")
def create(offer_id: int, body: ApplicationEdit = ApplicationEdit()):
    return change(offer_id, body, True)


@router.post("/{offer_id}/abandon")
def abandon(offer_id: int):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT history_json FROM applications WHERE offer_id=?", (offer_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Candidature introuvable.")
        if db.execute("INSERT OR IGNORE INTO abandoned_applications(offer_id) VALUES(?)",(offer_id,)).rowcount:
            history = json.loads(row[0] or "[]")
            history.append({"at":datetime.now(timezone.utc).isoformat(),"status":"abandoned","changes":{}})
            db.execute("UPDATE applications SET history_json=?,updated_at=CURRENT_TIMESTAMP WHERE offer_id=?",
                       (json.dumps(history),offer_id))
    return {"ok": True}


@router.patch("/{offer_id}")
def update(offer_id: int, body: ApplicationEdit):
    return change(offer_id, body, False)
