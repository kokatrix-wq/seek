import asyncio
import json

import pytest

from backend.database.db import connect
from backend.services import job_matcher, rome_service


def test_rome_and_ranking(store_db, monkeypatch):
    rome_service.seed()
    rows = json.loads(rome_service.SEED.read_text(encoding="utf-8"))
    assert len({r["code_rome"] for r in rows}) >= 80
    example = next(r for r in rows if r["code_rome"] == "A1101")
    profile = {
        "title": example["libelle"],
        "skills": example["competences"],
        "experience": example["definition"],
    }
    with connect() as db:
        db.execute(
            "INSERT INTO master_profile(profile_json) VALUES(?)", (json.dumps(profile),)
        )

    async def simulate(self, prompt, payload):
        selection = payload["candidates"]
        assert len(selection) == 40 and selection[0]["code_rome"] == "A1101"
        return {
            "jobs": [
                dict(
                    rome_code=r["code_rome"],
                    title=r["libelle"],
                    priority_tier=n,
                    match_score=score,
                    criteria_met=["Expérience agricole"],
                    criteria_missing=[],
                    rationale="Analyse simulée.",
                )
                for n, (r, score) in enumerate(zip(selection, [90, 65, 41]), 1)
            ]
        }

    monkeypatch.setattr(job_matcher.LLMClient, "generate_json", simulate)
    asyncio.run(job_matcher.discover())
    with connect() as db:
        assert [
            r[0]
            for r in db.execute(
                "SELECT priority_tier FROM target_jobs ORDER BY priority_tier"
            )
        ] == [1, 2, 3]
        assert db.execute(
            "SELECT count(*) FROM rome_referentiel WHERE length(embedding)>0"
        ).fetchone()[0] == len(rows)
    with pytest.raises(ValueError):
        job_matcher.verify({"jobs": [{"rome_code": "fictif"}]}, rows)
