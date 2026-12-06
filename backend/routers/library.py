import json
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend import config
from backend.database.db import connect
from backend.services.cv_engine import Options, current_profile, get_document, render_cv, style
from backend.services.pdf_exporter import export_pdf

router = APIRouter(prefix="/cv-library")


class SaveCV(BaseModel):
    name: str = Field(min_length=1, max_length=160, pattern=r"\S")
    document_id: int


class EditCV(SaveCV):
    accent: str = Field(pattern=r"^(#[0-9a-fA-F]{6})?$")
    architecture: Literal["A", "B", "auto"]
    svg_motif_key: str | None = None
    header_style: Literal["band", "line", "editorial"]
    motif_count: int = Field(ge=0, le=2)


@router.get("")
def library():
    with connect() as db:
        return [
            dict(row)
            for row in db.execute(
                "SELECT * FROM cv_library ORDER BY saved_at DESC,id DESC"
            )
        ]


@router.post("")
def save(body: SaveCV):
    doc = get_document(body.document_id)
    if doc["doc_type"] not in ("cv_master", "cv_tailored"):
        raise HTTPException(422, "Choisissez un CV.")
    with connect() as db:
        row = db.execute(
            "INSERT INTO cv_library(name,document_id) VALUES(?,?)",
            (body.name.strip(), body.document_id),
        )
        return {"id": row.lastrowid}


def edited_document(entry_id, body):
    with connect() as db:
        current = db.execute(
            "SELECT document_id FROM cv_library WHERE id=?", (entry_id,)
        ).fetchone()
    if not current or current[0] != body.document_id:
        raise HTTPException(409, "Cette version a changé. Rechargez la CVthèque.")
    doc = get_document(body.document_id)
    content = doc["content"]
    design = content["design"]
    opts = Options(
        architecture=body.architecture,
        accent_color=body.accent or None,
        svg_motif_key=design.get("key") if body.svg_motif_key is None else body.svg_motif_key,
        header_style=body.header_style,
        motif_count=body.motif_count,
    )
    design.update(style(current_profile()["profile"], opts))
    html = render_cv(content["cv"], design)
    return doc, html


@router.post("/{entry_id}/preview")
def preview(entry_id: int, body: EditCV):
    _, html = edited_document(entry_id, body)
    return {"html": html}


@router.put("/{entry_id}")
async def revise(entry_id: int, body: EditCV):
    doc, html = edited_document(entry_id, body)
    content = doc["content"]
    path = config.DATA / "exports" / f"{uuid4().hex}.pdf"
    ratio = await export_pdf(html, path)
    try:
        with connect() as db:
            version = db.execute(
                """INSERT INTO generated_documents
                (doc_type,offer_id,title,architecture,accent_color,svg_motif_key,content_json,
                 html_content,plain_text,audit_notes_json,pdf_path,fill_ratio)
                SELECT doc_type,offer_id,?,?,?,?,?,?,plain_text,audit_notes_json,?,?
                FROM generated_documents WHERE id=?""",
                (
                    body.name.strip(),
                    content["design"]["architecture"],
                    content["design"]["accent"],
                    content["design"]["key"],
                    json.dumps(content, ensure_ascii=False),
                    html,
                    str(path),
                    ratio,
                    body.document_id,
                ),
            ).lastrowid
            if not db.execute(
                """UPDATE cv_library SET document_id=?,name=?,saved_at=CURRENT_TIMESTAMP
                        WHERE id=? AND document_id=?""",
                (version, body.name.strip(), entry_id, body.document_id),
            ).rowcount:
                raise HTTPException(
                    409, "Cette version vient de changer. Rechargez la CVthèque."
                )
        return {"document_id": version}
    except Exception:
        path.unlink(missing_ok=True)
        raise
