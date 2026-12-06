import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from backend.database.db import connect
from backend.services.cv_engine import (
    Options,
    archive_verified,
    current_profile,
    offer_by_id,
    style,
    templates,
    validate_output,
)
from backend.services.llm_client import LLMClient
from backend.services.svg_motifs import motif


class LetterOptions(BaseModel):
    tone: Literal["sobre", "direct", "reconversion"] = "sobre"
    custom_angle: str = ""
    max_characters: int | None = Field(default=None, gt=0)


class Letter(BaseModel):
    paragraphs: list[str] = Field(min_length=3, max_length=3)


def render_letter(content):
    design = content["design"]
    return templates.get_template("cover_letter.html").render(
        cv=content["header"],
        paragraphs=content["paragraphs"],
        subject=content["subject"],
        svg=motif(design["key"]),
        **design,
    )


async def generate_letter(offer_id, options):
    offer = offer_by_id(offer_id)
    profile = current_profile(required=True)["profile"]
    raw = await LLMClient().generate_json(
        "cover_letter", {"profile": profile, "offer": offer, **options.model_dump()}
    )
    letter = validate_output(Letter, raw)
    if (
        any(not p.strip() for p in letter.paragraphs)
        or sum(len(p.split()) for p in letter.paragraphs) > 340
    ):
        raise HTTPException(
            502, "La lettre reçue dépasse 340 mots ou comporte un paragraphe vide."
        )
    plain_text = "\n\n".join(letter.paragraphs)
    if options.max_characters and len(plain_text) > options.max_characters:
        raise HTTPException(502, f"La lettre générée compte {len(plain_text)} caractères pour une limite de {options.max_characters}.")
    design = style(profile, Options())
    with connect() as db:
        row = db.execute(
            """SELECT content_json FROM generated_documents WHERE doc_type='cv_master'
             OR (doc_type='cv_tailored' AND offer_id=?) ORDER BY (doc_type='cv_tailored') DESC,id DESC LIMIT 1""",
            (offer_id,),
        ).fetchone()
    if row:
        design = json.loads(row[0])["design"]
    design = {
        **design,
        "architecture": "B",
    }
    subject = f"Candidature · {offer['title']}"
    content = {
        "header": {k: profile[k] for k in ("name", "title", "contact")},
        "design": design,
        "subject": subject,
        "paragraphs": letter.paragraphs,
    }
    return await archive_verified(
        "cover_letter",
        offer_id,
        subject,
        design,
        content,
        render_letter(content),
        plain_text,
        [],
    )
