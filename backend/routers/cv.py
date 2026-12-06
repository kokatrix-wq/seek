import asyncio
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from backend.database.db import connect
from backend.services.cv_engine import (
    AuditedProfile,
    Options,
    current_profile,
    generate_cv,
    save_profile,
    validate_output,
)
from backend.services.doc_parser import ingest
from backend.services.llm_client import LLMClient

router = APIRouter(prefix="/cv", tags=["Studio CV"])


@router.post("/upload")
async def upload(files: list[UploadFile] = File(...)):
    results = []
    for file in files:
        data = await file.read(25 * 1024 * 1024 + 1)
        if len(data) > 25 * 1024 * 1024:
            raise HTTPException(413, "Taille maximale par fichier : 25 Mo.")
        results.append(await asyncio.to_thread(ingest, file.filename or "", data))
    return results


@router.get("/sources")
def sources():
    with connect() as db:
        return [
            dict(row)
            for row in db.execute(
                "SELECT id,filename,mime_type,is_image,uploaded_at FROM source_documents ORDER BY id DESC"
            )
        ]


@router.delete("/sources/{source_id}")
def delete_source(source_id: int):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT file_path FROM source_documents WHERE id=?", (source_id,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Source introuvable.")
        db.execute("DELETE FROM source_documents WHERE id=?", (source_id,))
        Path(row[0]).unlink(missing_ok=True)
    return {"deleted": source_id}


@router.post("/extract-master-profile")
async def extract():
    with connect() as db:
        rows = list(
            db.execute(
                "SELECT filename,extracted_text,is_image,uploaded_at FROM source_documents ORDER BY id"
            )
        )
    if not rows:
        raise HTTPException(422, "Ajoutez au moins une source à fusionner.")
    sources, images = [], []
    for row in rows:
        source = {"filename": row["filename"], "uploaded_at": row["uploaded_at"]}
        if row["is_image"]:
            source["image_number"] = len(images) + 1
            images.append(row["extracted_text"])
        else:
            source["text"] = row["extracted_text"]
        sources.append(source)
    raw = await LLMClient().generate_json(
        "cv_phase1_extract",
        {"sources": sources, "schema": AuditedProfile.model_json_schema()},
        images,
    )
    audited = validate_output(AuditedProfile, raw)
    if not any(
        [
            audited.profile.name,
            audited.profile.title,
            audited.profile.experience,
            audited.profile.skills,
            audited.profile.education,
        ]
    ):
        raise HTTPException(502, "Le modèle IA n’a pas extrait de profil exploitable.")
    return save_profile(audited)


@router.get("/master-profile")
def get_profile():
    return current_profile()


@router.put("/master-profile")
def put_profile(body: AuditedProfile):
    return save_profile(body)


@router.post("/generate")
async def generate(options: Options = Options()):
    return await generate_cv(options)


@router.post("/tailor/{offer_id}")
async def tailor(offer_id: int, options: Options = Options()):
    return await generate_cv(options, offer_id)
