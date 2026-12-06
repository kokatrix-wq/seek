import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("SEEK_DATA", os.environ.get("JOBFORGE_DATA", ROOT / "data"))).resolve()
os.environ.setdefault("HF_HOME", str(DATA / "cache" / "huggingface"))
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["ANONYMIZED_TELEMETRY"] = "False"

DEFAULTS = {
    "home_location": dict(
        address="",
        postal_code="",
        city="",
        insee_code="",
        lat=None,
        lon=None,
        default_radius_km=70,
    ),
    "llm_config": dict(
        provider="local", model="", api_key="", base_url="http://127.0.0.1:11434/v1"
    ),
    "france_travail_config": dict(client_id="", client_secret=""),
    "routing_config": dict(provider="osrm", ors_api_key=""),
    "ui_config": dict(
        theme="dark", use_pywebview=False, ghosted_days=30
    ),
}
