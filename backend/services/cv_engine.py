import json
import re
from pathlib import Path
from typing import Literal
from uuid import uuid4

from bs4 import BeautifulSoup
from fastapi import HTTPException
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, Field, ValidationError

from backend import config
from backend.database.db import connect
from backend.services.llm_client import LLMClient
from backend.services.pdf_exporter import export_pdf
from backend.services.svg_motifs import PATHS, motif

templates = Environment(
    loader=FileSystemLoader(Path(__file__).resolve().parents[1] / "templates"),
    autoescape=True,
)


class Experience(BaseModel):
    title: str
    organization: str = ""
    dates: str = ""
    bullets: list[str] = Field(default_factory=list)


class ProfileFacts(BaseModel):
    name: str = ""
    title: str = ""
    contact: str = ""
    summary: str = ""
    experience: list[Experience] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    licenses: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    interests: list[str] = Field(default_factory=list)


class MasterProfile(ProfileFacts):
    skills: list[str] = Field(default_factory=list)
    detected_sector: str = ""
    seniority_level: str = ""
    recommended_architecture: Literal["A", "B"] = "A"
    recommended_palette: str = "#1E3A5F"
    recommended_svg_motif_theme: str = "commerce"
    ats_keywords: list[str] = Field(default_factory=list)


class AuditedProfile(BaseModel):
    profile: MasterProfile
    audit_notes: list[str] = Field(default_factory=list)


class SkillGroup(BaseModel):
    label: str
    skills: list[str]


class CVEditorialPayload(ProfileFacts):
    specialties: list[str] = Field(default_factory=list)
    skill_groups: list[SkillGroup] = Field(default_factory=list)
    optimization_notes: list[str] = Field(default_factory=list)


class Options(BaseModel):
    header_style: Literal["band", "line", "editorial"] = "band"
    architecture: Literal["A", "B", "auto"] = "auto"
    accent_color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    svg_motif_key: str | None = None
    motif_count: int = Field(default=2, ge=0, le=2)
    target_role: str = ""


def validate_output(model, raw):
    try:
        return model.model_validate(raw)
    except ValidationError:
        raise HTTPException(
            502,
            "Le modèle IA a produit une structure invalide. Vérifiez le modèle puis réessayez.",
        ) from None


def current_profile(required=False):
    with connect() as db:
        row = db.execute("SELECT * FROM master_profile WHERE is_current=1").fetchone()
    if not row:
        if required:
            raise HTTPException(
                422, "Enregistrez d’abord un profil maître dans le Studio CV."
            )
        return {
            "version": 0,
            "profile": MasterProfile().model_dump(),
            "audit_notes": [],
        }
    return {
        "version": row["version"],
        "profile": json.loads(row["profile_json"]),
        "audit_notes": json.loads(row["audit_notes_json"]),
    }


def save_profile(audited):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE master_profile SET is_current=0 WHERE is_current=1")
        version = db.execute(
            "SELECT coalesce(max(version),0)+1 FROM master_profile"
        ).fetchone()[0]
        db.execute(
            """INSERT INTO master_profile(version,profile_json,audit_notes_json,is_current,created_at,updated_at)
                   VALUES (?,?,?,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""",
            (
                version,
                audited.profile.model_dump_json(),
                json.dumps(audited.audit_notes, ensure_ascii=False),
            ),
        )
    return {**audited.model_dump(), "version": version}


def offer_by_id(offer_id):
    with connect() as db:
        row = db.execute(
            "SELECT title,description_full,company_name FROM offers WHERE id=?",
            (offer_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Offre introuvable.")
    return dict(row)


def get_document(doc_id):
    with connect() as db:
        row = db.execute(
            "SELECT * FROM generated_documents WHERE id=?", (doc_id,)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Document introuvable.")
    doc = dict(row)
    doc["audit_notes"] = json.loads(doc.pop("audit_notes_json") or "[]")
    doc["content"] = json.loads(doc.pop("content_json"))
    return doc


def style(profile, opts):
    accent = opts.accent_color or profile["recommended_palette"]
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", accent):
        accent = "#1E3A5F"
    key = opts.svg_motif_key or profile["recommended_svg_motif_theme"]
    return {
        "architecture": profile["recommended_architecture"]
        if opts.architecture == "auto"
        else opts.architecture,
        "accent": accent,
        "key": key if key in PATHS else "commerce",
        "motif_count": opts.motif_count,
        "header_style": opts.header_style,
    }


def render_cv(cv, design):
    return templates.get_template(
        f"cv_arch_{design['architecture'].lower()}.html"
    ).render(cv=cv, svg=motif(design["key"]), **design)


def store_document(
    kind, offer_id, title, design, content, html, plain, notes, pdf_path, ratio
):
    with connect() as db:
        doc_id = db.execute(
            """INSERT INTO generated_documents
              (doc_type,offer_id,title,architecture,accent_color,svg_motif_key,content_json,html_content,plain_text,audit_notes_json,pdf_path,fill_ratio,created_at)
              VALUES (?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
            (
                kind,
                offer_id,
                title,
                design["architecture"],
                design["accent"],
                design["key"],
                json.dumps(content, ensure_ascii=False),
                html,
                plain,
                json.dumps(notes, ensure_ascii=False),
                str(pdf_path),
                ratio,
            ),
        ).lastrowid
        if offer_id is not None:
            field = "cover_letter_doc_id" if kind == "cover_letter" else "cv_doc_id"
            db.execute(
                f"""INSERT INTO applications(offer_id,status,{field},updated_at) VALUES (?,'ready',?,CURRENT_TIMESTAMP)
              ON CONFLICT(offer_id) DO UPDATE SET {field}=excluded.{field},updated_at=CURRENT_TIMESTAMP
              WHERE applications.status IN ('shortlisted','ready') OR applications.{field} IS NULL""",
                (offer_id, doc_id),
            )
    return get_document(doc_id)


async def archive_verified(kind, offer_id, title, design, content, html, plain, notes):
    path = config.DATA / "exports" / f"{uuid4().hex}.pdf"
    ratio = await export_pdf(html, path)
    try:
        return store_document(
            kind, offer_id, title, design, content, html, plain, notes, path, ratio
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise


async def generate_cv(opts, offer_id=None):
    profile = current_profile(required=True)["profile"]
    offer = offer_by_id(offer_id) if offer_id is not None else None
    client = LLMClient()
    request = {
        "master_profile": profile,
        "target_role": opts.target_role,
        "offer": offer,
        "schema": CVEditorialPayload.model_json_schema(),
    }
    design = style(profile, opts)
    for attempt in range(2):
        cv = validate_output(
            CVEditorialPayload,
            await client.generate_json("cv_phase2_editorial", request),
        )
        cv.name, cv.contact = profile["name"], profile["contact"]
        # Seul le profil audité fournit les certifications et rubriques facultatives.
        for field in ("tools", "licenses", "languages", "interests"):
            setattr(cv, field, profile[field])
        if not any(
            [cv.title, cv.summary, cv.experience, cv.skill_groups, cv.education]
        ):
            raise HTTPException(502, "Le modèle IA a retourné un CV vide.")
        html = render_cv(cv, design)
        text = (
            BeautifulSoup(html, "html.parser")
            .select_one(".cv-page")
            .get_text("\n", strip=True)
        )
        try:
            return await archive_verified(
                "cv_tailored" if offer_id is not None else "cv_master",
                offer_id,
                cv.title,
                design,
                {"cv": cv.model_dump(), "design": design},
                html,
                text,
                cv.optimization_notes,
            )
        except HTTPException as error:
            if attempt or error.status_code != 422:
                raise
            request["relecture"] = (
                "Le premier rendu déborde. Raccourcis chaque puce, regroupe les postes anciens "
                "et garde les étapes datées. Réduis le volume du texte d’un tiers."
            )
