import asyncio
import csv
import json

import httpx
from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from backend.database.db import connect
from backend.models.schemas import CustomJob, JobEdit
from backend.services import job_matcher, rome_service
from backend.services.offer_sync import refresh_target_scores

router = APIRouter(prefix="/jobs")


def profile_sources(value, path=""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from profile_sources(child, f"{path} / {key}".strip(" /"))
    elif isinstance(value,list):
        for i, child in enumerate(value,1):
            yield from profile_sources(child,f"{path} {i}")
    elif isinstance(value,str):
        yield path,value


@router.get("")
def jobs():
    with connect() as db:
        profile = db.execute("SELECT profile_json FROM master_profile WHERE is_current=1").fetchone()
        fields = dict(profile_sources(json.loads(profile[0]))) if profile else {}
        rows = [
            dict(r)
            for r in db.execute(
                """SELECT j.*, r.definition, r.acces_metier, r.competences_json,e.quotes,f.required,f.preferred
                   FROM target_jobs j LEFT JOIN rome_referentiel r ON r.code_rome=j.rome_code
                   LEFT JOIN target_evidence e ON e.target_id=j.id LEFT JOIN target_filters f ON f.target_id=j.id
                   ORDER BY priority_tier,match_score DESC,title"""
            )
        ]
    for row in rows:
        for key in ("criteria_met", "criteria_missing"):
            row[key] = json.loads(row.pop(key + "_json"))
        row["competences"] = json.loads(row.pop("competences_json") or "[]")
        for key in ("required","preferred"):
            row[key] = json.loads(row[key] or "[]")
        quotes = json.loads(row.pop("quotes") or "{}")
        row["proofs"] = {}
        for criterion in row["criteria_met"]:
            quote = quotes.get(criterion) or criterion
            for path,text in fields.items():
                if quote.strip() and quote.casefold() in text.casefold():
                    row["proofs"][criterion] = {"field":path,"quote":quote}
                    break
    return rows


class TargetFilters(BaseModel):
    required: list[str] = Field(max_length=20)
    preferred: list[str] = Field(max_length=20)


class Proof(BaseModel):
    criterion: str = Field(min_length=1,max_length=2000)
    quote: str = Field(min_length=1,max_length=4000)


@router.put("/{target_id}/proof")
def attach_proof(target_id: int, body: Proof):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        target=db.execute("SELECT criteria_met_json FROM target_jobs WHERE id=?",(target_id,)).fetchone()
        profile=db.execute("SELECT profile_json FROM master_profile WHERE is_current=1").fetchone()
        if not target or body.criterion not in json.loads(target[0]):
            raise HTTPException(422,"Critère inconnu.")
        if not profile or not body.quote.strip() or not any(body.quote.casefold() in text.casefold() for _,text in profile_sources(json.loads(profile[0]))):
            raise HTTPException(422,"Copiez un extrait exact de votre profil enregistré.")
        prior=db.execute("SELECT quotes FROM target_evidence WHERE target_id=?",(target_id,)).fetchone()
        quotes=json.loads(prior[0]) if prior else {}
        quotes[body.criterion]=body.quote
        db.execute("INSERT OR REPLACE INTO target_evidence VALUES(?,?)",(target_id,json.dumps(quotes)))
    return {"ok":True}


@router.put("/{target_id}/filters")
def filters(target_id: int, body: TargetFilters):
    values = [[s.strip() for s in terms if s.strip()] for terms in (body.required,body.preferred)]
    if any(len(s)>120 for terms in values for s in terms):
        raise HTTPException(422,"Limitez chaque expression à 120 caractères.")
    with connect() as db:
        if not db.execute("SELECT 1 FROM target_jobs WHERE id=?",(target_id,)).fetchone():
            raise HTTPException(404,"Métier introuvable.")
        db.execute("INSERT OR REPLACE INTO target_filters VALUES(?,?,?)",(target_id,*(json.dumps(v) for v in values)))
    return {"ok":True}


@router.post("/discover")
async def discover(response: Response):
    with connect() as db:
        codes = {row[0] for row in db.execute("SELECT code_rome FROM rome_referentiel")}
        has_profile = db.execute("SELECT 1 FROM master_profile WHERE is_current=1").fetchone()
    seed_codes = {r["code_rome"] for r in json.loads(rome_service.SEED.read_text(encoding="utf-8"))}
    if has_profile and codes <= seed_codes:
        try:
            await synchronize()
        except HTTPException:
            response.headers["X-Seek-Rome"] = "sample"
    await job_matcher.discover()
    return jobs()


@router.patch("/{id}")
def edit(id: int, edit: JobEdit):
    changes = edit.model_dump(exclude_none=True)
    with connect() as db:
        if (
            changes
            and not db.execute(
                "UPDATE target_jobs SET "
                + ",".join(k + "=?" for k in changes)
                + " WHERE id=?",
                (*changes.values(), id),
            ).rowcount
        ):
            raise HTTPException(404, "Métier introuvable.")
        if changes:
            refresh_target_scores(db)
    return {"id": id}


@router.post("/custom")
def custom(job: CustomJob):
    with connect() as db:
        id = db.execute(
            "INSERT INTO target_jobs(rome_code,title,priority_tier,custom) VALUES(?,?,?,1)",
            (job.rome_code, job.title, job.priority_tier),
        ).lastrowid
        refresh_target_scores(db)
    return {"id": id}


@router.post("/sync-rome")
async def synchronize(file: UploadFile | None = None):
    if file:
        data, name = await file.read(32_000_001), file.filename or ""
    else:
        try:
            async with httpx.AsyncClient(timeout=90, follow_redirects=True) as client:
                response = await client.get(rome_service.OPEN_DATA)
                response.raise_for_status()
                data, name = response.content, "rome.zip"
        except httpx.HTTPError:
            raise HTTPException(
                502,
                "Le référentiel France Travail est indisponible. Importez un fichier local.",
            )
    if len(data) > 32_000_000:
        raise HTTPException(413, "Le fichier dépasse 32 Mo.")
    try:
        rows = await asyncio.to_thread(rome_service.parse_file, data, name)
        count = await asyncio.to_thread(rome_service.store, rows, encode=False)
    except (ValueError, TypeError, AttributeError, KeyError, csv.Error) as exc:
        raise HTTPException(
            422, "Fichier ROME invalide. Vérifiez le format des fiches."
        ) from exc
    return {"count": count}
