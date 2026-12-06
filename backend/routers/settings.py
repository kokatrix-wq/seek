import json
import sqlite3
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from backend.config import DEFAULTS
from backend.connectors.base import ConnectorError
from backend.connectors.france_travail import FranceTravailConnector
from backend.database import db as database
from backend.database.db import connect, setting
from backend.services.llm_client import LLMClient

router = APIRouter(prefix="/settings")
SECRETS = {"api_key", "client_secret", "ors_api_key"}
MASK = "••••••••"


def masked(key):
    return {k: (MASK if k in SECRETS and v else v) for k, v in setting(key).items()}


@router.get("")
def settings():
    return {key: masked(key) for key in DEFAULTS}


@router.put("/{key}")
def save(key: str, changes: dict):
    if key not in DEFAULTS:
        raise HTTPException(404, "Paramètre inconnu.")
    config = setting(key)
    if changes.keys() - config.keys():
        raise HTTPException(422, "Champ de paramétrage inconnu.")
    config.update(
        {k: v for k, v in changes.items() if not (k in SECRETS and v == MASK)}
    )
    for k, v in config.items():
        default = DEFAULTS[key][k]
        if default is not None and type(v) is not type(default):
            raise HTTPException(422, f"Valeur invalide pour {k}.")
    for field, lo, hi in [
        ("default_radius_km", 1, 3000),
        ("ghosted_days", 1, 730),
        ("lat", -90, 90),
        ("lon", -180, 180),
    ]:
        v = config.get(field)
        if v is not None and (not isinstance(v, (int, float)) or not lo <= v <= hi):
            raise HTTPException(422, f"Valeur hors limites pour {field}.")
    if key == "routing_config" and config["provider"] not in (
        "osrm",
        "openrouteservice",
    ):
        raise HTTPException(422, "Service de routage inconnu.")
    if (
        key == "llm_config"
        and config["provider"] == "local"
        and urlparse(config["base_url"]).hostname
        not in ("localhost", "127.0.0.1", "::1")
    ):
        raise HTTPException(
            422, "Indiquez un endpoint local sur localhost ou 127.0.0.1."
        )
    with connect() as db:
        db.execute(
            "UPDATE settings SET value_json=?,updated_at=CURRENT_TIMESTAMP WHERE key=?",
            (json.dumps(config), key),
        )
    return masked(key)


@router.post("/test-llm")
async def test_llm():
    await LLMClient().request("Répondez en JSON avec la propriété ok égale à true.", {})
    return {"ok": True}


@router.post("/test-france-travail")
async def test_ft():
    try:
        await FranceTravailConnector().token()
    except ConnectorError as exc:
        raise HTTPException(502, str(exc)) from None
    except Exception:
        raise HTTPException(
            502,
            "Authentification France Travail impossible. Vérifiez les identifiants et les habilitations.",
        )
    return {"ok": True}


@router.get("/backup")
def backup():
    with tempfile.NamedTemporaryFile(
        dir=database.DATA / "cache", suffix=".db", delete=False
    ) as tmp:
        path = Path(tmp.name)
    try:
        with connect() as source:
            dest = sqlite3.connect(path)
            try:
                source.backup(dest)
            finally:
                dest.close()
        return FileResponse(
            path,
            filename="seek-sauvegarde.db",
            background=BackgroundTask(path.unlink),
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise
