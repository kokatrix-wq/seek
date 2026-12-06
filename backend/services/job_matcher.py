import asyncio
import json

import numpy as np
from fastapi import HTTPException
from pydantic import ValidationError

from backend.database.db import connect
from backend.models.schemas import Ranking
from backend.services.embeddings import CACHE_TAG, encoder, pack, similarities
from backend.services.llm_client import LLMClient
from backend.services.rome_service import search_text
from backend.services.offer_sync import refresh_target_scores


def shortlist(profile):
    with connect() as db:
        rows = [
            dict(r)
            for r in db.execute(
                "SELECT embedding,code_rome, libelle,definition,acces_metier,appellations_json,competences_json FROM rome_referentiel"
            )
        ]
    for r in rows:
        for key in ["appellations", "competences"]:
            r[key] = json.loads(r.pop(key + "_json"))
    # Le modèle tronque les longs profils. Placer les postes et compétences
    # avant le détail des missions permet de représenter tout le parcours.
    experience = profile.get("experience") or []
    titles = [item.get("title", "") for item in experience if isinstance(item, dict)]
    query = " ".join(filter(None, [profile.get("title", ""), *titles,
                                   profile.get("summary", ""),
                                   json.dumps(profile.get("skills", []), ensure_ascii=False),
                                   json.dumps(experience, ensure_ascii=False)]))
    cached = [r.pop("embedding") for r in rows]
    model = encoder()
    if model is not None and all(
        blob and blob.startswith(CACHE_TAG) for blob in cached
    ):
        vectors = np.stack(
            [
                np.frombuffer(blob, dtype=np.float32, offset=len(CACHE_TAG))
                for blob in cached
            ]
        )
        query_vector = model.encode(
            "query: " + query, normalize_embeddings=True, show_progress_bar=False
        )
        scores = vectors @ query_vector
    else:
        scores, vectors = similarities(query, [search_text(r) for r in rows])
        with connect() as db:
            db.executemany(
                "UPDATE rome_referentiel SET embedding=? WHERE code_rome=?",
                ((pack(v), r["code_rome"]) for v, r in zip(vectors, rows)),
            )
    return [rows[i] for i in scores.argsort()[::-1][:40]]


def verify(result, candidates):
    known = {r["code_rome"]: r["libelle"] for r in candidates}
    seen = set()
    jobs = Ranking.model_validate(result).jobs
    for job in jobs:
        tier = 1 if job.match_score >= 80 else 2 if job.match_score >= 55 else 3
        if (
            tier != job.priority_tier
            or job.rome_code not in known
            or job.rome_code in seen
        ):
            raise ValueError("Classement incohérent.")
        seen.add(job.rome_code)
        job.title = known[job.rome_code]
    return jobs


async def discover():
    with connect() as db:
        current = db.execute(
            "SELECT profile_json FROM master_profile WHERE is_current=1"
        ).fetchone()
    if not current:
        raise HTTPException(409, "Enregistrez d’abord votre profil maître.")
    profile = {
        k: v
        for k, v in json.loads(current[0]).items()
        if k
        not in (
            "name",
            "contact",
            "recommended_palette",
            "recommended_svg_motif_theme",
            "recommended_architecture",
        )
    }
    candidates = await asyncio.to_thread(shortlist, profile)
    response = await LLMClient().generate_json(
        "rome_prioritization",
        dict(
            profile=profile, candidates=candidates, schema=Ranking.model_json_schema()
        ),
    )
    try:
        ranked = verify(response, candidates)
    except (ValidationError, ValueError):
        raise HTTPException(
            502,
            "Classement renvoyé par le modèle invalide. Les priorités précédentes sont conservées.",
        )
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        old = {
            r["rome_code"]: r
            for r in db.execute("SELECT * FROM target_jobs WHERE custom=0")
        }
        for job in ranked:
            args = (
                job.title,
                job.priority_tier,
                job.match_score,
                json.dumps(job.criteria_met, ensure_ascii=False),
                json.dumps(job.criteria_missing, ensure_ascii=False),
                job.rationale,
                job.rome_code,
            )
            if job.rome_code in old:
                old.pop(job.rome_code)
                db.execute(
                    "UPDATE target_jobs SET title=?,priority_tier=?,match_score=?,criteria_met_json=?,criteria_missing_json=?,rationale=? WHERE custom=0 AND rome_code=?",
                    args,
                )
            else:
                db.execute(
                    "INSERT INTO target_jobs(title,priority_tier,match_score,criteria_met_json,criteria_missing_json,rationale,rome_code) VALUES(?,?,?,?,?,?,?)",
                    args,
                )
            target_id = db.execute("SELECT id FROM target_jobs WHERE custom=0 AND rome_code=?", (job.rome_code,)).fetchone()[0]
            db.execute("INSERT OR REPLACE INTO target_evidence VALUES(?,?)",(target_id,json.dumps(job.evidence,ensure_ascii=False)))
        db.executemany(
            "DELETE FROM target_jobs WHERE id=?", [(r["id"],) for r in old.values()]
        )
        refresh_target_scores(db)
