import json
import re
from typing import Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from backend.connectors.base import ConnectorError
from backend.connectors.manual_import import ImportRequest, ManualImportConnector
from backend.database.db import connect
from backend.services.deduplicator import apply_blacklist, normalize, upsert
from backend.services.geo_service import autocomplete
from backend.services.offer_sync import current_scope, prepare, routes, synchronize

router = APIRouter()
Site = Literal["france_travail", "france_travail_web", "hellowork", "indeed", "linkedin"]


class SyncRequest(BaseModel):
    connectors: list[Site] = Field(
        default_factory=lambda: ["france_travail"], min_length=1, max_length=5
    )
    radius_km: int | None = Field(default=None, ge=1, le=3000)
    freshness_days: Literal[3, 7, 14, 31] = 14
    max_details: int = Field(default=80, ge=1, le=200)


class Rule(BaseModel):
    rule_type: Literal["company", "contract", "keyword_title", "keyword_desc"]
    pattern: str = Field(min_length=1, max_length=300)


class Flags(BaseModel):
    is_read: bool | None = None
    is_favorite: bool | None = None
    is_hidden: bool | None = None


def public_offer(row):
    return {
        k: row[k]
        for k in row.keys()
        if k not in {"embedding", "dedup_hash", "manual_hidden"}
    }


def detail(db, offer_id):
    row = db.execute("SELECT * FROM offers WHERE id=?", (offer_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Offre introuvable.")
    offer = public_offer(row)
    report = db.execute("SELECT report FROM offer_filter_reports WHERE offer_id=?",(offer_id,)).fetchone()
    offer["filter_report"] = json.loads(report[0]) if report else {}
    offer["sources"] = [
        dict(s)
        for s in db.execute(
            "SELECT * FROM offer_sources WHERE offer_id=? ORDER BY id", (offer_id,)
        )
    ]
    return offer


@router.get("/geo/autocomplete")
async def addresses(q: str = Query(min_length=2, max_length=300)):
    try:
        return await autocomplete(q)
    except ConnectorError as exc:
        raise HTTPException(503, str(exc)) from None


@router.post("/offers/sync", status_code=202)
def start_sync(request: SyncRequest, background: BackgroundTasks):
    scope = current_scope(request.radius_km)
    if not scope.targets:
        raise HTTPException(
            422, "Sélectionnez au moins un métier cible avant la collecte."
        )
    if not (scope.home.get("city") or scope.home.get("insee_code")):
        raise HTTPException(
            422, "Enregistrez votre commune de domicile dans les paramètres."
        )
    names = list(dict.fromkeys(request.connectors))
    if scope.home.get("lat") is None or scope.home.get("lon") is None:
        raise HTTPException(422,"Sélectionnez une adresse géolocalisée dans Paramètres pour vérifier le rayon.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        ongoing = db.execute(
            "SELECT id FROM sync_runs WHERE status='running'"
        ).fetchone()
        if ongoing:
            return {"run_id": ongoing[0]}
        run = db.execute(
            """INSERT INTO sync_runs(connectors_json,radius_km,rome_codes_json,status)
                            VALUES(?,?,?,'running')""",
            (
                json.dumps(names),
                scope.radius_km,
                json.dumps([r["rome_code"] for r in scope.targets]),
            ),
        ).lastrowid
    background.add_task(synchronize, run, names, scope, request.freshness_days, request.max_details)
    return {"run_id": run}


@router.delete("/offers")
def clean_radar():
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sync_runs WHERE status='running'").fetchone():
            raise HTTPException(409, "Attendez la fin de la collecte avant de nettoyer le Radar.")
        db.execute("DELETE FROM scan_pages")
        db.execute("DELETE FROM scan_candidates")
        db.execute("""INSERT OR IGNORE INTO radar_archive SELECT offer_id FROM applications
                    UNION SELECT offer_id FROM generated_documents WHERE offer_id IS NOT NULL""")
        db.execute("DELETE FROM offers WHERE id NOT IN (SELECT offer_id FROM radar_archive)")
    return {"ok": True}


@router.get("/offers/sync-active")
def active_sync():
    with connect() as db:
        row = db.execute("SELECT id FROM sync_runs WHERE status='running' ORDER BY id DESC LIMIT 1").fetchone()
    return {"run_id": row[0] if row else None}


@router.get("/offers/sync/{run_id}")
def sync_state(run_id: int):
    with connect() as db:
        row = db.execute("SELECT * FROM sync_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Collecte introuvable.")
    return {**dict(row), "errors": json.loads(row["errors_json"] or "[]")}


async def import_offer(request, mode, background):
    try:
        offers = await ManualImportConnector(request, mode).collect()
        scope = current_scope()
        [(offer, computed)] = await prepare(offers, scope)
    except ConnectorError as exc:
        raise HTTPException(422, str(exc)) from None
    except (httpx.HTTPError, ValidationError, ValueError):
        raise HTTPException(
            422,
            "Annonce inaccessible ou format des champs incorrect. Vérifiez le contenu importé.",
        ) from None
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        oid, event = upsert(db, offer, computed)
        result = detail(db, oid)
    background.add_task(routes, [(oid, offer)], scope.home)
    return {"id": oid, "duplicate": event != "new", "offer": result}


@router.post("/offers/import-url")
async def import_url(request: ImportRequest, background: BackgroundTasks):
    return await import_offer(request, "url", background)


@router.post("/offers/import-text")
async def import_text(request: ImportRequest, background: BackgroundTasks):
    return await import_offer(request, "text", background)


@router.post("/offers/import-extension")
async def import_extension(request: ImportRequest, background: BackgroundTasks):
    return await import_offer(request, "extension", background)


SORTS = {
    "composite_score": "composite_score DESC",
    "published_at": "julianday(COALESCE(published_at,first_seen_at)) DESC",
    "distance_km": "distance_km IS NULL,distance_km",
    "drive_time_min": "drive_time_min IS NULL,drive_time_min",
    "semantic_score": "semantic_score DESC",
}


@router.get("/offers")
def list_offers(
    q: str = Query("", max_length=500),
    status: Literal["open", "active", "to_verify", "reposted", "removed"] | None = None,
    priority_tier: int | None = Query(None, ge=1, le=3),
    max_priority_tier: int | None = Query(None, ge=1, le=3),
    max_distance_km: float | None = Query(None, ge=0),
    max_drive_min: int | None = Query(None, ge=0),
    contract_type: str | None = None,
    remote: str | None = None,
    min_salary: float | None = Query(None, ge=0),
    max_age_days: int | None = Query(None, ge=0, le=36500),
    min_score: float | None = Query(None, ge=0, le=100),
    unread_only: bool = False,
    favorites_only: bool = False,
    include_hidden: bool = False,
    removed_within_days: int | None = Query(None, ge=0, le=36500),
    sort_by: str = "composite_score",
    page: int = Query(1, ge=1),
    page_size: int = Query(40, ge=1, le=200),
):
    if sort_by not in SORTS:
        raise HTTPException(422, "Tri inconnu.")
    clauses, values = ["id NOT IN (SELECT offer_id FROM radar_archive)"], []
    if status == "open":
        clauses.append("status IN ('active','reposted')")
    elif status:
        clauses.append("status=?")
        values.append(status)
    if removed_within_days is not None:
        clauses.append("status='removed' AND julianday('now')-julianday(removed_at)<=?")
        values.append(removed_within_days)
    for condition, value in (
        ("priority_tier=?", priority_tier),
        ("priority_tier<=?", max_priority_tier),
        ("distance_km<=?", max_distance_km),
        ("drive_time_min<=?", max_drive_min),
        ("contract_type=? COLLATE NOCASE", contract_type),
        ("COALESCE(salary_max,salary_min)>=?", min_salary),
        ("composite_score>=?", min_score),
        (
            "julianday('now')-julianday(COALESCE(published_at,first_seen_at))<=?",
            max_age_days,
        ),
    ):
        if value is not None:
            clauses.append(condition)
            values.append(value)
    if remote:
        if remote.casefold() in {"true", "1"}:
            clauses.append(
                "lower(remote_policy) IN ('remote','hybride','hybrid','télétravail','télétravail partiel','télétravail total')"
            )
        else:
            clauses.append("remote_policy=? COLLATE NOCASE")
            values.append(remote)
    if q.strip():
        tokens = re.findall(r"\w+", q)[:50]
        if tokens:
            clauses.append(
                "id IN (SELECT rowid FROM offers_fts WHERE offers_fts MATCH ?)"
            )
            values.append(" AND ".join('"' + t + '"*' for t in tokens))
        else:
            clauses.append("0")
    if unread_only:
        clauses.append("is_read=0")
    if favorites_only:
        clauses.append("is_favorite=1")
    if not include_hidden:
        clauses.append("is_hidden=0")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with connect() as db:
        total = db.execute("SELECT count(*) FROM offers" + where, values).fetchone()[0]
        rows = db.execute(
            """SELECT offers.*, EXISTS(SELECT 1 FROM applications a WHERE a.offer_id=offers.id
               AND a.offer_id NOT IN (SELECT offer_id FROM abandoned_applications)) AS in_applications FROM offers"""
            + where
            + " ORDER BY "
            + SORTS[sort_by]
            + ",id DESC LIMIT ? OFFSET ?",
            (*values, page_size, (page - 1) * page_size),
        ).fetchall()
    return dict(
        items=[public_offer(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/offers/{offer_id}")
def get_offer(offer_id: int):
    with connect() as db:
        return detail(db, offer_id)


@router.patch("/offers/{offer_id}")
def update_offer(offer_id: int, flags: Flags):
    data = flags.model_dump(exclude_none=True)
    with connect() as db:
        if "is_hidden" in data:
            data["manual_hidden"] = data.pop("is_hidden")
        if data:
            db.execute(
                "UPDATE offers SET " + ",".join(k + "=?" for k in data) + " WHERE id=?",
                (*data.values(), offer_id),
            )
            apply_blacklist(db, offer_id)
        return detail(db, offer_id)


@router.get("/blacklist")
def rules():
    with connect() as db:
        return [
            dict(row)
            for row in db.execute("SELECT * FROM blacklist_rules ORDER BY id DESC")
        ]


@router.post("/blacklist")
def add_rule(rule: Rule):
    if not normalize(rule.pattern):
        raise HTTPException(
            422, "Saisissez un motif contenant des lettres ou des chiffres."
        )
    with connect() as db:
        pattern = rule.pattern.strip()
        db.execute(
            "INSERT OR IGNORE INTO blacklist_rules(rule_type,pattern) VALUES(?,?)",
            (rule.rule_type, pattern),
        )
        apply_blacklist(db)
        return dict(
            db.execute(
                "SELECT * FROM blacklist_rules WHERE rule_type=? AND pattern=?",
                (rule.rule_type, pattern),
            ).fetchone()
        )


@router.delete("/blacklist/{rule_id}")
def remove_rule(rule_id: int):
    with connect() as db:
        if not db.execute(
            "DELETE FROM blacklist_rules WHERE id=?", (rule_id,)
        ).rowcount:
            raise HTTPException(404, "Règle introuvable.")
        apply_blacklist(db)
    return {"deleted": True}
