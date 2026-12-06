import json
import re
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field

from backend import config
from backend.database.db import connect
from backend.services.cover_letter_engine import (
    LetterOptions,
    generate_letter,
    render_letter,
)
from backend.services.cv_engine import get_document
from backend.services.pdf_exporter import export_pdf

router = APIRouter(tags=["Documents"])


class EditedLetter(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


@router.post("/letters/generate/{offer_id}")
async def letter(offer_id: int, options: LetterOptions = LetterOptions()):
    return await generate_letter(offer_id, options)


@router.get("/documents")
def documents(offer_id: int | None = None):
    with connect() as db:
        return [
            dict(row)
            for row in db.execute(
                """SELECT id,doc_type,offer_id,title,architecture,accent_color,
             svg_motif_key,fill_ratio,created_at FROM generated_documents WHERE (? IS NULL OR offer_id=?) ORDER BY id DESC""",
                (offer_id, offer_id),
            )
        ]


@router.get("/documents/{doc_id}")
def document(doc_id: int):
    return get_document(doc_id)


@router.get("/documents/{doc_id}/html", response_class=HTMLResponse)
def document_html(doc_id: int):
    html = preview_html(doc_id)
    return HTMLResponse(
        html,
        headers={
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'self'"
        },
    )


def preview_html(doc_id):
    doc = get_document(doc_id)
    html = doc["html_content"]
    if doc["doc_type"] in ("cv_master","cv_tailored") and 'class="foot-motif"' in html and ":scope > .foot-motif" not in html:
        with connect() as db:
            sent = db.execute("SELECT 1 FROM applications WHERE cv_doc_id=? AND status NOT IN ('ready','shortlisted')",(doc_id,)).fetchone()
        if sent:
            return html
        from backend.services.cv_engine import render_cv
        return render_cv(doc["content"]["cv"],doc["content"]["design"])
    # Les archives contiennent les contrôles d’aperçu de leur version de Seek.
    if "function manual(delta){publish(measure(density+delta))}" in html:
        controls = (config.ROOT / "backend/templates/paper_controls.js").read_text(encoding="utf-8")
        html = html[:html.rindex("<script>")] + "<script>" + controls + "</script></body></html>"
    return html


class PaperDensity(BaseModel):
    density: float = Field(ge=0, le=2)


@router.post("/documents/{doc_id}/export-adjusted")
async def adjusted_pdf(doc_id: int, options: PaperDensity):
    html = preview_html(doc_id).replace("document.fonts.ready.then(autoFit);",
        f"document.fonts.ready.then(()=>publish(measure({options.density})));")
    path = config.DATA / "exports" / f"preview-{uuid4().hex}.pdf"
    await export_pdf(html, path)
    return FileResponse(path, filename=f"Seek-{doc_id}.pdf", media_type="application/pdf",
                        background=BackgroundTask(path.unlink, missing_ok=True))


@router.post("/documents/{doc_id}/export-pdf")
async def document_export(doc_id: int):
    doc = get_document(doc_id)
    html = preview_html(doc_id)
    if html == doc["html_content"] and doc["pdf_path"] and Path(doc["pdf_path"]).is_file():
        return {
            "id": doc_id,
            "fill_ratio": doc["fill_ratio"],
            "url": f"/api/documents/{doc_id}/pdf",
        }
    path = config.DATA / "exports" / f"{doc_id}-{uuid4().hex}.pdf"
    ratio = await export_pdf(html, path)
    with connect() as db:
        updated = db.execute(
            "UPDATE generated_documents SET pdf_path=?,fill_ratio=?,html_content=? WHERE id=? AND html_content=?",
            (str(path), ratio, html, doc_id, doc["html_content"]),
        ).rowcount
    if not updated:
        path.unlink(missing_ok=True)
        raise HTTPException(
            409, "Ce document a été modifié pendant l’export. Relancez l’export."
        )
    return {"id": doc_id, "fill_ratio": ratio, "url": f"/api/documents/{doc_id}/pdf"}


@router.get("/documents/{doc_id}/pdf")
def pdf(doc_id: int):
    path = get_document(doc_id)["pdf_path"]
    if not path or not Path(path).is_file():
        raise HTTPException(404, "Exportez d’abord ce document en PDF.")
    return FileResponse(
        path, media_type="application/pdf", filename=f"Seek-{doc_id}.pdf"
    )


@router.put("/documents/{doc_id}/text")
def edit_letter(doc_id: int, body: EditedLetter):
    doc = get_document(doc_id)
    if doc["doc_type"] != "cover_letter":
        raise HTTPException(422, "L’édition de texte concerne uniquement les lettres.")
    if not body.text.strip():
        raise HTTPException(422, "Saisissez le texte de la lettre.")
    content = doc["content"]
    content["paragraphs"] = re.split(r"\n\s*\n", body.text.strip())
    html = render_letter(content)
    with connect() as db:
        frozen = db.execute(
            """SELECT 1 FROM applications WHERE cover_letter_doc_id=?
            AND status NOT IN ('ready','shortlisted')""",
            (doc_id,),
        ).fetchone()
        if frozen:
            raise HTTPException(
                409,
                "Cette lettre fait partie du dossier envoyé. Générez une nouvelle variante pour la modifier.",
            )
        db.execute(
            """UPDATE generated_documents SET html_content=?,plain_text=?,content_json=?,pdf_path=NULL,fill_ratio=NULL WHERE id=?""",
            (html, body.text, json.dumps(content, ensure_ascii=False), doc_id),
        )
    return get_document(doc_id)
